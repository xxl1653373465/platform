from __future__ import annotations
import hashlib, shutil
from pathlib import Path
from fastapi import APIRouter, Request
from ..core.config import BASE_DIR, DATA_DIR, DEMO_DIR, GRIDSTAR_AGENT_ROOT, GS_ROOT
from ..core.db import execute, query, now, uid
from ..core.security import current_user, require, ensure_under_any, safe_path_under

router = APIRouter(prefix="/api/v1", tags=["geometry"])

EXPORT_DIR = DATA_DIR / "geometry" / "exports"
EXPECTED = ["missile.iges", "modelban.iges", "Duct.igs", "Spacecraft.stp", "弹.igs", "1v02.stp"]
CAD_EXT = {".step", ".stp", ".iges", ".igs"}


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _meta(path: Path, expected: bool = False) -> dict:
    exists = path.exists() and path.is_file()
    return {"name": path.name, "path": str(path), "exists": exists,
            "expected": expected, "size": path.stat().st_size if exists else 0,
            "kind": path.suffix.lower().lstrip("."), "modified_at": None if not exists else path.stat().st_mtime}


@router.get("/geometry/files")
def geometry_files(request: Request):
    current_user(request)
    items = []
    seen = set()
    for name in EXPECTED:
        p = DEMO_DIR / name
        items.append(_meta(p, True)); seen.add(name.lower())
    if DEMO_DIR.exists():
        for p in sorted(DEMO_DIR.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file() and p.suffix.lower() in CAD_EXT and p.name.lower() not in seen:
                items.append(_meta(p)); seen.add(p.name.lower())
    return {"demo_dir": str(DEMO_DIR), "items": items,
            "missing": [x["name"] for x in items if x["expected"] and not x["exists"]],
            "note": "真实磁盘扫描；modelban.iges 在当前 demo 目录不存在时明确标记 missing，不伪造。"}


@router.post("/geometry/import")
def geometry_import(body: dict, request: Request):
    current_user(request)
    names = body.get("files") or [x["name"] for x in geometry_files(request)["items"] if x["exists"]]
    out = []
    for name in names:
        p = Path(name)
        if not p.is_absolute():
            p = DEMO_DIR / name
        p = ensure_under_any(p, (DEMO_DIR, DATA_DIR, BASE_DIR, GS_ROOT, GRIDSTAR_AGENT_ROOT / "res" / "demo"), label="几何文件")
        if not p.exists():
            out.append({**_meta(p), "imported": False, "error": "NOT_FOUND"})
            continue
        out.append({**_meta(p), "imported": True, "sha256": _sha(p)})
    return {"ok": True, "items": out, "real_read": True,
            "note": "平台真实读取磁盘文件元数据与 sha256；未做 CAD 几何解析/修复。"}


@router.post("/geometry/export-step")
def export_step(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    kind = body.get("kind") or "import"
    names = body.get("files") or []
    rows = []
    for name in names:
        src = Path(name)
        if not src.is_absolute():
            src = DEMO_DIR / name
        src = ensure_under_any(src, (DEMO_DIR, DATA_DIR, BASE_DIR, GS_ROOT, GRIDSTAR_AGENT_ROOT / "res" / "demo"), label="几何源文件")
        if not src.exists():
            rows.append({"source": str(src), "ok": False, "error": "NOT_FOUND"})
            continue
        stem = src.stem
        if kind == "clean":
            out_name = f"clean_{stem}.step"
        else:
            out_name = src.name if src.suffix.lower() in (".step", ".stp") else f"{stem}.step"
        out = safe_path_under(EXPORT_DIR, out_name, label="导出文件名")
        simulated = src.suffix.lower() not in (".step", ".stp")
        if simulated:
            out.write_text(
                "SIMULATED STEP EXPORT\n"
                f"source={src}\nkind={kind}\n"
                "note=平台后端未提供 IGES/CAD -> STEP 的真实转换内核；此文件为模拟口径，不是真实 STEP 转换结果。\n",
                encoding="utf-8")
        else:
            shutil.copy2(src, out)
        eid = uid("gx-")
        record = {"export_id": eid, "kind": kind, "source_name": src.name, "source_path": str(src),
                  "out_name": out_name, "path": str(out), "size": out.stat().st_size,
                  "simulated": simulated, "created_at": now()}
        execute("""INSERT INTO geometry_export(export_id,kind,source_name,source_path,out_name,out_path,size,simulated,created_at,note)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (eid, kind, src.name, str(src), out_name, str(out), record["size"], 1 if simulated else 0,
                 record["created_at"], "模拟 STEP 导出" if simulated else "复制真实 STEP 原件"))
        rows.append({**record, "ok": True})
    return {"ok": True, "export_dir": str(EXPORT_DIR), "items": rows,
            "simulated": any(x.get("simulated") for x in rows),
            "note": "STEP 原件复制为真实文件；IGES/STP 无转换内核时写模拟 STEP 文本并明确标注。"}


@router.get("/geometry/exports")
def exports(request: Request):
    current_user(request)
    rows = query("SELECT * FROM geometry_export ORDER BY created_at DESC LIMIT 100")
    return {"items": rows, "export_dir": str(EXPORT_DIR)}
