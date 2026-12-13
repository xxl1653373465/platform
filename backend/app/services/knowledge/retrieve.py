from __future__ import annotations
import re
from ...repo import knowledge_repo
from . import vector_store

RRF_K = 60


def _terms(query_text: str) -> list[str]:
    """切词：**强判别项在前**，2-gram 兜底在后（v3.50）。

    原实现长中文串只切 2-gram：「面网格最小角质量闸门」→ 面网/网格/格最/最小/
    小角/角质/质量/量闸。这些 gram 在无关文档（架构设计、几何缺陷）里也大量
    出现，OR 匹配后噪声压倒信号。现在长串额外产 3/4-gram（质量闸门、最小角…），
    判别力强得多；短串（≤6 字）整体作为短语。_fts 据此分两轮检索。
    """
    text = query_text or ""
    strong: list[str] = []
    weak: list[str] = []
    for w in re.findall(r"[A-Za-z0-9_.\-]{2,}", text):
        wl = w.lower()
        (strong if len(wl) >= 3 else weak).append(wl)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if len(run) <= 6:
            strong.append(run)
        else:
            strong.extend(run[i:i + 4] for i in range(len(run) - 3))
            strong.extend(run[i:i + 3] for i in range(len(run) - 2))
        weak.extend(run[i:i + 2] for i in range(len(run) - 1))
    seen, out = set(), []
    for t in strong + weak:
        if t and t not in seen:
            seen.add(t); out.append(t)
    return out[:32]


def _fts(query_text: str, library_ids: list[str] | None, limit: int = 50) -> list[dict]:
    """全文检索：强判别项优先，2-gram 扩召回兜底。

    返回顺序即相关度顺序（hybrid 的 RRF 按名次融合），所以强命中必须排前面。
    """
    terms = _terms(query_text)
    if not terms:
        return []

    def _run(ts: list[str]) -> list[dict]:
        if not ts:
            return []
        m = " OR ".join('"%s"' % t.replace('"', "") for t in ts)
        try:
            return knowledge_repo.fts_search(m, library_ids, limit)
        except Exception:
            return []

    out: list[dict] = []
    seen: set = set()
    for r in _run([t for t in terms if len(t) >= 3]):
        if r["chunk_id"] not in seen:
            seen.add(r["chunk_id"]); out.append(r)
    if len(out) < limit:
        for r in _run(terms):
            if r["chunk_id"] not in seen:
                seen.add(r["chunk_id"]); out.append(r)
                if len(out) >= limit:
                    break
    if out:
        return out[:limit]
    cand = knowledge_repo.chunk_like_search(terms, library_ids)
    scored = []
    for r in cand:
        txt = r.get("text") or ""
        hit = sum(1 for t in terms if t in txt)
        scored.append((hit, r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:limit]]


def _vec(query_text: str, library_ids: list[str] | None, limit: int = 20) -> list[dict]:
    """向量检索：按库的 embed_model 分组，各向量空间分别搜，RRF 按名次融合。

    库 → 模型映射查 knowledge_library；未指定库时搜全部模型空间。
    不同模型的余弦分数量纲不同，不能直接比大小——所以这里只保留各自
    空间内的名次，交给 hybrid() 的 RRF 融合（名次融合天然免疫量纲差异）。
    """
    libs = knowledge_repo.library_embed_models()
    groups: dict[str, list[str] | None] = {}
    if library_ids:
        for r in libs:
            if r["library_id"] in library_ids:
                groups[r["embed_model"]] = (groups.get(r["embed_model"]) or []) + [r["library_id"]]
        # 请求了库但库里没登记（异常数据）→ 兜底本地空间
        if not groups:
            groups["local-bge"] = library_ids
    else:
        for r in libs:
            groups[r["embed_model"]] = (groups.get(r["embed_model"]) or []) + [r["library_id"]]
        if not groups:
            groups["local-bge"] = None
    hits = vector_store.search_multi(query_text, top_k=limit, groups=groups)
    if not hits:
        return []
    ids = list({h["chunk_id"] for h in hits})
    rows = knowledge_repo.chunks_by_ids(ids)
    by = {r["chunk_id"]: r for r in rows}
    # 每个模型空间内按分数排名（search_multi 已按空间顺序返回）
    rank_in_space: dict[str, int] = {}
    out = []
    for h in hits:
        r = by.get(h["chunk_id"])
        if not r:
            continue
        mid = h.get("embed_model", "local-bge")
        rank_in_space[mid] = rank_in_space.get(mid, 0) + 1
        out.append({**r, "vscore": h["score"], "vec_rank": rank_in_space[mid],
                    "embed_model": mid})
    return out


def hybrid(query_text: str, library_ids: list[str] | None = None, top_k: int = 10,
           strategy: str | None = None, rerank_model: str | None = None) -> dict:
    """统一检索入口。

    strategy:
      - hybrid_rrf（默认）：FTS + 向量 RRF 融合
      - vector_only：仅向量
      - fts_only：仅全文
      - hybrid_rerank：RRF 粗排 → Reranker 精排
    rerank_model: 配置中心的 reranker model_id（hybrid_rerank 时必传）
    """
    # 如果未显式传 strategy，尝试从库配置读取（取第一个库的策略）
    if not strategy and library_ids:
        lib = knowledge_repo.library_strategy(library_ids[0])
        if lib:
            strategy = lib.get("retrieve_strategy") or "hybrid_rrf"
            if not rerank_model:
                rerank_model = lib.get("rerank_model")
    strategy = strategy or "hybrid_rrf"
    degraded = []

    # ---- 阶段 1：粗排 ----
    fts_hits = [] if strategy == "vector_only" else _fts(query_text, library_ids)
    vec_hits = [] if strategy == "fts_only" else _vec(query_text, library_ids)
    if strategy != "vector_only" and not fts_hits:
        degraded.append("fts_empty")
    if strategy != "fts_only" and not vec_hits:
        degraded.append("vector_unavailable")

    scores: dict[int, float] = {}
    store: dict[int, dict] = {}
    for rank, r in enumerate(fts_hits, 1):
        cid = r["chunk_id"]
        scores[cid] = scores.get(cid, 0) + 1.0 / (RRF_K + rank)
        store[cid] = {**r, "fts_rank": rank}
    for r in vec_hits:
        cid = r["chunk_id"]
        rank = r.get("vec_rank", 1)
        scores[cid] = scores.get(cid, 0) + 1.0 / (RRF_K + rank)
        store.setdefault(cid, r)["vec_rank"] = rank
        store[cid]["vscore"] = r.get("vscore")

    # 粗排取 top_k * 3 候选给精排（精排需要更多候选才能发挥效果）
    coarse_n = top_k * 3 if strategy == "hybrid_rerank" and rerank_model else top_k
    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:coarse_n]

    # ---- 阶段 2：Reranker 精排（可选） ----
    reranked = False
    if strategy == "hybrid_rerank" and rerank_model and ordered:
        try:
            from .. import llm_config
            cfg = llm_config.resolve(rerank_model, kind="reranker")
            docs = [store[cid].get("text", "")[:512] for cid, _ in ordered]
            results = llm_config.rerank_via_api(cfg, query_text, docs, top_n=top_k)
            # 按精排分数重排
            new_ordered = []
            for item in results[:top_k]:
                idx = item["index"]
                if 0 <= idx < len(ordered):
                    cid, _ = ordered[idx]
                    new_ordered.append((cid, item["relevance_score"]))
                    store[cid]["rerank_score"] = item["relevance_score"]
            if new_ordered:
                ordered = new_ordered
                reranked = True
        except Exception:
            degraded.append("reranker_unavailable")
            ordered = ordered[:top_k]
    else:
        ordered = ordered[:top_k]

    items = []
    for cid, score in ordered:
        r = store[cid]
        items.append({"chunk_id": cid, "library_id": r.get("library_id"), "file_id": r.get("file_id"),
                      "text": r.get("text", ""), "score": round(score, 6),
                      "fts_rank": r.get("fts_rank"), "vec_rank": r.get("vec_rank"),
                      "vector_score": r.get("vscore"),
                      "rerank_score": r.get("rerank_score"),
                      "embed_model": r.get("embed_model", "local-bge")})
    return {"query": query_text, "items": items, "degraded": degraded,
            "strategy": strategy, "reranked": reranked,
            "channels": {"fts": len(fts_hits), "vector": len(vec_hits)}, "rrf_k": RRF_K}
