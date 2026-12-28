"""多模态知识库数据访问层（kb_image_item / defect_verify_record）。"""
from __future__ import annotations

import json
from ..core.db import execute, now, one, query


def _decode_item(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    try:
        out["tags"] = json.loads(out.pop("tags_json", None) or "[]")
    except Exception:
        out["tags"] = []
    try:
        out["metadata"] = json.loads(out.pop("metadata_json", None) or "{}")
    except Exception:
        out["metadata"] = {}
    return out


def find_image_by_hash(content_hash: str, library_id: str | None = None) -> dict | None:
    if not content_hash:
        return None
    if library_id is not None:
        return _decode_item(
            one("SELECT * FROM kb_image_item WHERE content_hash=? AND library_id=? LIMIT 1",
                (content_hash, library_id))
        )
    return _decode_item(one("SELECT * FROM kb_image_item WHERE content_hash=? LIMIT 1", (content_hash,)))


def count_image_path_refs(image_path: str) -> int:
    """统计磁盘图片文件在多模态条目与缺陷核验台账中的总引用数，归零后才允许物理删除。"""
    if not image_path:
        return 0
    c1 = int((one("SELECT COUNT(*) AS cnt FROM kb_image_item WHERE image_path=?", (image_path,)) or {}).get("cnt") or 0)
    c2 = int((one("SELECT COUNT(*) AS cnt FROM defect_verify_record WHERE image_path=?", (image_path,)) or {}).get("cnt") or 0)
    return c1 + c2


def list_items_by_library(library_id: str) -> list[dict]:
    if not library_id:
        return []
    rows = query("SELECT * FROM kb_image_item WHERE library_id=?", (library_id,))
    return [d for r in rows if (d := _decode_item(r)) is not None]


def list_items_by_entry(entry_id: str) -> list[dict]:
    if not entry_id:
        return []
    rows = query("SELECT * FROM kb_image_item WHERE entry_id=?", (entry_id,))
    return [d for r in rows if (d := _decode_item(r)) is not None]


def get_image_item(item_id: int) -> dict | None:
    return _decode_item(one("SELECT * FROM kb_image_item WHERE item_id=?", (int(item_id),)))


def get_image_items_by_ids(item_ids: list[int]) -> list[dict]:
    if not item_ids:
        return []
    ph = ",".join("?" for _ in item_ids)
    rows = query(f"SELECT * FROM kb_image_item WHERE item_id IN ({ph})", [int(i) for i in item_ids])
    return [d for r in rows if (d := _decode_item(r)) is not None]


def insert_image_item(
    *,
    library_id: str = "",
    entry_id: str = "",
    asset_type: str = "defect",
    title: str = "",
    description: str = "",
    image_path: str = "",
    content_hash: str = "",
    vehicle_category: str = "",
    defect_type: str = "",
    view_angle: str = "",
    embed_model: str = "local-visual-hash",
    vector_dim: int = 128,
    tags: list[str] | None = None,
    metadata: dict | None = None,
    source: str = "gridstar",
    created_by: str = "",
) -> int:
    cur = execute(
        """INSERT INTO kb_image_item(
             library_id, entry_id, asset_type, title, description, image_path,
             content_hash, vehicle_category, defect_type, view_angle, embed_model,
             vector_dim, tags_json, metadata_json, source, created_at, created_by)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            library_id or "",
            entry_id or "",
            asset_type or "defect",
            title or "",
            description or "",
            image_path or "",
            content_hash or "",
            vehicle_category or "",
            defect_type or "",
            view_angle or "",
            embed_model or "local-visual-hash",
            int(vector_dim),
            json.dumps(tags or [], ensure_ascii=False),
            json.dumps(metadata or {}, ensure_ascii=False),
            source or "gridstar",
            now(),
            created_by or "",
        ),
    )
    return int(cur.lastrowid or 0)


def delete_image_item(item_id: int) -> bool:
    cur = execute("DELETE FROM kb_image_item WHERE item_id=?", (int(item_id),))
    return (cur.rowcount or 0) > 0


def list_image_items(
    *,
    library_id: str = "",
    asset_type: str = "",
    vehicle_category: str = "",
    defect_type: str = "",
    limit: int = 100,
) -> list[dict]:
    clauses: list[str] = []
    params: list = []
    for col, val in (
        ("library_id", library_id),
        ("asset_type", asset_type),
        ("vehicle_category", vehicle_category),
        ("defect_type", defect_type),
    ):
        if val:
            clauses.append(f"{col}=?")
            params.append(val)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(int(limit), 500)))
    rows = query(f"SELECT * FROM kb_image_item {where} ORDER BY item_id DESC LIMIT ?", params)
    return [d for r in rows if (d := _decode_item(r)) is not None]


def count_image_items(asset_type: str = "") -> int:
    if asset_type:
        r = one("SELECT COUNT(*) AS cnt FROM kb_image_item WHERE asset_type=?", (asset_type,))
    else:
        r = one("SELECT COUNT(*) AS cnt FROM kb_image_item")
    return int((r or {}).get("cnt") or 0)


def insert_verification_record(
    *,
    record_id: str,
    file_name: str = "",
    predicted_label: str,
    detector_confidence: float,
    kb_consensus_label: str = "",
    kb_consensus_score: float = 0.0,
    top_similarity: float = 0.0,
    status: str,
    is_consistent: bool,
    needs_human_review: bool,
    vehicle_category: str = "",
    image_hash: str = "",
    image_path: str = "",
    label_votes: dict | None = None,
    similar_hits: list | None = None,
    reason: str = "",
    detector_version: str = "",
    metadata: dict | None = None,
    created_by: str = "",
) -> None:
    execute(
        """INSERT INTO defect_verify_record(
             record_id, file_name, predicted_label, detector_confidence,
             kb_consensus_label, kb_consensus_score, top_similarity, status,
             is_consistent, needs_human_review, ground_truth_label,
             vehicle_category, image_hash, image_path, label_votes_json,
             similar_hits_json, reason, detector_version, metadata_json,
             created_at, created_by)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            record_id,
            file_name or "",
            predicted_label,
            float(detector_confidence),
            kb_consensus_label or "",
            float(kb_consensus_score),
            float(top_similarity),
            status,
            1 if is_consistent else 0,
            1 if needs_human_review else 0,
            "",
            vehicle_category or "",
            image_hash or "",
            image_path or "",
            json.dumps(label_votes or {}, ensure_ascii=False),
            json.dumps(similar_hits or [], ensure_ascii=False),
            reason or "",
            detector_version or "",
            json.dumps(metadata or {}, ensure_ascii=False),
            now(),
            created_by or "",
        ),
    )


def update_verification_ground_truth(record_id: str, ground_truth_label: str) -> bool:
    cur = execute(
        "UPDATE defect_verify_record SET ground_truth_label=? WHERE record_id=?",
        (ground_truth_label, record_id),
    )
    return (cur.rowcount or 0) > 0


def list_verification_records(limit: int = 1000) -> list[dict]:
    rows = query(
        "SELECT * FROM defect_verify_record ORDER BY created_at DESC LIMIT ?",
        (max(1, min(int(limit), 5000)),),
    )
    out: list[dict] = []
    for r in rows:
        d = dict(r)
        d["is_consistent"] = bool(d.get("is_consistent"))
        d["needs_human_review"] = bool(d.get("needs_human_review"))
        try:
            d["label_votes"] = json.loads(d.pop("label_votes_json", None) or "{}")
        except Exception:
            d["label_votes"] = {}
        try:
            d["similar_hits"] = json.loads(d.pop("similar_hits_json", None) or "[]")
        except Exception:
            d["similar_hits"] = []
        try:
            d["metadata"] = json.loads(d.pop("metadata_json", None) or "{}")
        except Exception:
            d["metadata"] = {}
        out.append(d)
    return out
