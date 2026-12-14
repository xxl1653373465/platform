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
                   library: str = "", explicit: bool = False) -> tuple[str, dict]:
    """双通道知识检索（v3.50+）：条目摘要 + 知识库原文。

    explicit=True 表示模型主动调用 query_knowledge：
    - 仍严格遵守 agent.rag_mode='off' 与 agent.knowledge_libs 白名单隔离；
    - 绕过面向闲聊/短消息的 skip 门控，避免模型查短关键词（如「水密」）被误拦截。
    """
    try:
        from ..knowledge import facets, gate, retrieve, catalog
        from .. import agent_registry
        kmode, klibs = agent_registry.knowledge_scope(agent)
        if kmode == "off" or (kmode == "mounted" and not klibs):
            return "", {}
        decision = gate.decide(text, agent)
        if decision["action"] == "skip" and not library and not explicit:
            return "", {}
        scene = decision.get("scene") or {}
        top_k = max(limit, int(decision.get("top_k") or 4))

        # ---- 选库（区分显式挂载 strict_scope 与全平台启发式路由）----
        scope: list[str] | None = None
        strict_scope = False
        route_reason = "全库"
        if kmode == "mounted":
            strict_scope = True
            allow = list(klibs or [])
            if library:
                lid = catalog.resolve_library(library)
                if lid and lid in allow:
                    scope, route_reason = [lid], f"智能体挂载指定库 {lid}"
                else:
                    return "", {}
            else:
                scope, route_reason = allow, "智能体挂载白名单"
        else:
            if library:
                lid = catalog.resolve_library(library)
                if lid:
                    scope, route_reason = [lid], f"指定库 {lid}"
            if not scope:
                routed = catalog.route(text)
                if routed:
                    scope, route_reason = routed, "库目录路由"
                elif decision.get("scope"):
                    scope, route_reason = decision["scope"], "场景领域"
        logger.debug("知识选库：%s → %s (strict=%s)", route_reason, scope or "全库", strict_scope)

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

        # ---- 通道 B：hybrid 正文（fts_probe 先 FTS 试探，有命中才补向量；strict_scope 不穿透全库）----
        chunks: list[dict] = []
        try:
            run_hybrid = True
            if decision["action"] == "fts_probe" and not library and not explicit:
                fts_probe_hits = retrieve._fts(text, library_ids=scope, limit=top_k * 2)
                if not fts_probe_hits:
                    run_hybrid = False
            if run_hybrid:
                res = retrieve.hybrid(text, library_ids=scope, top_k=top_k)
                items, _ = gate.filter_items(res.get("items") or [], decision["action"])
                chunks = list(items)
                if len(chunks) < 2 and scope and not strict_scope:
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
    explicit: bool = False,
) -> tuple[str, dict]:
    """带会话级缓存的知识检索。"""
    fn = fetcher or _knowledge_for

    def _call() -> tuple[str, dict]:
        if explicit:
            try:
                return fn(text, limit=limit, agent=agent, library=library, explicit=True)
            except TypeError:
                return fn(text, limit=limit, agent=agent, library=library)
        return fn(text, limit=limit, agent=agent, library=library)

    if session is None:
        return _call()
    key = "|".join([
        " ".join((text or "").split()).lower(), library or "", str(limit),
        ",".join((agent or {}).get("knowledge_libs") or []),
        (agent or {}).get("knowledge_mode") or "",
        (agent or {}).get("rag_mode") or "smart",
        "1" if explicit else "0",
    ])
    hit = session.kb_cache.get(key)
    if hit is not None:
        return hit
    res = _call()
    if len(session.kb_cache) < 64:      # 上限防长会话内存膨胀
        session.kb_cache[key] = res
    return res


def _pick_remote(remote: list[dict], limit: int, must: set[str]) -> list[dict]:
    """按相关性取前 limit 个，但 must（load_tools 申请过的）强制保留。"""
    if not must:
        return remote[:limit]

    def _n(t: dict) -> str:
        return (t.get("tool_id") or t.get("remote_name") or "").lower()

    forced = [t for t in remote if _n(t) in must]
    rest = [t for t in remote if _n(t) not in must]
    return (forced + rest)[:max(limit, len(forced))]
