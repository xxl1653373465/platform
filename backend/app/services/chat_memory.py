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
SESSION_MEMORY_LIMIT = 20      # 会话记忆最多保留 20 条（覆盖完整 CFD 流程槽位）

# 参数/决策提取规则（纯规则，零额外 LLM 开销）。
# 四元组：(槽位前缀 slot_prefix, 正则, 记忆类型, 标题模板)
# - slot_prefix 非空表示「单值槽位」：用户后续修改该参数（如 Ma 6 → Ma 8）时原地覆盖旧值，绝不残留冲突旧值；
# - slot_prefix 为空表示「多值条目」（如多条独立约定/禁用项），按完整 title 去重。
_EXTRACT_RULES: list[tuple[str, str, str, str]] = [
    # 1. 来流与气动工况
    ("马赫数 Ma=", r"(?:Ma|Mach|马赫数?)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?)",
     "param", "马赫数 Ma={0}"),
    ("攻角 ", r"(?:攻角|迎角|AoA|alpha)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*(-?[0-9]+(?:\.[0-9]+)?)\s*[°度]?",
     "param", "攻角 {0}°"),
    ("侧滑角 ", r"(?:侧滑角|beta)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*(-?[0-9]+(?:\.[0-9]+)?)\s*[°度]?",
     "param", "侧滑角 {0}°"),
    ("雷诺数 Re=", r"(?:雷诺数|Re)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+\-]?[0-9]+)?)",
     "param", "雷诺数 Re={0}"),
    ("来流静温 ", r"(?:来流温度|来流静温|静温|T_inf)\s*(?:=|≈|为|取|改成|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?)\s*K?",
     "param", "来流静温 {0}K"),
    ("壁面温度 ", r"(?:壁温|壁面温度|Tw)\s*(?:=|≈|为|取|改成|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?)\s*K?",
     "param", "壁面温度 {0}K"),
    ("湍流模型 ", r"(?:湍流模型|粘性模型)\s*(?:用|选|为|取|改成|改为|=|:|：)\s*(k-ω\s*SST|k-omega\s*SST|SST|k-ε|k-epsilon|SA|Spalart-Allmaras|层流|laminar)",
     "param", "湍流模型 {0}"),
    # 2. 几何、机型与数模
    ("机型类别 ", r"(?:机型|外形类别|飞行器类型|当前模型)\s*(?:为|是|=|:|：)\s*(导弹|飞机|空天飞机|运载火箭|无人机|直升机)",
     "param", "机型类别 {0}"),
    ("数模路径 ", r"([A-Za-z]:[\\/][^\s\"'<>|?*，。；]+\.(?:iges|igs|step|stp|stl|cgns|cas|msh)|[\w.\-/\\]+\.(?:iges|igs|step|stp|stl|cgns))",
     "param", "数模路径 {0}"),
    ("长度单位 ", r"(?:几何单位|长度单位|模型单位|单位)\s*(?:为|是|取|用|改成|=|:|：)\s*(mm|cm|m|毫米|厘米|米)(?![A-Za-z])",
     "param", "长度单位 {0}"),
    ("参考长度 ", r"(?:参考长度|特征长度|平均气动弦长|弹长|机身长)\s*(?:=|≈|为|取|改成|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?(?:\s*(?:mm|cm|m))?)",
     "param", "参考长度 {0}"),
    # 3. 网格与边界层参数
    ("边界层第一层高度 ", r"(?:第一层|首层)\s*(?:网格)?(?:高度|厚度|间距)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9.eE+\-]+(?:\s*(?:mm|m))?)",
     "param", "边界层第一层高度 {0}"),
    ("目标 y+=", r"y\+\s*(?:=|≈|≤|<|为|取|改成|改为|设为|控制在|目标)?\s*([0-9]+(?:\.[0-9]+)?)",
     "param", "目标 y+={0}"),
    ("水密公差 ", r"水密(?:缝合)?公差\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9.eE+\-]+)",
     "param", "水密公差 {0}"),
    ("边界层增长率 ", r"(?:边界层)?(?:增长率|成长率|膨胀比)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?)",
     "param", "边界层增长率 {0}"),
    ("边界层 ", r"边界层\s*(?:层数|共|取|设为|改成|改为|=|:|：)?\s*([0-9]+)\s*层",
     "param", "边界层 {0} 层"),
    ("面网格最小角 ", r"最小(?:内)?角\s*(?:>=|≥|>|不小于|要求|阈值|=|为|改成|设为)?\s*([0-9]+(?:\.[0-9]+)?)\s*[°度]?",
     "param", "面网格最小角 {0}°"),
    ("长宽比限制 ", r"长宽比\s*(?:<=|≤|<|限制|上限|最大|=|为|改成|设为)?\s*([0-9]+(?:\.[0-9]+)?)",
     "param", "长宽比限制 {0}"),
    ("目标网格尺寸 ", r"(?:目标|全局|表面|基准)\s*(?:网格)?(?:尺寸|大小)\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?(?:\s*(?:mm|m))?)",
     "param", "目标网格尺寸 {0}"),
    ("最大网格尺寸 ", r"最大(?:网格)?尺寸\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?(?:\s*(?:mm|m))?)",
     "param", "最大网格尺寸 {0}"),
    ("最小网格尺寸 ", r"最小(?:网格)?尺寸\s*(?:=|≈|为|取|改成|改为|设为|:|：)?\s*([0-9]+(?:\.[0-9]+)?(?:\s*(?:mm|m))?)",
     "param", "最小网格尺寸 {0}"),
    # 4. 用户决策与显式记忆指令
    ("决策：采用", r"(?:改用|换成|选用|采用|确定用|选|确定)\s*([^\s，。；！？,.;!?]{2,16}方案)",
     "decision", "决策：采用{0}"),
    ("", r"(?:不要|别用|别|取消|放弃|禁用)\s*([^\s，。；！？,.;!?]{2,12})",
     "decision", "决策：放弃{0}"),
    ("", r"(?:请?记住|以后默认|统一按|本会话约定)[：:\s]+([^。；！？\n]{3,48})",
     "decision", "约定：{0}"),
]

# 兼容旧单测/外部引用 _EXTRACT_PATTERNS 三元组视图
_EXTRACT_PATTERNS: list[tuple[str, str, str]] = [
    (pat, kind, tpl) for _, pat, kind, tpl in _EXTRACT_RULES
]


def root_session_id(sid: str) -> str:
    """归一到根会话 ID：子智能体会话 `{父sid}--{agent_id}` 与父会话共享同一份会话记忆。"""
    return (sid or "").split("--")[0]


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
_SUMMARY_CACHE_MAX = 512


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
            if sid not in _summary_covered and len(_summary_covered) >= _SUMMARY_CACHE_MAX:
                _summary_covered.pop(next(iter(_summary_covered)), None)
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
def _infer_vehicle_from_user(user_text: str) -> str:
    """用户明确针对某类飞行器发起任务（如「做导弹 Ma6 网格」）时提取机型槽位。"""
    if not user_text:
        return ""
    for v in ("空天飞机", "运载火箭", "直升机", "无人机", "导弹", "飞机"):
        if v in user_text:
            return v
    return ""


def extract_and_store(sid: str, content: str, reply: str = "") -> list[dict]:
    """从用户消息（+助手回复）中提取关键参数/决策，存入根会话 session_memory。

    核心一致性保障：
    1. 用户输入优先：同一槽位优先取用户本轮最新表述（同一句内「不是 Ma 6，改 Ma 8」取最后一个匹配），
       仅在用户未提及该槽位时才从助手结论前 1200 字兜底提取，防止助手复述旧值覆盖用户新值；
    2. 单值槽位原地更新：按 slot_prefix 匹配已有槽位并同时更新 title + value，彻底消除
       「马赫数 Ma=6」与「马赫数 Ma=8」并存互相冲突的失忆缺陷；
    3. 决策类（decision）仅扫描用户原文，且「放弃 X」会自动清理与之冲突的旧「采用 X」。
    """
    rsid = root_session_id(sid)
    if not rsid:
        return []
    user_text = (content or "").strip()
    reply_text = (reply or "")[:1200].strip()
    existing = chat_repo.list_session_memories(rsid)
    by_slot: dict[str, dict] = {}
    by_title: dict[str, dict] = {}
    for row in existing:
        t = row.get("title") or ""
        by_title[t] = row
        for slot_prefix, _, _, _ in _EXTRACT_RULES:
            if slot_prefix and t.startswith(slot_prefix):
                by_slot[slot_prefix] = row
                break

    changed: list[dict] = []

    def _upsert_slot(slot_prefix: str, kind: str, title: str, value: str) -> None:
        if slot_prefix and slot_prefix in by_slot:
            hit = by_slot[slot_prefix]
            if hit.get("title") != title or hit.get("value") != value:
                chat_repo.update_session_memory_slot(hit["id"], title, value)
                by_title.pop(hit.get("title") or "", None)
                hit["title"] = title
                hit["value"] = value
                by_title[title] = hit
                changed.append({"id": hit["id"], "kind": kind, "title": title,
                                "value": value, "updated": True})
            return
        if title in by_title:
            hit = by_title[title]
            if hit.get("value") != value:
                chat_repo.update_session_memory_value(hit["id"], value)
                hit["value"] = value
            return
        mid = uid("sm")
        chat_repo.insert_session_memory(mid, rsid, kind, title, value)
        rec = {"id": mid, "kind": kind, "title": title, "value": value}
        by_title[title] = rec
        if slot_prefix:
            by_slot[slot_prefix] = rec
        changed.append(rec)

    for slot_prefix, pattern, kind, title_tpl in _EXTRACT_RULES:
        u_matches = list(re.finditer(pattern, user_text, flags=re.IGNORECASE)) if user_text else []
        if u_matches:
            m = u_matches[-1]
        elif kind != "decision" and reply_text:
            r_matches = list(re.finditer(pattern, reply_text, flags=re.IGNORECASE))
            m = r_matches[-1] if r_matches else None
        else:
            m = None
        if not m:
            continue
        value = m.group(1).strip()
        if not value:
            continue
        title = title_tpl.format(value)
        # 用户明确「放弃 X」时，若此前存过包含该关键词的「决策：采用…」，一并移除防冲突
        if title.startswith("决策：放弃"):
            adopt = by_slot.get("决策：采用")
            if adopt and value[:4] and value[:4] in (adopt.get("value") or ""):
                chat_repo.delete_session_memory(adopt["id"])
                by_slot.pop("决策：采用", None)
                by_title.pop(adopt.get("title") or "", None)
        _upsert_slot(slot_prefix, kind, title, value)

    # 若本轮仍无机型槽位但用户消息直接指明了飞行器类型（如「帮我生成导弹 Ma6 网格」），自动记入机型槽位
    inferred_v = _infer_vehicle_from_user(user_text)
    if inferred_v and ("机型类别 " not in by_slot or f"机型类别 {inferred_v}" != by_slot["机型类别 "].get("title")):
        # 用户显式切换到另一机型时同样原地更新机型槽位
        _upsert_slot("机型类别 ", "param", f"机型类别 {inferred_v}", inferred_v)

    # 超限裁剪：按最近更新时间保留最新 SESSION_MEMORY_LIMIT 条
    rows = chat_repo.session_memory_ids_desc(rsid)
    if len(rows) > SESSION_MEMORY_LIMIT:
        for r in rows[SESSION_MEMORY_LIMIT:]:
            chat_repo.delete_session_memory(r["id"])
    return changed


def infer_session_domain(sid: str, fallback_text: str = "") -> str:
    """从会话记忆（及当前输入）推断当前活跃领域（如 导弹/飞机/空天飞机），供追问轮次跨轮召回。"""
    rsid = root_session_id(sid)
    v = _infer_vehicle_from_user(fallback_text)
    if v:
        return v
    if not rsid:
        return ""
    for r in reversed(chat_repo.session_memory_prompt_rows(rsid)):
        t = r.get("title") or ""
        if t.startswith("机型类别 "):
            return (r.get("value") or t.replace("机型类别 ", "")).strip()
        cand = _infer_vehicle_from_user(t)
        if cand:
            return cand
    return ""


def session_memory_prompt(sid: str) -> str:
    """将会话记忆渲染为 prompt 段（子智能体自动读取根会话记忆）。无记忆返回空串。"""
    rsid = root_session_id(sid)
    if not rsid:
        return ""
    rows = chat_repo.session_memory_prompt_rows(rsid)
    if not rows:
        return ""
    lines = [f"- {r['title']}" for r in rows]
    return "【会话上下文（已确认的最新参数与决策，若与早期对话不同以此为准）】\n" + "\n".join(lines)


def shared_notes_prompt(sid: str, max_chars: int = 1000) -> tuple[str, int]:
    """渲染当前根会话共享草稿纸（agent_note）摘要，跨轮压缩与父子智能体交接时自动可见。"""
    rsid = root_session_id(sid)
    if not rsid:
        return "", 0
    try:
        from ..repo import agent_repo
        notes = agent_repo.list_notes(rsid)
        if not notes:
            return "", 0
        lines = ["【会话共享草稿纸（各智能体已写入的精确中间值，可用 read_note 读取全文）】"]
        used = len(lines[0])
        for n in notes[:12]:
            k = (n.get("key") or "").strip()
            val = (n.get("value") or "").strip().replace("\n", " ")
            preview = val[:120] + ("…" if len(val) > 120 else "")
            ln = f"- `{k}` = {preview}"
            if used + len(ln) + 1 > max_chars:
                break
            lines.append(ln)
            used += len(ln) + 1
        return "\n".join(lines), len(notes)
    except Exception:
        return "", 0


def get_session_memories(sid: str) -> list[dict]:
    """API 用：返回根会话记忆列表。"""
    return chat_repo.list_session_memories(root_session_id(sid))
