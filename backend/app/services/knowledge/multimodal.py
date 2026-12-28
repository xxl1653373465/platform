"""多模态知识库服务层：以图搜图/以文搜图、缺陷识别对比验证、网格生成前模型识别。

复用平台既有基础设施：
  - Milvus 隔离进程通道（vector_store.mm_upsert / mm_search / mm_delete）
  - SQLite 元数据与审计日志（repo/multimodal_repo.py）
  - GridStar 窗口截图（gridstar_mcp.tools.screen_automation）
  - 内置工作流推荐（builtin_skills/ 下的真实技能目录名）
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from ...core.config import DATA_DIR
from ...core.db import uid
from ...core.security import ensure_under_any
from ...repo import multimodal_repo
from . import mm_embed, vector_store

MM_IMAGE_DIR = DATA_DIR / "knowledge" / "multimodal"
MAX_IMAGE_BYTES = 20 * 1024 * 1024  # 单张图片上限 20MB，防超大载荷打爆内存

_proto_lock = threading.RLock()
_PROTO_CACHE: dict[tuple[str, int], dict[str, list[float]]] = {}

ASSET_TYPES = ("defect", "normal", "model_geometry", "document")
NORMAL_LABELS = {"normal", "ok", "clean", "no_defect", "正常", "无缺陷", "合格"}

VEHICLE_PROMPTS: dict[str, list[str]] = {
    "aircraft": [
        "CFD CAD geometry of a fixed-wing aircraft airplane jet with wings and tail",
        "飞机 固定翼 战斗机 客机 机翼 气动外形 三维网格模型",
    ],
    "missile": [
        "CFD CAD geometry of a slender cylindrical missile projectile with small fins",
        "导弹 弹 细长体 弹体 弹翼 尾翼 气动外形 三维模型",
    ],
    "spaceplane": [
        "CFD CAD geometry of a hypersonic spaceplane lifting body delta wing orbiter",
        "空天飞机 升力体 三角翼 重复使用航天器 气动外形",
    ],
    "rocket": [
        "CFD CAD geometry of a multistage launch vehicle rocket with nose fairing",
        "运载火箭 整流罩 多级箭体 发射飞行器 三维模型",
    ],
    "uav": [
        "CFD CAD geometry of an unmanned aerial vehicle drone UAV",
        "无人机 UAV 轻型飞行器 气动外形 三维模型",
    ],
    "helicopter": [
        "CFD CAD geometry of a helicopter rotorcraft with main rotor blades",
        "直升机 旋翼机 尾桨 气动外形 三维模型",
    ],
}

VEHICLE_LABELS_ZH: dict[str, str] = {
    "aircraft": "飞机",
    "missile": "导弹",
    "spaceplane": "空天飞机",
    "rocket": "运载火箭",
    "uav": "无人机",
    "helicopter": "直升机",
    "unknown": "未知飞行器",
}

# 直接映射到 platform/builtin_skills/ 中已存在的真实工作流 Skill
VEHICLE_WORKFLOW_MAP: dict[str, dict[str, str]] = {
    "aircraft": {"skill": "cfd-meshing-workflow", "preset": "aero_aircraft_subsonic_transonic_bl"},
    "missile": {"skill": "missile-cfd-meshing-workflow", "preset": "aero_missile_slender_supersonic_shock"},
    "spaceplane": {"skill": "aerospace-plane-cfd-meshing-workflow", "preset": "aero_spaceplane_hypersonic_thermal_bl"},
    "rocket": {"skill": "cfd-meshing-workflow", "preset": "aero_rocket_axisymmetric_multi_stage"},
    "uav": {"skill": "cfd-meshing-workflow", "preset": "aero_uav_low_reynolds_fine_wake"},
    "helicopter": {"skill": "cfd-meshing-workflow", "preset": "aero_rotorcraft_sliding_mesh_overset"},
    "unknown": {"skill": "cfd-meshing-workflow", "preset": "aero_general_adaptive_default"},
}

VERIFY_NOVEL_THRESHOLD = 0.45
VERIFY_CONSENSUS_THRESHOLD = 0.60
VERIFY_LOW_CONF_THRESHOLD = 0.55

CLASSIFY_ZERO_SHOT_WEIGHT = 0.45
CLASSIFY_FEW_SHOT_WEIGHT = 0.55
CLASSIFY_MIN_CONFIDENCE = 0.35
CLASSIFY_MIN_MARGIN = 0.08


def _validate_image_bytes(raw: bytes) -> None:
    if not raw:
        raise ValueError("图片内容为空")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(f"单张图片不能超过 {MAX_IMAGE_BYTES // (1024 * 1024)} MB")


def _unlink_if_unreferenced(image_path: str) -> None:
    if not image_path:
        return
    try:
        if multimodal_repo.count_image_path_refs(image_path) <= 0:
            Path(image_path).unlink(missing_ok=True)
    except Exception:
        pass


def raw_image_file(item_id: int) -> tuple[Path, str, dict]:
    """解析并返回多模态样本磁盘路径、MIME 与条目元数据（带目录越界校验）。"""
    item = multimodal_repo.get_image_item(item_id)
    if not item:
        raise FileNotFoundError(f"多模态样本不存在：{item_id}")
    raw_p = item.get("image_path") or ""
    if not raw_p:
        raise FileNotFoundError(f"多模态样本无图片文件：{item_id}")
    resolved = ensure_under_any(Path(raw_p), (MM_IMAGE_DIR, DATA_DIR), label="多模态图片路径")
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"多模态样本文件已丢失：{item_id}")
    head = resolved.read_bytes()[:32]
    mime = mm_embed._detect_image_mime(head)
    return resolved, mime, item


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _save_image_file(raw: bytes, filename: str, content_hash: str) -> str:
    MM_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(filename or "shot.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
        ext = ".png"
    safe_stem = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", Path(filename or "shot").stem)[:40]
    path = MM_IMAGE_DIR / f"{content_hash[:12]}_{safe_stem}{ext}"
    if not path.exists():
        path.write_bytes(raw)
    return str(path)


def _enrich_hits(raw_hits: list[dict], match_mode: str) -> list[dict]:
    if not raw_hits:
        return []
    ids = [int(h["item_id"]) for h in raw_hits]
    rows = multimodal_repo.get_image_items_by_ids(ids)
    by_id = {int(r["item_id"]): r for r in rows}
    out: list[dict] = []
    for rank, h in enumerate(raw_hits, 1):
        item = by_id.get(int(h["item_id"]))
        if not item:
            continue
        out.append({
            "rank": rank,
            "score": round(float(h.get("score", 0.0)), 6),
            "match_mode": match_mode,
            "item": item,
        })
    return out


def status() -> dict[str, Any]:
    return {
        "embedding": mm_embed.status(),
        "vector": vector_store.status(),
        "counts": {
            "total": multimodal_repo.count_image_items(),
            "defect": multimodal_repo.count_image_items("defect"),
            "normal": multimodal_repo.count_image_items("normal"),
            "model_geometry": multimodal_repo.count_image_items("model_geometry"),
        },
        "storage_dir": str(MM_IMAGE_DIR),
    }


def ingest_image(
    raw: bytes,
    *,
    filename: str = "gridstar.png",
    library_id: str = "",
    entry_id: str = "",
    asset_type: str = "defect",
    title: str = "",
    description: str = "",
    vehicle_category: str = "",
    defect_type: str = "",
    view_angle: str = "",
    tags: list[str] | None = None,
    metadata: dict | None = None,
    source: str = "gridstar",
    fuse_text_weight: float = 0.0,
    model_id: str | None = None,
    created_by: str = "",
    deduplicate: bool = True,
) -> dict[str, Any]:
    _validate_image_bytes(raw)
    if asset_type not in ASSET_TYPES:
        raise ValueError(f"asset_type 必须为 {ASSET_TYPES}")

    mid = mm_embed.active_model_id(model_id)
    hint = " ".join(x for x in (title, description, vehicle_category, defect_type, view_angle, filename) if x)

    content_hash = _sha256(raw)
    if deduplicate:
        existing = multimodal_repo.find_image_by_hash(content_hash, library_id=library_id)
        if existing:
            ex_meta = existing.get("metadata") or {}
            # 若此前入库时向量通道暂不可用（vector_ok=False），允许自动补写向量而不重复建行
            if ex_meta.get("vector_ok") is False:
                img_vec = mm_embed.embed_image(raw, hint_text=hint, model_id=mid)
                if fuse_text_weight > 0.0 and hint:
                    txt_vec = mm_embed.embed_text(hint, model_id=mid)
                    iw = max(0.0, 1.0 - float(fuse_text_weight))
                    tw = float(fuse_text_weight)
                    vec = mm_embed.normalize_vec([iw * a + tw * b for a, b in zip(img_vec, txt_vec)])
                else:
                    vec = img_vec
                re_ok = vector_store.mm_upsert(
                    int(existing["item_id"]),
                    vec,
                    library_id=library_id,
                    asset_type=existing.get("asset_type") or asset_type,
                    vehicle_category=existing.get("vehicle_category") or vehicle_category,
                    defect_type=existing.get("defect_type") or defect_type,
                    view_angle=existing.get("view_angle") or view_angle,
                    model_id=existing.get("embed_model") or mid,
                )
                return {"deduplicated": True, "vector_ok": re_ok, "item": existing}
            return {"deduplicated": True, "vector_ok": True, "item": existing}

    img_vec = mm_embed.embed_image(raw, hint_text=hint, model_id=mid)
    if fuse_text_weight > 0.0 and hint:
        txt_vec = mm_embed.embed_text(hint, model_id=mid)
        iw = max(0.0, 1.0 - float(fuse_text_weight))
        tw = float(fuse_text_weight)
        vec = mm_embed.normalize_vec([iw * a + tw * b for a, b in zip(img_vec, txt_vec)])
    else:
        vec = img_vec

    saved_path = _save_image_file(raw, filename, content_hash)
    meta_dict = dict(metadata or {})
    item_id = multimodal_repo.insert_image_item(
        library_id=library_id,
        entry_id=entry_id,
        asset_type=asset_type,
        title=title or Path(filename).stem,
        description=description,
        image_path=saved_path,
        content_hash=content_hash,
        vehicle_category=vehicle_category,
        defect_type=defect_type,
        view_angle=view_angle,
        embed_model=mid,
        vector_dim=len(vec),
        tags=tags,
        metadata=meta_dict,
        source=source,
        created_by=created_by,
    )
    vec_ok = vector_store.mm_upsert(
        item_id,
        vec,
        library_id=library_id,
        asset_type=asset_type,
        vehicle_category=vehicle_category,
        defect_type=defect_type,
        view_angle=view_angle,
        model_id=mid,
    )
    if not vec_ok:
        from ...core.db import execute
        meta_dict["vector_ok"] = False
        execute("UPDATE kb_image_item SET metadata_json=? WHERE item_id=?",
                (json.dumps(meta_dict, ensure_ascii=False), item_id))
    item = multimodal_repo.get_image_item(item_id)
    return {
        "deduplicated": False,
        "vector_ok": vec_ok,
        "embed_model": mid,
        "collection": vector_store._mm_collection_for(mid, len(vec)),
        "item": item,
    }


def delete_image(item_id: int) -> dict[str, Any]:
    item = multimodal_repo.get_image_item(item_id)
    if not item:
        return {"deleted": False, "item_id": int(item_id)}
    vec_ok = vector_store.mm_delete(
        [int(item_id)],
        model_id=item.get("embed_model") or mm_embed.LOCAL_VISUAL_HASH,
        dim=int(item.get("vector_dim") or mm_embed.DEFAULT_FALLBACK_DIM),
    )
    ok = multimodal_repo.delete_image_item(int(item_id))
    _unlink_if_unreferenced(item.get("image_path") or "")
    return {"deleted": ok, "vector_deleted": vec_ok, "item_id": int(item_id)}


def _purge_items(items: list[dict]) -> int:
    if not items:
        return 0
    by_space: dict[tuple[str, int], list[int]] = defaultdict(list)
    paths: set[str] = set()
    for it in items:
        iid = int(it["item_id"])
        em = it.get("embed_model") or mm_embed.LOCAL_VISUAL_HASH
        dim = int(it.get("vector_dim") or mm_embed.DEFAULT_FALLBACK_DIM)
        by_space[(em, dim)].append(iid)
        if it.get("image_path"):
            paths.add(it["image_path"])
        multimodal_repo.delete_image_item(iid)
    for (em, dim), ids in by_space.items():
        vector_store.mm_delete(ids, model_id=em, dim=dim)
    for p in paths:
        _unlink_if_unreferenced(p)
    return len(items)


def purge_by_library(library_id: str) -> int:
    """删除知识库时联动清理其下所有多模态样本、向量与无引用磁盘图片。"""
    return _purge_items(multimodal_repo.list_items_by_library(library_id))


def purge_by_entry(entry_id: str) -> int:
    """删除知识条目时联动清理其挂载的多模态样本、向量与无引用磁盘图片。"""
    return _purge_items(multimodal_repo.list_items_by_entry(entry_id))


def search_by_image(
    raw: bytes,
    *,
    top_k: int = 5,
    filters: dict | None = None,
    hint_text: str = "",
    model_id: str | None = None,
) -> dict[str, Any]:
    _validate_image_bytes(raw)
    mid = mm_embed.active_model_id(model_id)
    qvec = mm_embed.embed_image(raw, hint_text=hint_text, model_id=mid)
    raw_hits = vector_store.mm_search(qvec, top_k=top_k, filters=filters, model_id=mid)
    hits = _enrich_hits(raw_hits, match_mode="image")
    return {"mode": "image", "embed_model": mid, "hits": hits, "total": len(hits)}


def search_by_text(
    query_text: str,
    *,
    top_k: int = 5,
    filters: dict | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    mid = mm_embed.active_model_id(model_id)
    qvec = mm_embed.embed_text(query_text, model_id=mid)
    raw_hits = vector_store.mm_search(qvec, top_k=top_k, filters=filters, model_id=mid)
    hits = _enrich_hits(raw_hits, match_mode="text")
    return {"mode": "text", "query": query_text, "embed_model": mid, "hits": hits, "total": len(hits)}


def hybrid_search(
    raw: bytes,
    query_text: str,
    *,
    top_k: int = 5,
    image_weight: float = 0.7,
    text_weight: float = 0.3,
    filters: dict | None = None,
    model_id: str | None = None,
) -> dict[str, Any]:
    _validate_image_bytes(raw)
    total_w = float(image_weight) + float(text_weight)
    if total_w <= 0:
        raise ValueError("image_weight + text_weight 必须大于 0")
    iw = float(image_weight) / total_w
    tw = float(text_weight) / total_w
    mid = mm_embed.active_model_id(model_id)
    ivec = mm_embed.embed_image(raw, hint_text=query_text, model_id=mid)
    tvec = mm_embed.embed_text(query_text, model_id=mid)
    fused = mm_embed.normalize_vec([iw * a + tw * b for a, b in zip(ivec, tvec)])
    raw_hits = vector_store.mm_search(fused, top_k=top_k, filters=filters, model_id=mid)
    hits = _enrich_hits(raw_hits, match_mode="hybrid")
    return {"mode": "hybrid", "query": query_text, "embed_model": mid, "hits": hits, "total": len(hits)}


def capture_gridstar_screenshot() -> dict[str, Any]:
    """通过平台既有 gridstar_mcp.tools.screen_automation 抓拍当前 GridStar 窗口。

    对接真实 screen_automation._capture_gridstar / CaptureGridStarWindow（返回 JSON 字符串
    `{"status":"success","result":{"image":"<base64>"}}`），同时兼容单元测试 dict 桩。
    不伪造截图：若 GridStar 未运行或缺少依赖，如实返回 ok=False 与明确原因。
    """
    try:
        from gridstar_mcp.tools import screen_automation as sa  # type: ignore
    except Exception as exc:
        return {"ok": False, "error": f"截图模块不可用：{type(exc).__name__}: {exc}"}
    try:
        if hasattr(sa, "_capture_gridstar"):
            res = sa._capture_gridstar(window_title="", activate=True, clean=True)
        elif hasattr(sa, "CaptureGridStarWindow"):
            res = sa.CaptureGridStarWindow()
        else:
            fn = getattr(sa, "capture_window", None) or getattr(sa, "screenshot", None)
            if fn is None:
                return {"ok": False, "error": "screen_automation 未暴露 _capture_gridstar / CaptureGridStarWindow 接口"}
            res = fn()
        if isinstance(res, str):
            try:
                res = json.loads(res)
            except Exception as exc:
                return {"ok": False, "error": f"GridStar 截图返回格式非法：{exc}"}
        if not isinstance(res, dict):
            return {"ok": False, "error": "GridStar 截图未返回有效结构"}
        res_inner = res.get("result")
        inner: dict[str, Any] = res_inner if isinstance(res_inner, dict) else {}
        if res.get("ok") is False or res.get("status") in ("error", "failed"):
            err_msg = res.get("error") or res.get("message") or inner.get("error")
            return {"ok": False, "error": err_msg or "GridStar 截图失败（请确认 GridStar 窗口已打开）"}
        b64 = (
            inner.get("image")
            or inner.get("image_base64")
            or res.get("image")
            or res.get("image_base64")
            or res.get("data")
            or res.get("png_base64")
            or ""
        )
        if not b64:
            return {"ok": False, "error": "GridStar 窗口未返回图像数据（请确认 GridStar 正在运行且未最小化）"}
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        return {"ok": True, "bytes": base64.b64decode(b64), "source": "gridstar_mcp"}
    except Exception as exc:
        return {"ok": False, "error": f"抓拍 GridStar 窗口失败：{type(exc).__name__}: {exc}"}


def _decide_verify_status(
    pred_label: str,
    pred_conf: float,
    consensus_label: str,
    consensus_score: float,
    top_sim: float,
) -> tuple[str, bool, bool, str]:
    if not consensus_label or top_sim < VERIFY_NOVEL_THRESHOLD:
        return (
            "novel_defect",
            False,
            True,
            f"知识库最高相似度 ({top_sim:.3f}) 低于阈值 ({VERIFY_NOVEL_THRESHOLD:.2f})，视为新缺陷/未知案例，建议人工标注并入库。",
        )
    pred_is_normal = pred_label.lower() in NORMAL_LABELS
    kb_is_normal = consensus_label.lower() in NORMAL_LABELS
    if pred_label.lower() == consensus_label.lower():
        if pred_conf >= VERIFY_LOW_CONF_THRESHOLD and consensus_score >= VERIFY_CONSENSUS_THRESHOLD:
            return (
                "confirmed",
                True,
                False,
                f"检测结果「{pred_label}」与知识库共识一致（共识度 {consensus_score:.1%}，最高相似度 {top_sim:.3f}）。",
            )
        return (
            "low_confidence_review",
            True,
            True,
            f"标签一致（「{pred_label}」），但检测置信度 ({pred_conf:.3f}) 或知识库共识度 ({consensus_score:.3f}) 偏低，建议复核。",
        )
    if not pred_is_normal and kb_is_normal and consensus_score >= VERIFY_CONSENSUS_THRESHOLD:
        return (
            "suspected_false_positive",
            False,
            True,
            f"检测报出「{pred_label}」，但相似历史案例多数为「{consensus_label}」（共识度 {consensus_score:.1%}），疑似误报。",
        )
    if consensus_score >= VERIFY_CONSENSUS_THRESHOLD:
        return (
            "suspected_misclassification",
            False,
            True,
            f"检测识别为「{pred_label}」，但知识库相似案例共识为「{consensus_label}」（共识度 {consensus_score:.1%}），疑似错分。",
        )
    return (
        "low_confidence_review",
        False,
        True,
        f"检测识别为「{pred_label}」，但知识库相似案例存在分歧（最高「{consensus_label}」，占比 {consensus_score:.1%}）。",
    )


def verify_defect(
    raw: bytes,
    *,
    predicted_label: str,
    detector_confidence: float,
    file_name: str = "",
    vehicle_category: str = "",
    hint_text: str = "",
    top_k: int = 5,
    detector_version: str = "",
    bbox: list[float] | None = None,
    model_id: str | None = None,
    created_by: str = "",
    persist: bool = True,
) -> dict[str, Any]:
    mid = mm_embed.active_model_id(model_id)
    filters: dict[str, Any] = {"asset_type": ["defect", "normal"]}
    if vehicle_category:
        filters["vehicle_category"] = vehicle_category

    search_hint = " ".join(x for x in (hint_text, file_name) if x)
    res = search_by_image(raw, top_k=top_k, filters=filters, hint_text=search_hint, model_id=mid)
    hits = res["hits"]
    if not hits and vehicle_category:
        res = search_by_image(
            raw, top_k=top_k, filters={"asset_type": ["defect", "normal"]},
            hint_text=search_hint, model_id=mid,
        )
        hits = res["hits"]

    votes: dict[str, float] = defaultdict(float)
    for h in hits:
        item = h["item"]
        lbl = item.get("defect_type") or ("normal" if item.get("asset_type") == "normal" else "unknown")
        pos = max(0.0, float(h["score"]))
        votes[lbl] += pos * pos

    total_w = sum(votes.values())
    norm_votes = {k: round(v / total_w, 4) for k, v in votes.items()} if total_w > 0 else {}
    if norm_votes:
        consensus_label, consensus_score = max(norm_votes.items(), key=lambda p: p[1])
    else:
        consensus_label, consensus_score = "", 0.0

    top_sim = float(hits[0]["score"]) if hits else 0.0
    status_val, is_consistent, needs_review, reason = _decide_verify_status(
        predicted_label, float(detector_confidence), consensus_label, consensus_score, top_sim
    )

    rid = uid("dv-")
    img_hash = _sha256(raw)
    img_path = _save_image_file(raw, file_name or "verify.png", img_hash) if persist else ""
    compact_hits = [
        {
            "item_id": h["item"]["item_id"],
            "title": h["item"]["title"],
            "defect_type": h["item"]["defect_type"],
            "asset_type": h["item"]["asset_type"],
            "score": h["score"],
        }
        for h in hits
    ]

    if persist:
        multimodal_repo.insert_verification_record(
            record_id=rid,
            file_name=file_name,
            predicted_label=predicted_label,
            detector_confidence=float(detector_confidence),
            kb_consensus_label=consensus_label,
            kb_consensus_score=consensus_score,
            top_similarity=top_sim,
            status=status_val,
            is_consistent=is_consistent,
            needs_human_review=needs_review,
            vehicle_category=vehicle_category,
            image_hash=img_hash,
            image_path=img_path,
            label_votes=norm_votes,
            similar_hits=compact_hits,
            reason=reason,
            detector_version=detector_version,
            metadata={"bbox": bbox, "embed_model": mid},
            created_by=created_by,
        )

    return {
        "record_id": rid,
        "status": status_val,
        "predicted_label": predicted_label,
        "detector_confidence": round(float(detector_confidence), 4),
        "kb_consensus_label": consensus_label or None,
        "kb_consensus_score": round(consensus_score, 4),
        "top_similarity": round(top_sim, 4),
        "is_consistent": is_consistent,
        "needs_human_review": needs_review,
        "label_vote_scores": norm_votes,
        "similar_cases": hits,
        "embed_model": mid,
        "reason": reason,
    }


def submit_verification_feedback(record_id: str, ground_truth_label: str) -> bool:
    return multimodal_repo.update_verification_ground_truth(record_id, ground_truth_label)


def verification_metrics(limit: int = 1000) -> dict[str, Any]:
    records = multimodal_repo.list_verification_records(limit=limit)
    total = len(records)
    if total == 0:
        return {
            "total_verifications": 0,
            "status_breakdown": {},
            "kb_agreement_rate": 0.0,
            "review_rate": 0.0,
            "labeled_count": 0,
            "detector_accuracy": None,
            "kb_consensus_accuracy": None,
            "per_label": {},
            "confusion_matrix": {},
        }
    status_counts: dict[str, int] = defaultdict(int)
    consistent = 0
    review = 0
    labeled: list[dict] = []
    for r in records:
        status_counts[r["status"]] += 1
        if r["is_consistent"]:
            consistent += 1
        if r["needs_human_review"]:
            review += 1
        if r.get("ground_truth_label"):
            labeled.append(r)

    det_acc: float | None = None
    kb_acc: float | None = None
    per_label: dict[str, dict[str, float | int]] = {}
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    if labeled:
        det_ok = sum(1 for r in labeled if r["predicted_label"] == r["ground_truth_label"])
        kb_ok = sum(1 for r in labeled if r["kb_consensus_label"] == r["ground_truth_label"])
        det_acc = round(det_ok / len(labeled), 4)
        kb_acc = round(kb_ok / len(labeled), 4)
        labels = sorted({x for r in labeled for x in (r["ground_truth_label"], r["predicted_label"]) if x})
        for r in labeled:
            confusion[r["ground_truth_label"]][r["predicted_label"]] += 1
        for lbl in labels:
            tp = sum(1 for r in labeled if r["ground_truth_label"] == lbl and r["predicted_label"] == lbl)
            fp = sum(1 for r in labeled if r["ground_truth_label"] != lbl and r["predicted_label"] == lbl)
            fn = sum(1 for r in labeled if r["ground_truth_label"] == lbl and r["predicted_label"] != lbl)
            prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
            f1 = (2 * prec * rec) / (prec + rec) if (prec + rec) > 0 else 0.0
            per_label[lbl] = {
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "support": tp + fn,
            }

    return {
        "total_verifications": total,
        "status_breakdown": dict(status_counts),
        "kb_agreement_rate": round(consistent / total, 4),
        "review_rate": round(review / total, 4),
        "labeled_count": len(labeled),
        "detector_accuracy": det_acc,
        "kb_consensus_accuracy": kb_acc,
        "per_label": per_label,
        "confusion_matrix": {k: dict(v) for k, v in confusion.items()},
    }


def _softmax(scores: dict[str, float], temperature: float = 0.25) -> dict[str, float]:
    if not scores:
        return {}
    m = max(scores.values())
    exps = {k: math.exp((v - m) / temperature) for k, v in scores.items()}
    s = sum(exps.values())
    return {k: v / s for k, v in exps.items()} if s > 0 else {}


def _vehicle_prototypes(mid: str, dim: int) -> dict[str, list[float]]:
    """按 (model_id, dim) 缓存 6 类飞行器 Zero-Shot 文本原型向量，避免每次分类重复发起 12 次嵌入调用。"""
    key = (mid, int(dim))
    with _proto_lock:
        cached = _PROTO_CACHE.get(key)
        if cached is not None:
            return cached
    protos: dict[str, list[float]] = {}
    for cat, prompts in VEHICLE_PROMPTS.items():
        pvecs = [np.asarray(mm_embed.embed_text(p, model_id=mid), dtype=np.float64) for p in prompts]
        protos[cat] = mm_embed.normalize_vec(np.mean(pvecs, axis=0).tolist())
    with _proto_lock:
        _PROTO_CACHE[key] = protos
    return protos


def classify_model(
    views: list[bytes],
    *,
    hint_text: str = "",
    top_k: int = 5,
    model_id: str | None = None,
) -> dict[str, Any]:
    """网格生成前识别当前 GridStar 里的飞行器模型类型（飞机/导弹/空天飞机/火箭/无人机/直升机）。"""
    if not views:
        raise ValueError("至少需要一张 GridStar 视口截图")
    for v in views:
        _validate_image_bytes(v)

    mid = mm_embed.active_model_id(model_id)
    # 1. 多视角图像向量均值融合
    view_vecs = [np.asarray(mm_embed.embed_image(v, hint_text=hint_text, model_id=mid), dtype=np.float64) for v in views]
    fused_vec = mm_embed.normalize_vec(np.mean(view_vecs, axis=0).tolist())

    # 2. Zero-Shot 文本原型相似度（带模型级原型缓存）
    protos = _vehicle_prototypes(mid, len(fused_vec))
    raw_zs: dict[str, float] = {
        cat: mm_embed.cosine_sim(fused_vec, proto)
        for cat, proto in protos.items()
    }
    zs_probs = _softmax(raw_zs, temperature=0.25)

    # 3. Few-Shot 知识库几何多视角 k-NN 投票
    raw_hits = vector_store.mm_search(
        fused_vec, top_k=top_k, filters={"asset_type": "model_geometry"}, model_id=mid
    )
    similar_models = _enrich_hits(raw_hits, match_mode="image")
    fs_votes: dict[str, float] = defaultdict(float)
    for h in similar_models:
        cat = h["item"].get("vehicle_category") or ""
        if not cat:
            continue
        pos = max(0.0, float(h["score"]))
        fs_votes[cat] += pos * pos
    fs_total = sum(fs_votes.values())
    fs_probs = {k: v / fs_total for k, v in fs_votes.items()} if fs_total > 0 else {}

    # 4. Zero-Shot + Few-Shot 融合
    all_cats = sorted(set(zs_probs) | set(fs_probs))
    if not fs_probs:
        combined = dict(zs_probs)
        mode = "zero_shot_only"
    else:
        combined = {
            c: CLASSIFY_ZERO_SHOT_WEIGHT * zs_probs.get(c, 0.0)
            + CLASSIFY_FEW_SHOT_WEIGHT * fs_probs.get(c, 0.0)
            for c in all_cats
        }
        mode = "hybrid_zero_and_few_shot"

    ranked = sorted(combined.items(), key=lambda p: p[1], reverse=True)
    top_cat, top_conf = ranked[0] if ranked else ("unknown", 0.0)
    second_conf = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = top_conf - second_conf

    predicted = top_cat if top_conf >= CLASSIFY_MIN_CONFIDENCE else "unknown"
    needs_confirm = top_conf < CLASSIFY_MIN_CONFIDENCE or margin < CLASSIFY_MIN_MARGIN
    wf = VEHICLE_WORKFLOW_MAP.get(predicted, VEHICLE_WORKFLOW_MAP["unknown"])

    return {
        "predicted_category": predicted,
        "label_zh": VEHICLE_LABELS_ZH.get(predicted, predicted),
        "confidence": round(top_conf, 4),
        "margin": round(margin, 4),
        "needs_confirmation": needs_confirm,
        "recommended_skill": wf["skill"],
        "recommended_mesh_preset": wf["preset"],
        "mode": mode,
        "num_views": len(views),
        "embed_model": mid,
        "zero_shot_scores": {k: round(v, 4) for k, v in zs_probs.items()},
        "few_shot_scores": {k: round(v, 4) for k, v in fs_probs.items()},
        "combined_scores": {k: round(v, 4) for k, v in combined.items()},
        "similar_models": similar_models,
    }
