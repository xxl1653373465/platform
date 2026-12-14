"""会话记忆与上下文压缩 —— 让多轮对话真正有状态。

解决问题：
    路线一（chat.py）此前每轮只发 [system, user]，LLM 完全不知道上一轮说了什么。
    用户说"第二个参数改 0.5"时模型无法理解指代。

设计：
    1. 滑动窗口：最近 N 轮原文保留，超出部分压缩为摘要。
    2. 摘要缓存：存 chat_session.context_summary，不每轮重新生成。
    3. 会话记忆：规则提取每轮关键参数/决策，存 session_memory 表，
       注入 prompt 的 [会话上下文] 段，让指代消解有据可依。
    4. 零额外 LLM 开销（摘要只在历史首次超窗口时生成一次，后续增量追加）。

两条路线共用：chat.py 确定性问答 / agent/loop.py 智能体循环。
"""
from __future__ import annotations

import re
import logging

from ..core.db import uid
from ..repo import chat_repo

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量
KEEP_RECENT_TURNS = 6          # 保留最近 6 轮（12 条消息）原文
COMPRESS_THRESHOLD = 14        # 超过 14 条消息时触发压缩
SUMMARY_MAX_TOKENS = 300       # 摘要最大 token
SESSION_MEMORY_LIMIT = 12      # 会话记忆最多保留 12 条

# 参数/决策提取规则（纯规则，不调 LLM）
_EXTRACT_PATTERNS: list[tuple[str, str, str]] = [
    # (正则, 记忆类型, 标题模板)
    (r"Ma\s*([0-9.]+)", "param", "马赫数 Ma={0}"),
    (r"攻角\s*([0-9.]+)\s*[°度]?", "param", "攻角 {0}°"),
    (r"侧滑角\s*([0-9.]+)", "param", "侧滑角 {0}°"),
    (r"雷诺数\s*([0-9.eE+\-]+)", "param", "雷诺数 Re={0}"),
    (r"第一层\s*(?:高度|厚度)\s*(?:=|为|取)?\s*([0-9.eE+\-]+)", "param", "边界层第一层高度 {0}"),
    (r"y\+\s*(?:=|≈|为|取)?\s*([0-9.]+)", "param", "目标 y+={0}"),
    (r"水密公差\s*(?:=|为|取)?\s*([0-9.eE+\-]+)", "param", "水密公差 {0}"),
    (r"(?:增长率|成长率)\s*(?:=|为|取)?\s*([0-9.]+)", "param", "边界层增长率 {0}"),
    (r"边界层\s*(?:层数|共)?\s*([0-9]+)\s*层", "param", "边界层 {0} 层"),
    (r"最小角\s*(?:>=|≥|>|不小于|要求|阈值)?\s*([0-9.]+)\s*[°度]?", "param", "面网格最小角 {0}°"),
    (r"长宽比\s*(?:限制|上限|最大)?\s*([0-9.]+)", "param", "长宽比限制 {0}"),
    (r"目标\s*(?:尺寸|大小)\s*([0-9.]+)", "param", "目标网格尺寸 {0}"),
    (r"(?:用|选|确定|采用)\s*(.{2,12}方案)", "decision", "决策：采用{0}"),
    (r"(?:不要|别|取消|放弃)\s*(.{2,10})", "decision", "决策：放弃{0}"),
]


# ---------------------------------------------------------------- 历史获取与压缩
def get_history(sid: str, limit: int = 40) -> list[dict]:
    """取会话历史消息（role=user/assistant），按 seq 正序。"""
    rows = chat_repo.history_rows(sid, limit)
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def build_messages(sid: str, system_prompt: str, user_prompt: str,
                   *, model_id: str | None = None) -> list[dict]:
    """构建完整 messages 数组：system + 压缩历史 + 会话记忆 + 当前用户消息。

    这是 chat.py send/send_stream 调 LLM 的唯一入口。
    """
    history = get_history(sid)
    # 去掉刚插入的当前用户消息（最后一条 role=user），避免重复
    if history and history[-1]["role"] == "user":
        history = history[:-1]

    compressed = compress_history(sid, history, model_id=model_id)

    # 会话记忆注入
    mem_text = session_memory_prompt(sid)
    if mem_text:
        user_prompt = mem_text + "\n\n" + user_prompt

    return [{"role": "system", "content": system_prompt}] + compressed + [
        {"role": "user", "content": user_prompt}]


_summary_covered: dict[str, int] = {}


def compress_history(sid: str, history: list[dict], *,
                     model_id: str | None = None) -> list[dict]:
    """滑动窗口 + 摘要压缩。

    ≤ COMPRESS_THRESHOLD 条：全量返回。
    超出：旧消息压缩为摘要（缓存），最近 KEEP_RECENT_TURNS 轮原文保留。
    """
    if len(history) <= COMPRESS_THRESHOLD:
        return history

    keep_n = KEEP_RECENT_TURNS * 2
    old = history[:-keep_n]
    recent = list(history[-keep_n:])
    # 剔除滑窗切点产生的孤儿 role="tool" 消息，避免触发 LLM HTTP 400
    while recent and recent[0].get("role") == "tool":
        recent.pop(0)

    # 尝试读缓存摘要
    sess = chat_repo.get_context_summary(sid)
    cached = (sess or {}).get("context_summary") or ""

    # 判断是否需要增量更新摘要：无缓存或新增未摘要旧消息达到阈值（≥8 条）才重算，
    # 修复原 len(old) > KEEP_RECENT_TURNS * 2 在超 24 条后每轮恒真导致反复调 LLM 的缺陷。
    summary = cached
    prev_covered = _summary_covered.get(sid, len(old) if cached else 0)
    if not cached or (len(old) - prev_covered >= 8):
        summary = _generate_summary(old, model_id=model_id)
        if summary:
            chat_repo.set_context_summary(sid, summary)
            _summary_covered[sid] = len(old)

    if summary:
        return [{"role": "user", "content": f"[前情摘要] {summary}"},
                {"role": "assistant", "content": "好的，我了解之前的对话背景。请继续。"}] + recent
    return recent


def _generate_summary(messages: list[dict], *, model_id: str | None = None) -> str:
    """调 LLM 生成对话摘要。失败降级为空（不阻断对话）。"""
    try:
        from . import llm
        lines = []
        for m in messages[-20:]:  # 最多取 20 条做摘要
            txt = (m.get("content") or "").strip()
            if not txt:
                continue
            role = m.get("role", "")
            label = "用户" if role == "user" else ("工具" if role == "tool" else "助手")
            lines.append(f"{label}：{txt[:200]}")
        if not lines:
            return ""
        turns_text = "\n".join(lines)
        r = llm.chat([
            {"role": "system", "content":
             "用3~5句话概括以下对话的关键信息：用户目标、已确认的参数数值、已执行的步骤、未解决的问题。"
             "只输出摘要本身，不要前缀。"},
            {"role": "user", "content": turns_text}
        ], model_id=model_id, max_tokens=SUMMARY_MAX_TOKENS, temperature=0.1, timeout=30)
        return (r.get("content") or "").strip()
    except Exception as exc:
        logger.warning("摘要生成失败（降级为无摘要）：%s", exc)
        return ""


# ---------------------------------------------------------------- 会话记忆
def extract_and_store(sid: str, content: str, reply: str = "") -> list[dict]:
    """从用户消息（+助手回复）中提取关键参数/决策，存入 session_memory。

    纯规则提取，零 LLM 开销。每轮结束后由 _persist_reply 调用。
    返回本轮新增的记忆条目。
    """
    text = content + " " + (reply or "")[:300]
    added = []
    for pattern, kind, title_tpl in _EXTRACT_PATTERNS:
        m = re.search(pattern, text)
        if not m:
            continue
        value = m.group(1)
        title = title_tpl.format(value)
        # 去重：同 session 同 title 不重复存
        exists = chat_repo.session_memory_by_title(sid, title)
        if exists:
            # 值变了则更新
            chat_repo.update_session_memory_value(exists["id"], value)
            continue
        mid = uid("sm")
        chat_repo.insert_session_memory(mid, sid, kind, title, value)
        added.append({"id": mid, "kind": kind, "title": title, "value": value})

    # 超限裁剪：保留最近 SESSION_MEMORY_LIMIT 条
    rows = chat_repo.session_memory_ids_desc(sid)
    if len(rows) > SESSION_MEMORY_LIMIT:
        for r in rows[SESSION_MEMORY_LIMIT:]:
            chat_repo.delete_session_memory(r["id"])
    return added


def session_memory_prompt(sid: str) -> str:
    """将会话记忆渲染为 prompt 段。无记忆返回空串。"""
    rows = chat_repo.session_memory_prompt_rows(sid)
    if not rows:
        return ""
    lines = [f"- {r['title']}" for r in rows]
    return "【会话上下文（本轮之前已确认的参数/决策）】\n" + "\n".join(lines)


def get_session_memories(sid: str) -> list[dict]:
    """API 用：返回会话记忆列表。"""
    return chat_repo.list_session_memories(sid)
