"""多模态知识库 API：以图搜图/以文搜图、缺陷对比验证、网格生成前模型识别。"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse

from ..core.errors import err
from ..core.security import current_user, require, scope_visible
from ..repo import knowledge_repo, multimodal_repo
from ..services.knowledge import multimodal as mm

router = APIRouter(prefix="/api/v1/knowledge/multimodal", tags=["multimodal-knowledge"])


def _lib_scope_map() -> dict[str, dict]:
    try:
        return {lib["library_id"]: lib for lib in knowledge_repo.list_libraries()}
    except Exception:
        return {}


def _item_visible(cu: dict, item: dict, lib_map: dict[str, dict]) -> bool:
    lid = (item or {}).get("library_id") or ""
    if not lid:
        return scope_visible(cu, {"scope": "全平台"})
    lib = lib_map.get(lid)
    if not lib:
        return scope_visible(cu, {"scope": "全平台"})
    return scope_visible(cu, lib)


def _filter_search_hits(cu: dict, res: dict) -> dict:
    lib_map = _lib_scope_map()
    hits = [h for h in (res.get("hits") or []) if _item_visible(cu, h.get("item") or {}, lib_map)]
    for idx, h in enumerate(hits, 1):
        h["rank"] = idx
    return {**res, "hits": hits, "total": len(hits)}


@router.get("/status")
def mm_status():
    """多模态向量模型、Milvus 通道与已入库资产统计。"""
    return mm.status()


@router.get("/items")
def mm_list_items(
    request: Request,
    library_id: str = "",
    asset_type: str = "",
    vehicle_category: str = "",
    defect_type: str = "",
    limit: int = 100,
):
    cu = current_user(request)
    require(cu, "knowledge_read")
    items = multimodal_repo.list_image_items(
        library_id=library_id,
        asset_type=asset_type,
        vehicle_category=vehicle_category,
        defect_type=defect_type,
        limit=limit,
    )
    lib_map = _lib_scope_map()
    visible = [it for it in items if _item_visible(cu, it, lib_map)]
    return {"items": visible, "total": len(visible)}


@router.get("/items/{item_id}/raw")
def mm_get_item_raw(item_id: int, request: Request):
    """读取多模态样本原始图像（带 RBAC 可见性与安全目录边界校验）。"""
    cu = current_user(request)
    require(cu, "knowledge_read")
    try:
        path, mime, item = mm.raw_image_file(item_id)
    except FileNotFoundError as exc:
        raise err("NOT_FOUND", str(exc)) from exc
    if not _item_visible(cu, item, _lib_scope_map()):
        raise err("SCOPE_FORBIDDEN", "当前角色无权查看该知识库下的多模态样本")
    return FileResponse(str(path), media_type=mime)


@router.post("/items/image")
async def mm_ingest_image(
    request: Request,
    file: UploadFile = File(...),
    library_id: str = Form(""),
    entry_id: str = Form(""),
    asset_type: str = Form("defect"),
    title: str = Form(""),
    description: str = Form(""),
    vehicle_category: str = Form(""),
    defect_type: str = Form(""),
    view_angle: str = Form(""),
    tags_json: str = Form("[]"),
    source: str = Form("gridstar"),
    fuse_text_weight: float = Form(0.0),
    model_id: str = Form(""),
):
    cu = current_user(request)
    require(cu, "knowledge_write")
    raw = await file.read()
    if not raw:
        raise err("VALIDATION_ERROR", "图片文件为空")
    try:
        tags = json.loads(tags_json) if tags_json else []
        if not isinstance(tags, list):
            tags = []
    except Exception:
        tags = []
    try:
        return await asyncio.to_thread(
            mm.ingest_image,
            raw,
            filename=file.filename or "gridstar.png",
            library_id=library_id,
            entry_id=entry_id,
            asset_type=asset_type,
            title=title,
            description=description,
            vehicle_category=vehicle_category,
            defect_type=defect_type,
            view_angle=view_angle,
            tags=tags,
            source=source,
            fuse_text_weight=fuse_text_weight,
            model_id=model_id or None,
            created_by=cu["name"],
        )
    except ValueError as exc:
        raise err("VALIDATION_ERROR", str(exc)) from exc


@router.delete("/items/{item_id}")
def mm_delete_item(item_id: int, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    existing = multimodal_repo.get_image_item(item_id)
    if existing and not _item_visible(cu, existing, _lib_scope_map()):
        raise err("SCOPE_FORBIDDEN", "当前角色无权删除该知识库下的多模态样本")
    return mm.delete_image(item_id)


@router.post("/search/image")
async def mm_search_image(
    request: Request,
    file: UploadFile = File(...),
    top_k: int = Form(5),
    library_id: str = Form(""),
    asset_type: str = Form(""),
    vehicle_category: str = Form(""),
    defect_type: str = Form(""),
    hint_text: str = Form(""),
    model_id: str = Form(""),
):
    cu = current_user(request)
    require(cu, "knowledge_read")
    raw = await file.read()
    if not raw:
        raise err("VALIDATION_ERROR", "查询图片为空")
    filters = {
        "library_id": library_id,
        "asset_type": asset_type,
        "vehicle_category": vehicle_category,
        "defect_type": defect_type,
    }
    try:
        res = await asyncio.to_thread(
            mm.search_by_image,
            raw,
            top_k=top_k,
            filters=filters,
            hint_text=hint_text or (file.filename or ""),
            model_id=model_id or None,
        )
    except ValueError as exc:
        raise err("VALIDATION_ERROR", str(exc)) from exc
    return _filter_search_hits(cu, res)


@router.post("/search/text")
def mm_search_text(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_read")
    q = (body.get("query") or "").strip()
    if not q:
        raise err("VALIDATION_ERROR", "query 不能为空")
    filters = {
        "library_id": body.get("library_id") or "",
        "asset_type": body.get("asset_type") or "",
        "vehicle_category": body.get("vehicle_category") or "",
        "defect_type": body.get("defect_type") or "",
    }
    res = mm.search_by_text(
        q,
        top_k=int(body.get("top_k") or 5),
        filters=filters,
        model_id=(body.get("model_id") or None),
    )
    return _filter_search_hits(cu, res)


@router.post("/search/hybrid")
async def mm_search_hybrid(
    request: Request,
    file: UploadFile = File(...),
    query: str = Form(...),
    top_k: int = Form(5),
    image_weight: float = Form(0.7),
    text_weight: float = Form(0.3),
    library_id: str = Form(""),
    asset_type: str = Form(""),
    vehicle_category: str = Form(""),
    model_id: str = Form(""),
):
    cu = current_user(request)
    require(cu, "knowledge_read")
    raw = await file.read()
    if not raw:
        raise err("VALIDATION_ERROR", "查询图片为空")
    filters = {
        "library_id": library_id,
        "asset_type": asset_type,
        "vehicle_category": vehicle_category,
    }
    try:
        res = await asyncio.to_thread(
            mm.hybrid_search,
            raw,
            query,
            top_k=top_k,
            image_weight=image_weight,
            text_weight=text_weight,
            filters=filters,
            model_id=model_id or None,
        )
    except ValueError as exc:
        raise err("VALIDATION_ERROR", str(exc)) from exc
    return _filter_search_hits(cu, res)


@router.post("/verify/defect")
async def mm_verify_defect(
    request: Request,
    predicted_label: str = Form(...),
    confidence: float = Form(...),
    file: UploadFile | None = File(None),
    capture_gridstar: int = Form(0),
    file_name: str = Form(""),
    vehicle_category: str = Form(""),
    hint_text: str = Form(""),
    top_k: int = Form(5),
    detector_version: str = Form(""),
    model_id: str = Form(""),
):
    """缺陷识别结果与知识库检索对比验证（支持上传截图或 capture_gridstar=1 抓拍窗口）。"""
    cu = current_user(request)
    require(cu, "knowledge_read")
    if file is not None:
        raw = await file.read()
        fname = file_name or file.filename or "gridstar_defect.png"
    elif capture_gridstar:
        cap = await asyncio.to_thread(mm.capture_gridstar_screenshot)
        if not cap.get("ok"):
            raise err("SERVICE_UNAVAILABLE", cap.get("error") or "GridStar 截图失败")
        raw = cap["bytes"]
        fname = file_name or "gridstar_live_capture.png"
    else:
        raise err("VALIDATION_ERROR", "请上传 GridStar 缺陷截图 file，或传 capture_gridstar=1 自动抓拍")
    if not raw:
        raise err("VALIDATION_ERROR", "截图内容为空")
    return await asyncio.to_thread(
        mm.verify_defect,
        raw,
        predicted_label=predicted_label,
        detector_confidence=confidence,
        file_name=fname,
        vehicle_category=vehicle_category,
        hint_text=hint_text,
        top_k=top_k,
        detector_version=detector_version,
        model_id=model_id or None,
        created_by=cu["name"],
    )


@router.post("/verify/feedback")
def mm_verify_feedback(body: dict, request: Request):
    require(current_user(request), "train")
    rid = (body.get("record_id") or "").strip()
    gt = (body.get("ground_truth_label") or "").strip()
    if not rid or not gt:
        raise err("VALIDATION_ERROR", "record_id 与 ground_truth_label 均不能为空")
    ok = mm.submit_verification_feedback(rid, gt)
    if not ok:
        raise err("NOT_FOUND", f"未找到验证记录：{rid}")
    return {"ok": True, "record_id": rid, "ground_truth_label": gt}


@router.get("/metrics/verification")
def mm_verification_metrics(request: Request, limit: int = 1000):
    require(current_user(request), "knowledge_read")
    return mm.verification_metrics(limit=limit)


@router.post("/classify/model")
async def mm_classify_model(
    request: Request,
    files: list[UploadFile] | None = File(None),
    capture_gridstar: int = Form(0),
    hint_text: str = Form(""),
    top_k: int = Form(5),
    model_id: str = Form(""),
):
    """网格生成前识别当前 GridStar 模型类型（飞机/导弹/空天飞机等），并推荐对应工作流 Skill。"""
    require(current_user(request), "knowledge_read")
    views: list[bytes] = []
    if files:
        for f in files:
            data = await f.read()
            if data:
                views.append(data)
    elif capture_gridstar:
        cap = await asyncio.to_thread(mm.capture_gridstar_screenshot)
        if not cap.get("ok"):
            raise err("SERVICE_UNAVAILABLE", cap.get("error") or "GridStar 截图失败")
        views.append(cap["bytes"])
    if not views:
        raise err("VALIDATION_ERROR", "请上传至少一张视口截图 files，或传 capture_gridstar=1 自动抓拍")
    return await asyncio.to_thread(
        mm.classify_model,
        views,
        hint_text=hint_text,
        top_k=top_k,
        model_id=model_id or None,
    )
