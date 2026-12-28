"""会话适配器：把平台的 SQLite 会话包装成智能体循环需要的对象。

DeepAgent 的 run_deep_agent 用鸭子类型要求 session 具备五个属性：
    .id / .planner / .context / .history / .groups
原实现的 session 是 main.py 里的内存对象（上限 40、LRU 淘汰、重启即丢）。
这里改为 SQLite  backed，与平台 chat_session / chat_message 表打通：
- 刷新页面、换设备、重启服务都不丢对话；
- 历史裁剪保证不切断 assistant.tool_calls ↔ tool 的合法配对。

解耦要点：本模块只做「包装」，不改 chat 表结构，也不改既有 chat.py 逻辑。
"""
from __future__ import annotations

import json
import logging

from ...core.db import now, transaction
from ...repo import chat_repo
from .planner import HierarchicalPlanner
from .context import SmartContext

logger = logging.getLogger(__name__)

MAX_HISTORY = 40          # 保留最近多少条消息
MAX_TOOL_CONTENT = 12000  # 单条工具结果上限，超出截断


class AgentSession:
    """智能体会话。

    用法：
        s = AgentSession.load_or_create("muy-xxx", max_depth=3)
        s.append_user("帮我生成导弹面网格")
        async for ev in run_agent_loop(..., session=s): ...
        s.persist()
    """

    def __init__(self, session_id: str, max_depth: int = 3, max_chars: int = 7000,
                 agent_name: str = "OrchestratorAgent"):
        self.id = session_id
        self.agent_name = agent_name or "OrchestratorAgent"
        self.planner = HierarchicalPlanner(session_id, max_depth=max_depth)
        self.context = SmartContext(session_id, max_chars=max_chars)
        self.history: list[dict] = []
        # groups 在平台侧不再用于工具分组（改为实时能力发现），
        # 保留字段仅为兼容循环骨架，值恒为空集合。
        self.groups: set = set()
        self._dirty_from = 0          # 从哪条开始是本轮新增，persist 时只写增量
        # v3.27 B2：_load_history 结束时的 history 长度 = 「已有历史」与「本轮新增」
        # 的真实分界。不能用 _dirty_from 判分界——它会被 trim_history 裁剪影响，
        # 长会话里本轮提问可能落在 history[0]（裁剪后前移），据此判会漏掉去重。
        self._loaded_len = 0
        # v3.27 B2：本轮用户提问是否已由 API 层显式落库（agent_mode._accept_user_message）。
        # 置位后 persist 会跳过 history 里**第一条 role=user 且内容等于本轮提问**的消息，
        # 避免同一条提问写两遍。用「内容精确匹配」而不是「第一条 user」——
        # 循环在 auto_continue 分支可能先注入内部 role=user 提示再写 assistant，
        # 按下标/顺序判会误跳内部提示，导致下一轮上下文丢失。
        # 默认 False/空 → 子智能体互调 / 直接调 run_agent_loop 的旧路径行为一行不变。
        self.user_persisted = False
        self.persisted_user_text: str = ""
        # v3.50：知识检索会话级缓存。key = 归一化问题 + 选中库 + limit，
        # value = (注入文本, groups)。同一会话里反复问同一问题（auto_continue
        # 每轮都会重查）不必重复打 FTS/向量，子智能体继承父会话时也能复用。
        self.kb_cache: dict = {}
        self._load_history()

    # ---------------------------------------------------------- 历史
    def _load_history(self) -> None:
        """从 chat_message 还原 OpenAI 格式历史。

        平台原本只存 user/assistant 的纯文本。智能体模式额外把
        tool_calls 与 tool 消息存进 meta，这里据此还原完整 role 序列。
        """
        rows = chat_repo.message_rows_desc(self.id, MAX_HISTORY)
        rows.reverse()
        for r in rows:
            try:
                meta = json.loads(r.get("meta") or "{}")
            except Exception:
                meta = {}
            role = r.get("role") or "user"
            # 跳过已被最终结论取代（superseded=true）且不带 tool_calls 的阶段性 assistant 行：
            # 带 tool_calls 的中间行必须保留以维持 assistant.tool_calls ↔ role=tool 配对合法；
            # 无 tool_calls 的收尾草稿已被 _persist_agent_reply 写入的正式结论覆盖，重复加载会产生连续两条相同回复。
            if role == "assistant" and meta.get("superseded") and not meta.get("tool_calls"):
                continue
            if role == "tool":
                self.history.append({"role": "tool",
                                     "tool_call_id": meta.get("tool_call_id", ""),
                                     "content": r.get("content") or ""})
            elif role == "assistant" and meta.get("tool_calls"):
                self.history.append({"role": "assistant",
                                     "content": r.get("content") or "",
                                     "tool_calls": meta["tool_calls"]})
            elif role in ("user", "assistant", "system"):
                self.history.append({"role": role, "content": r.get("content") or ""})
        self.history = trim_history(self.history, MAX_HISTORY)
        # P0-1：chat_message 只取最近 MAX_HISTORY 条窗口，窗口首条可能正好落在一串
        # tool 回执中间。trim_history 在 len<=keep 时原样返回，孤儿 role=tool 会直接
        # 进入下一次请求 → OpenAI 兼容接口 400。这里无条件从头部清掉孤儿 tool。
        self.history = drop_orphan_leading_tools(self.history)
        self._dirty_from = len(self.history)
        self._loaded_len = len(self.history)

    def append_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def next_seq(self) -> int:
        return chat_repo.next_seq(self.id)

    def persist(self) -> None:
        """把本轮新增消息写回 chat_message。失败不影响主流程。"""
        new = self.history[self._dirty_from:]
        if not new:
            return
        seq = self.next_seq()
        # v3.27 B2：整个会话生命周期内只跳过一条 user —— 就是 API 层已落库的
        # 那条本轮提问，靠**内容精确匹配**认它，不靠下标/顺序。
        # 原因：persist 一轮里会被调多次（无工具收尾 / ask_user / 反思超限 /
        # 预算耗尽），且 auto_continue 分支会先注入内部 role=user 提示；
        # 按「第一条 user」判会误跳内部提示，让下一轮上下文丢失。
        skip_text = self.persisted_user_text if self.user_persisted else None
        written = 0
        start = self._dirty_from
        prev_user_persisted = self.user_persisted
        try:
            # 取 seq 与整批 INSERT 同一事务：避免与 RAG 路线/其它并发写取到
            # 相同 MAX 产生重复 seq；中途失败整体回滚，不留半截批次。
            with transaction():
                seq = self.next_seq()
                for i in range(start, len(self.history)):
                    m = self.history[i]
                    # 只认「本轮新增区」里的那条提问：下标 >= 加载时的历史长度。
                    # 历史区里同内容的旧提问（用户重复问同一句）必须照常保留。
                    if (skip_text is not None and i >= self._loaded_len
                            and m.get("role") == "user"
                            and (m.get("content") or "") == skip_text):
                        skip_text = None
                        self.user_persisted = False   # 一次性，已消费
                        self._dirty_from = i + 1      # 游标跨过它，下次不再看
                        continue
                    meta: dict = {}
                    if m.get("tool_calls"):
                        meta["tool_calls"] = m["tool_calls"]
                    if m.get("tool_call_id"):
                        meta["tool_call_id"] = m["tool_call_id"]
                    # B1（v3.27）：loop 为还原 LLM 上下文注入的内部 user 提示
                    # （自动续跑提示 / 内部工具回执）打上 internal 标记。
                    # 它必须留在库里供 _load_history 还原上下文，但不能出现在
                    # 「人看的对话」里 —— chat.py 默认口径据此过滤。
                    if m.get("internal"):
                        meta["internal"] = True
                    chat_repo.insert_message(
                        self.id, m.get("role", "user"), self.agent_name,
                        (m.get("content") or "")[:20000],
                        json.dumps(meta, ensure_ascii=False) if meta else "{}", seq)
                    seq += 1
                    written += 1
                    # 逐条推进游标：中途异常时已写成功的不会在下次 persist 重复落库
                    self._dirty_from = i + 1
                ts = now()
                chat_repo.touch_session(self.id, ts)
                # 子智能体内部会话（{父sid}--{agent_id}）干活时，把**根父会话**的时间也顶上去。
                # 否则父会话停在用户提问那一刻，侧栏「最近会话」排序会把它压到后面，
                # 用户切回问答页看到的不是自己刚才那轮。
                root = self.id.split("--")[0]
                if root != self.id:
                    chat_repo.touch_session(root, ts)
        except Exception as exc:
            # 事务已整体回滚：游标与跳过标记回退到本批起点，下次 persist 重试，不丢消息。
            self._dirty_from = start
            self.user_persisted = prev_user_persisted
            logger.warning("会话持久化失败（已回滚）：%s", exc)

    @classmethod
    def load_or_create(cls, session_id: str, title: str = "智能体会话",
                       owner: str = "", max_depth: int = 3,
                       agent_name: str = "OrchestratorAgent") -> "AgentSession":
        if not chat_repo.session_exists(session_id):
            chat_repo.insert_session(session_id, title, agent_name or "OrchestratorAgent", "", owner)
        return cls(session_id, max_depth=max_depth, agent_name=agent_name)


def drop_orphan_leading_tools(history: list[dict]) -> list[dict]:
    """丢弃开头没有对应 assistant.tool_calls 的孤儿 role=tool 消息。

    OpenAI 协议要求：role=tool 必须紧跟携带对应 tool_call_id 的 assistant 消息。
    从 chat_message 按最近 N 条窗口还原时，窗口首条可能正好是一串 tool 回执的中间，
    其 assistant 已被窗口截掉；这类消息进入请求会被接口直接 400 拒绝。
    只裁头部连续 tool（之后若出现 user / assistant，说明已回到合法边界）。
    """
    i = 0
    while i < len(history) and history[i].get("role") == "tool":
        i += 1
    return history[i:] if i else history


def trim_history(history: list[dict], keep: int = MAX_HISTORY) -> list[dict]:
    """裁剪历史，但**不切断 assistant.tool_calls 与其 tool 回复的配对**。

    OpenAI 协议要求：带 tool_calls 的 assistant 消息之后必须紧跟对应的
    role=tool 消息。从中间截断会导致 HTTP 400。这里从头部丢弃时，
    若首条是孤儿 tool 消息就继续丢，直到序列合法。
    """
    if len(history) <= keep:
        # P0-1：短历史同样可能有孤儿 tool（窗口从 tool 消息开始），必须清掉
        return drop_orphan_leading_tools(history)
    cut = len(history) - keep
    # 向后移动切点，跳过孤立的 tool 消息
    while cut < len(history) and history[cut].get("role") == "tool":
        cut += 1
    # 若切点落在带 tool_calls 的 assistant 上，保留它（其后 tool 消息还在）
    return history[cut:]
