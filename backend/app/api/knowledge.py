from __future__ import annotations
import json
from fastapi import APIRouter, Request, UploadFile, File, Form
from ..core.security import current_user, require, filter_scope
from ..core.db import uid
from ..core.errors import err
from ..core import events
from ..services.knowledge import ingest as ingest_mod
from ..services.knowledge import retrieve, vector_store, embed, catalog
from ..services import graph, approvals
from ..repo import knowledge_repo
from .schemas import VectorQueryRequest, KnowledgeQARequest

router = APIRouter(prefix="/api/v1", tags=["knowledge"])


@router.get("/knowledge/categories")
def categories():
    return {"items": knowledge_repo.list_categories()}


@router.post("/knowledge/categories")
def add_category(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    cid = uid("cat-")
    knowledge_repo.insert_category(cid, body.get("name", "新分类"), body.get("parent_id"))
    return {"id": cid}


@router.get("/knowledge/libraries")
def libraries(request: Request):
    cu = current_user(request)
    rows = filter_scope(cu, knowledge_repo.list_libraries())
    # 统一分类标签：库也挂全平台共用章节，界面按同一套维度筛选
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("kb_library", [r["library_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["facet_tags"] = ft.get(r["library_id"], [])
    return {"items": rows}


@router.get("/knowledge/presets")
def knowledge_presets():
    """建库推荐搭配：根据当前已配置的模型，给出推荐的向量+Reranker+检索策略组合。

    内网部署场景：用户添加自己的 embedding / reranker 后，这里自动推荐最佳搭配。
    """
    from ..services import llm_config
    from ..services.knowledge import embed
    emb_status = embed.status()
    embed_models = llm_config.list_models(kind="embedding")
    rerank_models = llm_config.list_models(kind="reranker")
    presets = []
    # 方案 1：本地轻量（零配置即可用）
    presets.append({
        "id": "local_light", "name": "本地轻量（开箱即用）",
        "desc": "本地 bge-small-zh 512 维 + FTS5 全文 + RRF 融合，无需网络，适合快速验证。",
        "embed_model": "local-bge", "embed_label": "本地 bge-small-zh（512 维）",
        "rerank_model": None, "rerank_label": None,
        "retrieve_strategy": "hybrid_rrf", "strategy_label": "混合检索（FTS + 向量 RRF）",
        "chunk_size": 512, "chunk_overlap": 64, "chunk_strategy": "semantic",
        "tags": ["零配置", "离线可用"],
    })
    # 方案 2：远程向量 + 混合检索（有 embedding 模型时推荐）
    if embed_models:
        best = embed_models[0]
        presets.append({
            "id": "remote_hybrid", "name": "远程向量 + 混合检索",
            "desc": f"使用 {best['label']} 做嵌入，FTS + 向量 RRF 融合，语义理解更强。",
            "embed_model": best["model_id"], "embed_label": best["label"],
            "rerank_model": None, "rerank_label": None,
            "retrieve_strategy": "hybrid_rrf", "strategy_label": "混合检索（FTS + 向量 RRF）",
            "chunk_size": 512, "chunk_overlap": 64, "chunk_strategy": "semantic",
            "tags": ["语义增强"],
        })
    # 方案 3：远程向量 + Reranker 精排（最佳效果）
    if embed_models and rerank_models:
        best_e = embed_models[0]
        best_r = rerank_models[0]
        presets.append({
            "id": "full_pipeline", "name": "向量 + Reranker 精排（推荐）",
            "desc": f"{best_e['label']} 嵌入 → RRF 粗排 → {best_r['label']} 精排，三阶段检索效果最佳。",
            "embed_model": best_e["model_id"], "embed_label": best_e["label"],
            "rerank_model": best_r["model_id"], "rerank_label": best_r["label"],
            "retrieve_strategy": "hybrid_rerank", "strategy_label": "混合 + Reranker 精排",
            "chunk_size": 512, "chunk_overlap": 64, "chunk_strategy": "semantic",
            "tags": ["最佳效果", "三阶段"],
        })
    # 方案 4：纯向量（适合语义搜索场景）
    if embed_models:
        best = embed_models[0]
        presets.append({
            "id": "vector_only", "name": "纯向量语义检索",
            "desc": f"仅用 {best['label']} 做向量相似度检索，适合语义问答、相似文档发现。",
            "embed_model": best["model_id"], "embed_label": best["label"],
            "rerank_model": None, "rerank_label": None,
            "retrieve_strategy": "vector_only", "strategy_label": "纯向量检索",
            "chunk_size": 768, "chunk_overlap": 128, "chunk_strategy": "semantic",
            "tags": ["语义搜索"],
        })
    return {
        "presets": presets,
        "available": {
            "local_embed": emb_status["available"],
            "embed_models": [{"model_id": m["model_id"], "label": m["label"], "dimension": m.get("dimension") or 0} for m in embed_models],
            "rerank_models": [{"model_id": m["model_id"], "label": m["label"]} for m in rerank_models],
        },
        "strategies": [
            {"id": "hybrid_rrf", "name": "混合检索（FTS + 向量 RRF）", "desc": "全文关键词 + 向量语义，RRF 名次融合，兼顾精确匹配与语义理解"},
            {"id": "hybrid_rerank", "name": "混合 + Reranker 精排", "desc": "RRF 粗排后由 Reranker 交叉编码精排，效果最佳但需额外模型"},
            {"id": "vector_only", "name": "纯向量检索", "desc": "仅向量相似度，适合语义问答"},
            {"id": "fts_only", "name": "纯全文检索", "desc": "仅 FTS5 关键词匹配，零模型依赖，适合精确术语搜索"},
        ],
    }


@router.post("/knowledge/libraries")
def create_library(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    # 应用领域：取自分类体系「应用领域」维度的既有标签（可新增标签后再选）。
    domain: str = (body.get("domain") or "").strip()
    if domain:
        from ..services.knowledge import facets
        names = {t["name"] for t in facets.list_tags("domain")}
        codes = {t.get("code") for t in facets.list_tags("domain")}
        if domain not in names and domain not in codes:
            raise err("VALIDATION_ERROR", f"领域「{domain}」不在分类体系的应用领域标签中，请先在分类体系新增")
    # 向量模型：local-bge（本地）或模型配置中心已登记的 embedding 模型。
    embed_model = (body.get("embed_model") or "local-bge").strip()
    if embed_model != "local-bge":
        m = knowledge_repo.get_model_kind(embed_model)
        if not m:
            raise err("VALIDATION_ERROR", f"向量模型不存在：{embed_model}")
        if m["kind"] != "embedding":
            raise err("VALIDATION_ERROR", "所选模型不是 embedding 类型")
        if not m["enabled"]:
            raise err("VALIDATION_ERROR", "所选向量模型已停用")
    # v3.23 #65 对齐原型「新建知识库」弹窗：分块策略/大小/重叠、向量库、直读存放位置。
    # 校验口径与原型一致：分块 64–4096 tokens，重叠 0–分块的一半。
    mode = body.get("mode", "vector")
    try:
        chunk_size = int(body.get("chunk_size") or 512)
        chunk_overlap = int(v if (v := body.get("chunk_overlap")) is not None else 64)
    except (TypeError, ValueError):
        raise err("VALIDATION_ERROR", "分块大小/重叠必须是整数") from None
    if not 64 <= chunk_size <= 4096:
        raise err("VALIDATION_ERROR", "分块大小需在 64–4096 tokens 之间")
    if not 0 <= chunk_overlap <= chunk_size // 2:
        raise err("VALIDATION_ERROR", f"重叠长度需在 0–{chunk_size // 2} tokens 之间（不超过分块大小一半）")
    strategy = body.get("chunk_strategy") or "semantic"
    if strategy not in ("semantic", "paragraph", "fixed"):
        raise err("VALIDATION_ERROR", "分块策略只能是 semantic / paragraph / fixed")
    folder = (body.get("folder") or "").strip()
    if mode == "direct" and not folder:
        raise err("VALIDATION_ERROR", "大模型直读模式必须指定文件夹路径")
    # v3.26：Reranker（可选）+ 检索策略
    rerank_model = (body.get("rerank_model") or "").strip() or None
    if rerank_model:
        rm = knowledge_repo.get_model_kind(rerank_model)
        if not rm:
            raise err("VALIDATION_ERROR", f"Reranker 模型不存在：{rerank_model}")
        if rm["kind"] != "reranker":
            raise err("VALIDATION_ERROR", "所选模型不是 reranker 类型")
        if not rm["enabled"]:
            raise err("VALIDATION_ERROR", "所选 Reranker 已停用")
    retrieve_strategy = body.get("retrieve_strategy") or "hybrid_rrf"
    if retrieve_strategy not in ("hybrid_rrf", "vector_only", "fts_only", "hybrid_rerank"):
        raise err("VALIDATION_ERROR", "检索策略只能是 hybrid_rrf / vector_only / fts_only / hybrid_rerank")
    if retrieve_strategy == "hybrid_rerank" and not rerank_model:
        raise err("VALIDATION_ERROR", "混合+精排策略需要选择 Reranker 模型")
    lid = uid("lib-")
    knowledge_repo.insert_library(lid, body.get("name", "新知识库"), body.get("description", ""),
                                  body.get("scope", "全平台"), body.get("color", "#1f5fbf"), mode, folder,
                                  cu["name"], domain or "", embed_model, strategy, chunk_size, chunk_overlap,
                                  body.get("vector_store") or "Milvus Lite（本地）",
                                  body.get("storage_type") or "local", rerank_model, retrieve_strategy)
    # 统一分类：建库时直接选全平台共用章节。没传 tag_ids 但传了 domain 时，
    # 自动把应用领域挂上，保证「分类体系」页与库列表口径一致。
    try:
        from ..services import taxonomy
        ids = body.get("tag_ids")
        if ids is None and domain:
            from ..services.knowledge import facets as _f
            ids = [t["tag_id"] for t in _f.list_tags("domain")
                   if t["name"] == domain or t.get("code") == domain]
        if ids:
            taxonomy.set_tags("kb_library", lid, ids)
    except Exception:
        pass
    events.publish("knowledge.library.created", {"library_id": lid, "name": body.get("name"),
                                                 "domain": domain, "embed_model": embed_model},
                   producer="KnowledgeService")
    catalog.invalidate()   # 建库后让智能体知识目录立即反映新库（否则最长陈旧 60s）
    return {"library_id": lid}


@router.patch("/knowledge/libraries/{library_id}")
def edit_library(library_id: str, body: dict, request: Request):
    """改库信息（含检索策略、Reranker 与后续入库分块参数）。
    注意：已有实际向量后不允许换 embed_model —— 不同模型的向量不可混检。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    lib = knowledge_repo.get_library(library_id)
    if not lib:
        raise err("NOT_FOUND", "知识库不存在")
    allowed = {k: v for k, v in body.items() if k in ("name", "description", "scope", "color", "domain", "folder")}
    if "domain" in allowed and allowed["domain"]:
        from ..services.knowledge import facets
        names = {t["name"] for t in facets.list_tags("domain")}
        codes = {t.get("code") for t in facets.list_tags("domain")}
        if allowed["domain"] not in names and allowed["domain"] not in codes:
            raise err("VALIDATION_ERROR", f"领域「{allowed['domain']}」不在分类体系的应用领域标签中")
    if "embed_model" in body and body["embed_model"] != (lib.get("embed_model") or "local-bge"):
        if (lib.get("vectors") or 0) > 0:
            raise err("VALIDATION_ERROR", "该库已有向量，不能直接换向量模型（向量空间不兼容）。请新建库选择新模型后迁移文档。")
        em = (body["embed_model"] or "local-bge").strip()
        if em != "local-bge":
            m = knowledge_repo.get_model_kind(em)
            if not m or m["kind"] != "embedding" or not m["enabled"]:
                raise err("VALIDATION_ERROR", f"所选向量模型不可用：{em}")
        allowed["embed_model"] = em
    if "chunk_strategy" in body:
        cs = body["chunk_strategy"] or "semantic"
        if cs not in ("semantic", "paragraph", "fixed"):
            raise err("VALIDATION_ERROR", "分块策略只能是 semantic / paragraph / fixed")
        allowed["chunk_strategy"] = cs
    if "chunk_size" in body or "chunk_overlap" in body:
        try:
            csize = int(body.get("chunk_size", lib.get("chunk_size") or 512))
            cover = int(body["chunk_overlap"]) if "chunk_overlap" in body and body["chunk_overlap"] is not None else int(lib.get("chunk_overlap") or 64)
        except (TypeError, ValueError):
            raise err("VALIDATION_ERROR", "分块大小/重叠必须是整数") from None
        if not 64 <= csize <= 4096:
            raise err("VALIDATION_ERROR", "分块大小需在 64–4096 tokens 之间")
        if not 0 <= cover <= csize // 2:
            raise err("VALIDATION_ERROR", f"重叠长度需在 0–{csize // 2} tokens 之间")
        allowed["chunk_size"] = csize
        allowed["chunk_overlap"] = cover
    if "rerank_model" in body:
        rm_id = (body.get("rerank_model") or "").strip() or None
        if rm_id:
            rm = knowledge_repo.get_model_kind(rm_id)
            if not rm or rm["kind"] != "reranker" or not rm["enabled"]:
                raise err("VALIDATION_ERROR", f"Reranker 模型不可用：{rm_id}")
        allowed["rerank_model"] = rm_id
    if "retrieve_strategy" in body:
        rs = body.get("retrieve_strategy") or "hybrid_rrf"
        if rs not in ("hybrid_rrf", "vector_only", "fts_only", "hybrid_rerank"):
            raise err("VALIDATION_ERROR", "检索策略只能是 hybrid_rrf / vector_only / fts_only / hybrid_rerank")
        eff_rm = allowed.get("rerank_model", lib.get("rerank_model"))
        if rs == "hybrid_rerank" and not eff_rm:
            raise err("VALIDATION_ERROR", "混合+精排策略需要选择 Reranker 模型")
        allowed["retrieve_strategy"] = rs
    knowledge_repo.update_library(library_id, allowed)
    if body.get("tag_ids") is not None:
        try:
            from ..services import taxonomy
            taxonomy.set_tags("kb_library", library_id, body.get("tag_ids") or [])
        except Exception:
            pass
    catalog.invalidate()   # 库名/描述/领域是路由打分信号，改后立即失效目录
    return {"ok": True}


@router.delete("/knowledge/libraries/{library_id}")
def delete_library(library_id: str, request: Request):
    """删除整个知识库：委托 ingest.purge_library 原子级联清理文本/多模态/图谱/分类与磁盘文件。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    return ingest_mod.purge_library(library_id)


_SUPPORTED_BINARY_DOC_EXTS = {".pdf", ".docx", ".xlsx", ".pptx"}
_REJECTED_DOC_EXTS = {".xls", ".doc", ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".dll"}


def _validate_upload(filename: str, raw: bytes) -> None:
    """校验上传文档大小上限与格式合法性（防止超大文件 OOM 或未支持二进制格式入库）。"""
    import os
    from pathlib import Path
    if not raw:
        raise err("VALIDATION_ERROR", "文件为空")
    max_mb = max(1, int(os.environ.get("CFD_MAX_UPLOAD_MB", "50")))
    if len(raw) > max_mb * 1024 * 1024:
        raise err("VALIDATION_ERROR", f"文件超过大小上限（最大 {max_mb} MB）")
    ext = Path(filename or "").suffix.lower()
    if ext in _REJECTED_DOC_EXTS:
        raise err("VALIDATION_ERROR", f"暂不支持直接解析 {ext} 格式，请转换为 .pdf / .docx / .xlsx / .pptx / .md / .txt 后上传")
    is_utf16 = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    if ext not in _SUPPORTED_BINARY_DOC_EXTS and not is_utf16 and b"\x00" in raw[:8192]:
        raise err("VALIDATION_ERROR", f"不支持将二进制文件（{ext or '未知类型'}）作为纯文本知识入库")


@router.post("/knowledge/libraries/{library_id}/files")
async def upload(library_id: str, request: Request, file: UploadFile = File(...),
                 scope: str = Form("全平台"), chunk_size: int = Form(512)):
    cu = current_user(request)
    require(cu, "knowledge_write")
    raw = await file.read()
    _validate_upload(file.filename or "upload.txt", raw)

    # 入库（解析+分块+嵌入+Milvus RPC）是重同步工作：原来直接在 async 端点里跑，
    # 会冻结整个事件循环（期间所有请求/SSE 停摆）。与 stream 版同口径放工作线程。
    def _work():
        result = ingest_mod.ingest_file(
            library_id, file.filename or "upload.txt", raw, scope, int(chunk_size),
            owner=cu["name"], team=cu.get("team", "") or "", project=cu.get("project", "") or "",
        )
        text = ""
        try:
            text = knowledge_repo.sampled_file_text(result["file_id"])
            graph.extract(result["entry_id"], text, entry_id=result["entry_id"])
        except Exception:
            pass
        # 上传即归类：统一走 taxonomy.add_tags 同步写 taxonomy_link 与 kb_entry_tag，消除双表漂移
        try:
            from ..services.knowledge import facets
            from ..services import taxonomy
            sug = facets.suggest_tags(text, file.filename or "")
            if sug:
                taxonomy.add_tags("kb_entry", result["entry_id"], [s["tag_id"] for s in sug], origin="auto")
            result["auto_tags"] = sug
        except Exception:
            result["auto_tags"] = []
        catalog.invalidate()   # 入库新增条目/分块/标题，目录立即反映
        return result

    import asyncio
    return await asyncio.to_thread(_work)


@router.post("/knowledge/libraries/{library_id}/files/stream")
async def upload_stream(library_id: str, request: Request, file: UploadFile = File(...),
                        scope: str = Form("全平台"), chunk_size: int = Form(512)):
    """上传并**流式**返回解析进度（NDJSON，每行一个 JSON）。

    为什么另开一个端点而不是改老的 /files：
      老端点是「一次性返回结果」，前端只能显示「解析中…」；入库是同步阻塞的，
      等它返回时 100% 早就发生了，SSE 推送再快也只能看到最后一帧。
      这里把入库放到工作线程，主协程边等边把 ingest.progress 事件吐给浏览器，
      于是「上传→解析→分块→向量化→就绪→图谱抽取」六步能真实逐步点亮。
      老端点保留不动，任何已有调用方（含冒烟测试）不受影响。
    """
    import asyncio, threading
    from fastapi.responses import StreamingResponse

    cu = current_user(request)
    require(cu, "knowledge_write")
    raw = await file.read()
    fname = file.filename or "upload.txt"
    _validate_upload(fname, raw)
    holder: dict = {}
    fid = uid("f-")   # 预分配：进度事件按它过滤，不会串到别的文件

    def work():
        try:
            r = ingest_mod.ingest_file(
                library_id, fname, raw, scope, int(chunk_size), file_id=fid,
                owner=cu["name"], team=cu.get("team", "") or "", project=cu.get("project", "") or "",
            )
            sampled = ""
            try:
                sampled = knowledge_repo.sampled_file_text(r["file_id"])
                gr = graph.extract(r["entry_id"], sampled, entry_id=r["entry_id"])
                r["graph"] = {"nodes_added": gr.get("nodes_added", 0), "edges_added": gr.get("edges_added", 0)}
            except Exception:
                r["graph"] = {"nodes_added": 0, "edges_added": 0}
            # 上传即归类：统一走 taxonomy.add_tags 同步双表；失败不影响入库
            try:
                from ..services.knowledge import facets
                from ..services import taxonomy
                sug = facets.suggest_tags(sampled or knowledge_repo.first_chunk_text(r["file_id"]), fname)
                if sug:
                    taxonomy.add_tags("kb_entry", r["entry_id"], [s["tag_id"] for s in sug], origin="auto")
                r["auto_tags"] = sug
            except Exception:
                r["auto_tags"] = []
            holder["result"] = r
            catalog.invalidate()   # 流式入库完成后同样失效目录缓存
        except Exception as exc:
            holder["error"] = {"code": getattr(exc, "code", "VECTOR_INGEST_FAILED"), "message": str(exc)}

    async def gen():
        # 先捕获起始事件游标再启线程，修复工作线程抢先发布 uploaded/parsed 事件被跳过的问题
        last = int(knowledge_repo.max_event_seq())
        t = threading.Thread(target=work, daemon=True)
        t.start()
        yield json.dumps({"step": "uploaded", "percent": 2, "file_id": fid}, ensure_ascii=False) + "\n"
        while True:
            alive_now = t.is_alive()
            if alive_now:
                await asyncio.sleep(0.12)
            evs = await asyncio.to_thread(events.events_since, last, 500, None, ["ingest.progress"])
            for ev in evs:
                last = ev["seq"]
                p = ev.get("payload") or {}
                if p.get("file_id") != fid:
                    continue
                yield json.dumps({"step": p.get("step"), "percent": p.get("percent"),
                                  "file_id": p.get("file_id"), "error": p.get("error")}, ensure_ascii=False) + "\n"
            if not alive_now:
                break
        if holder.get("error"):
            yield json.dumps({"step": "error", "percent": 0, "error": holder["error"]["message"],
                              "code": holder["error"]["code"]}, ensure_ascii=False) + "\n"
            return
        r = holder.get("result") or {}
        yield json.dumps({"step": "graph", "percent": 100, "file_id": r.get("file_id"),
                          "graph": r.get("graph")}, ensure_ascii=False) + "\n"
        yield json.dumps({"step": "done", "percent": 100, "result": r}, ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/knowledge/libraries/{library_id}/ingest/{file_id}")
def ingest_status(library_id: str, file_id: str):
    f = knowledge_repo.get_file(file_id)
    if not f:
        raise err("NOT_FOUND", "入库文件不存在")
    return f


@router.get("/knowledge/libraries/{library_id}/entries")
def entries(library_id: str, search: str = "", scope: str = "", *, request: Request):
    cu = current_user(request)
    rows = filter_scope(cu, knowledge_repo.list_entries(library_id, search, scope))
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("kb_entry", [r["entry_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["facet_tags"] = ft.get(r["entry_id"], [])
    return {"items": rows}


@router.patch("/knowledge/entries/{entry_id}")
def edit_entry(entry_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    allowed = {k: v for k, v in body.items() if k in ("title", "summary", "tags", "scope", "domain", "model", "part")}
    if "tags" in allowed and not isinstance(allowed["tags"], str):
        allowed["tags"] = json.dumps(allowed["tags"], ensure_ascii=False)
    knowledge_repo.update_entry(entry_id, allowed)
    catalog.invalidate()   # 条目标题是路由信号，改后失效目录
    return {"ok": True}


@router.delete("/knowledge/entries/{entry_id}")
def delete_entry(entry_id: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    return ingest_mod.purge_entry(entry_id)


def _visible_library_ids(cu: dict, requested: list[str] | None) -> list[str] | None:
    """按当前用户 RBAC scope 裁剪允许检索的知识库集合；管理员/专家全可见时保持原参避免多余 IN 过滤。"""
    if cu.get("role") in ("admin", "expert"):
        return requested
    all_libs = knowledge_repo.list_libraries()
    vis_ids = [r["library_id"] for r in filter_scope(cu, all_libs)]
    if requested:
        vis_set = set(vis_ids)
        return [lid for lid in requested if lid in vis_set]
    return vis_ids


@router.post("/knowledge/entries/{entry_id}/demote")
def demote(entry_id: str, body: dict | None = None, *, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_approve")
    return approvals.demote(entry_id, bool((body or {}).get("force")), cu["name"])


@router.post("/vector/query")
def vector_query(body: VectorQueryRequest, request: Request):
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "knowledge_read")
    libs = _visible_library_ids(cu, data.get("library_ids") or None)
    if libs is not None and not libs:
        return {"query": data.get("query", ""), "items": [], "degraded": [], "strategy": "hybrid_rrf",
                "reranked": False, "channels": {"fts": 0, "vector": 0}, "rrf_k": retrieve.RRF_K}
    res = retrieve.hybrid(data.get("query", ""), libs, int(data.get("top_k", 10)))
    return res


@router.get("/vector/status")
def vector_status():
    return {"embedding": embed.status(), "vector": vector_store.status()}


@router.post("/knowledge/qa")
def knowledge_qa(body: KnowledgeQARequest, request: Request):
    """知识库测试问答（RAG）：双通道检索（正文段 + 结构化条目）→ LLM 依据片段作答 → 返回答案+引用。

    与 /vector/query 的边界：query 只返回检索片段（调试检索质量），
    qa 在其上补一步「根据用户问题和返回内容生成回答」，并附来源库名，
    供知识库页「测试」页签直接对话验证。
    """
    import re as _re
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "knowledge_read")
    question = (data.get("query") or "").strip()
    if not question:
        raise err("VALIDATION_ERROR", "query 不能为空")
    libs = _visible_library_ids(cu, data.get("library_ids") or None)
    if libs is not None and not libs:
        return {"answer": "当前角色可见范围内暂无匹配的知识库内容。",
                "sources": [], "degraded": [], "model": None, "no_hit": True}
    top_k = int(data.get("top_k", 6))
    rag = retrieve.hybrid(question, libs, top_k)
    # 库 id → 名称/领域：引用要让用户知道「来自哪个库」
    lib_rows = knowledge_repo.library_names()
    lib_map = {r["library_id"]: r for r in lib_rows}
    def _clean(s: str) -> str:
        return _re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", s or "").strip()

    sources = [{"chunk_id": i["chunk_id"], "library_id": i["library_id"],
                "library_name": (lib_map.get(i["library_id"]) or {}).get("name", i["library_id"]),
                "domain": (lib_map.get(i["library_id"]) or {}).get("domain", ""),
                "score": i["score"], "text": _clean(i["text"])[:320]} for i in rag["items"]]
    # 兜底条目通道：覆盖 10 个只有种子条目（vectors=0）的知识库，避免测试问答恒为空
    if len(sources) < 2:
        try:
            from ..services.knowledge import facets
            kr = facets.resolve_for(query_text=question, library_ids=libs, limit=top_k)
            for grp in (kr.get("groups") or {}).values():
                for e in grp:
                    lid = e.get("library_id") or ""
                    body_txt = _clean(f"{e.get('title', '')}：{e.get('summary') or e.get('content') or ''}")
                    if not body_txt:
                        continue
                    sources.append({
                        "chunk_id": e.get("entry_id") or "",
                        "library_id": lid,
                        "library_name": (lib_map.get(lid) or {}).get("name", lid),
                        "domain": (lib_map.get(lid) or {}).get("domain", ""),
                        "score": round(float(e.get("match_score") or 1), 3),
                        "text": body_txt[:320],
                    })
                    if len(sources) >= top_k:
                        break
                if len(sources) >= top_k:
                    break
        except Exception:
            pass
    if not sources:
        return {"answer": "知识库中没有检索到与该问题相关的内容。请先上传文档入库，或换个问法。",
                "sources": [], "degraded": rag["degraded"], "model": None, "no_hit": True}
    ctx = "\n".join(f"[{n+1}]（{s['library_name']}）{s['text']}" for n, s in enumerate(sources))
    prompt = ("你是知识库测试助手。仅依据下面的检索片段回答用户问题，"
              "句末用 [n] 标注依据；片段覆盖不到的部分明确说「知识库未涵盖」，不要编造。\n\n"
              f"检索片段：\n{ctx}\n\n用户问题：{question}")
    from ..services import llm
    try:
        r = llm.chat([{"role": "user", "content": prompt}],
                     model_id=data.get("model_id") or None,
                     temperature=0.2, max_tokens=2048, timeout=90)
        ans = (r.get("content") or "").strip() or "（模型未返回正文，请检查模型配置或重试）"
        return {"answer": ans, "sources": sources, "degraded": rag["degraded"],
                "model": r.get("label") or r.get("model"), "latency_ms": r.get("latency_ms")}
    except Exception as exc:
        # LLM 不可用时降级：直接给检索片段，测试检索链路仍然可用
        err_msg = getattr(exc, "message", None) or str(exc)
        return {"answer": "（LLM 不可用，仅展示检索片段）\n" + "\n".join(
                    f"[{n+1}] {s['text']}" for n, s in enumerate(sources)),
                "sources": sources, "degraded": rag["degraded"] + ["llm_unavailable"],
                "model": None, "llm_error": err_msg}
