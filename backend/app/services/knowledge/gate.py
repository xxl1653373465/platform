"""知识检索门控 —— 决定「要不要查 / 查哪里 / 查多少」。

设计原则：
    - 纯规则、离线、零额外模型开销（复用 detect_scene 已有信号）。
    - 两条路线（chat.py 确定性问答 / agent/loop.py 智能体循环）共用同一份决策。
    - 决策可解释：返回 reason 字段，前端展示"为什么查了 / 为什么没查"。
    - 不改变检索引擎本身（retrieve.py），只在调用前做门控、调用后做过滤。

三级决策：
    skip      — 寒暄/确认/纯指令，不检索
    fts_probe — 无明确场景，先 FTS 试探；有命中再补向量
    full      — 场景命中或 agent 要求，走完整 hybrid

相关度过滤（调用后）：
    RRF 分是名次分（≈1/(60+rank)），无量纲意义，不能当相关度。
    改用：双通道命中 → 高置信；单通道 → 看 vector_score 余弦阈值。
"""
from __future__ import annotations


from ..scene import detect_scene
from ...repo import knowledge_repo

# ---------------------------------------------------------------- 常量
# 寒暄/确认/极短无意义消息
_SKIP_WORDS = frozenset([
    "你好", "您好", "hi", "hello", "hey", "在吗", "在不在",
    "好的", "好", "ok", "嗯", "嗯嗯", "明白", "明白了", "了解",
    "谢谢", "感谢", "thanks", "继续", "下一步", "收到",
    "是", "是的", "对", "对的", "行", "可以", "没问题",
])

# 纯指令句式前缀（无疑问词时跳过检索）
_CMD_PREFIXES = ("帮我", "请帮", "启动", "开始", "执行", "运行", "查看", "打开",
                 "关闭", "删除", "停止", "暂停", "刷新", "导出", "下载")

# 疑问/知识需求信号词
_QUESTION_SIGNALS = ("怎么", "如何", "为什么", "什么", "多少", "哪", "是否",
                     "能不能", "有没有", "区别", "原理", "方法", "参数",
                     "经验", "规范", "标准", "建议", "推荐", "?", "？")

# 向量余弦相似度阈值（单通道命中时）
VEC_SCORE_THRESHOLD = 0.35


# ---------------------------------------------------------------- 决策
def decide(content: str, agent: dict | None = None) -> dict:
    """返回检索决策。

    Returns:
        {
            "action": "skip" | "fts_probe" | "full",
            "scope": list[str] | None,   # library_ids（None=全库）
            "top_k": int,
            "reason": str,               # 可解释原因
            "scene": dict,               # detect_scene 结果（复用）
        }
    """
    text = (content or "").strip()
    scene = detect_scene(text)

    # ---- agent 级开关 ----
    rag_mode = (agent or {}).get("rag_mode") or "smart"
    if rag_mode == "off":
        return {"action": "skip", "scope": None, "top_k": 0,
                "reason": f"智能体 {(agent or {}).get('name', '')} 关闭了知识检索",
                "scene": scene}
    if rag_mode == "always":
        scope = _scope_by_scene(scene)
        return {"action": "full", "scope": scope, "top_k": 6,
                "reason": "智能体配置为始终检索", "scene": scene}

    # ---- 第一层：快速跳过 ----
    lower = text.lower().rstrip("。.!！~～")
    if lower in _SKIP_WORDS:
        return {"action": "skip", "scope": None, "top_k": 0,
                "reason": "寒暄/确认消息，无需检索", "scene": scene}
    if len(text) <= 3 and not scene["domain"] and not scene["stage"]:
        return {"action": "skip", "scope": None, "top_k": 0,
                "reason": "极短消息且无领域信号", "scene": scene}
    # 纯指令 + 无疑问词 + 无场景
    if (any(text.startswith(p) for p in _CMD_PREFIXES)
            and not any(s in text for s in _QUESTION_SIGNALS)
            and not scene["domain"] and not scene["stage"]):
        return {"action": "skip", "scope": None, "top_k": 0,
                "reason": "纯操作指令，无需知识检索", "scene": scene}

    # ---- 第二层：场景驱动 ----
    if scene["domain"] or scene["stage"]:
        scope = _scope_by_scene(scene)
        parts = [v for v in (scene["domain"], scene["part"], scene["stage"]) if v]
        return {"action": "full", "scope": scope, "top_k": 6,
                "reason": f"场景命中：{' / '.join(parts)}", "scene": scene}

    # ---- 第三层：无场景但有知识需求信号 → FTS 试探 ----
    has_question = any(s in text for s in _QUESTION_SIGNALS)
    if has_question or len(text) >= 10:
        return {"action": "fts_probe", "scope": None, "top_k": 4,
                "reason": "无明确场景，FTS 试探后决定是否补向量", "scene": scene}

    # 兜底：短消息无信号
    return {"action": "skip", "scope": None, "top_k": 0,
            "reason": "消息较短且无知识需求信号", "scene": scene}


def _scope_by_scene(scene: dict) -> list[str] | None:
    """按场景领域定位知识库：同时纳入对应领域库（含中英文短码）与「通用/general」公共规范库，未命中退全库。"""
    domain = (scene.get("domain") or "").strip()
    if not domain:
        return None
    candidates = [domain, "通用", "general"]
    try:
        from .facets import _norm_domain, BUILTIN_TAGS
        code = _norm_domain(domain)
        if code:
            candidates.append(code)
            for fid, c, zh_name, _, _ in BUILTIN_TAGS:
                if fid == "domain" and c == code:
                    candidates.append(zh_name)
    except Exception:
        pass
    rows = knowledge_repo.library_ids_by_domains(candidates)
    ids = [r["library_id"] for r in rows]
    return ids or None  # 没有匹配的库 → 全库兜底


# ---------------------------------------------------------------- 相关度过滤
def filter_items(items: list[dict], action: str) -> tuple[list[dict], int]:
    """过滤低相关度检索结果，防止无关片段注入 prompt。

    规则：
        - 双通道命中（fts_rank + vec_rank 都有）→ 保留（高置信）
        - 仅向量命中 → vector_score >= VEC_SCORE_THRESHOLD 才保留
        - 仅 FTS 命中 → 保留（关键词精确匹配本身有意义）
        - fts_probe 模式下无向量分 → 全部保留（FTS 命中即有意义）

    Returns:
        (filtered_items, removed_count)
    """
    if not items:
        return [], 0
    kept = []
    for it in items:
        has_fts = it.get("fts_rank") is not None
        has_vec = it.get("vec_rank") is not None
        if has_fts and has_vec:
            kept.append(it)  # 双通道，高置信
        elif has_fts:
            kept.append(it)  # 纯 FTS 精确匹配
        elif has_vec:
            vs = it.get("vector_score") or 0
            if vs >= VEC_SCORE_THRESHOLD:
                kept.append(it)
            # else: 低相关度向量命中，丢弃
        else:
            kept.append(it)  # 无排名信息（兜底），保留
    return kept, len(items) - len(kept)
