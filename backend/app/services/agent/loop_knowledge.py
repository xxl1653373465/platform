"""智能体循环的知识检索与能力裁剪子模块（自 loop.py 拆分）。

包含场景识别委托、双通道知识检索（facets 条目 + hybrid 正文）、会话级知识缓存
与 load_tools 强保留远程工具筛选。
"""
from __future__ import annotations

import logging
from typing import Callable

from .context import render_knowledge

logger = logging.getLogger(__name__)


def _detect_scene(text: str) -> dict:
    """场景识别转调平台唯一权威实现 services/scene.py。"""
    from ..scene import detect_scene
    return detect_scene(text)


def _group_libs(groups: dict) -> list[str]:
    """命中来源库名（去重排序），供前端知识节点显示「路由到了哪个库」。"""
    ids: set[str] = {str(c["library_id"]) for c in (groups.get("chunk") or [])
                     if c.get("library_id")}
    for k in ("param", "gate", "method", "experience", "reference"):
        for e in (groups.get(k) or []):
            if e.get("library_id"):
                ids.add(str(e["library_id"]))
    if not ids:
        return []
    try:
        from ..knowledge import catalog
        names = catalog.library_names_map()
    except Exception:
        names = {}
    return [names.get(x, x) for x in sorted(ids)]


def _relevant_chunks(text: str, chunks: list[dict]) -> list[dict]:
    """丢掉与问题无词项重叠的正文段（向量命中段豁免）。"""
    try:
        from ..knowledge.retrieve import _terms
        terms = _terms(text or "")
    except Exception:
        return chunks
    strong = [t.lower() for t in terms if len(t) >= 3]
    weak = [t.lower() for t in terms if len(t) == 2]
    if not strong and not weak:
        return chunks
    out = []
    for c in chunks:
        if c.get("vector_score"):
            out.append(c)
            continue
        blob = (c.get("text") or "").lower()
        if any(t in blob for t in strong) or sum(1 for t in weak if t in blob) >= 3:
            out.append(c)
    return out


def _knowledge_for(text: str, limit: int = 3, agent: dict | None = None,
                   library: str = "") -> tuple[str, dict]:
    """双通道知识检索（v3.50）：条目摘要 + 知识库原文。"""
    try:
        from ..knowledge import facets, gate, retrieve, catalog
        decision = gate.decide(text, agent)
        if decision["action"] == "skip" and not library:
            return "", {}
        scene = decision.get("scene") or {}
        top_k = max(limit, int(decision.get("top_k") or 4))

        # ---- 选库 ----
        scope: list[str] | None = None
        route_reason = "全库"
        if library:
            lid = catalog.resolve_library(library)
            if lid:
                scope, route_reason = [lid], f"指定库 {lid}"
        if not scope:
            cfg = (agent or {}).get("knowledge_libs") or []
            if cfg:
                scope, route_reason = list(cfg), "智能体配置"
        if not scope:
            routed = catalog.route(text)
            if routed:
                scope, route_reason = routed, "库目录路由"
            elif decision.get("scope"):
                scope, route_reason = decision["scope"], "场景领域"
        logger.debug("知识选库：%s → %s", route_reason, scope or "全库")

        groups: dict = {}
        # ---- 通道 A：facets 条目（覆盖 chunk=0 的种子库）----
        try:
            res = facets.resolve_for(domain=scene.get("domain", ""),
                                     part=scene.get("part", ""),
                                     stage=scene.get("stage", ""), limit=limit,
                                     query_text=text, library_ids=scope)
            groups = dict(res.get("groups") or {})
        except Exception as exc:
            logger.debug("条目通道降级：%s", exc)

        # ---- 通道 B：hybrid 正文 ----
        chunks: list[dict] = []
        try:
            res = retrieve.hybrid(text, library_ids=scope, top_k=top_k)
            items, _ = gate.filter_items(res.get("items") or [], decision["action"])
            chunks = list(items)
            if len(chunks) < 2 and scope:
                res2 = retrieve.hybrid(text, None, top_k=top_k)
                more, _ = gate.filter_items(res2.get("items") or [], decision["action"])
                seen = {c.get("chunk_id") for c in chunks}
                chunks += [c for c in more if c.get("chunk_id") not in seen]
        except Exception as exc:
            logger.debug("正文通道降级：%s", exc)

        chunks = _relevant_chunks(text, chunks)[:top_k]
        if chunks:
            groups["chunk"] = chunks
        if not groups:
            return "", {}
        names = catalog.library_names_map()
        return render_knowledge(groups, chunks, names), groups
    except Exception as exc:
        logger.warning("知识检索失败：%s", exc)
        return "", {}


def _knowledge_cached(
    text: str,
    limit: int = 3,
    agent: dict | None = None,
    library: str = "",
    session=None,
    fetcher: Callable[..., tuple[str, dict]] | None = None,
) -> tuple[str, dict]:
    """带会话级缓存的知识检索。"""
    fn = fetcher or _knowledge_for
    if session is None:
        return fn(text, limit=limit, agent=agent, library=library)
    key = "|".join([
        " ".join((text or "").split()).lower(), library or "", str(limit),
        ",".join((agent or {}).get("knowledge_libs") or []),
    ])
    hit = session.kb_cache.get(key)
    if hit is not None:
        return hit
    res = fn(text, limit=limit, agent=agent, library=library)
    if len(session.kb_cache) < 64:      # 上限防长会话内存膨胀
        session.kb_cache[key] = res
    return res


def _pick_remote(remote: list[dict], limit: int, must: set[str]) -> list[dict]:
    """按相关性取前 limit 个，但 must（load_tools 申请过的）强制保留。"""
    if not must:
        return remote[:limit]

    def _n(t: dict) -> str:
        return (t.get("remote_name") or t.get("tool_id") or "").lower()

    forced = [t for t in remote if _n(t) in must]
    rest = [t for t in remote if _n(t) not in must]
    return (forced + rest)[:max(limit, len(forced))]
