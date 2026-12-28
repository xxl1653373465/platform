"""3D 点云部件识别数据集与领域管理服务（自 GridStarAgent 合并重构为单源服务）。

特性：
1. **单源无重复**：统一合并了原 GridStarAgent 中重复的两份 `domain_store` 与 `dataset_store`。
2. **远端/本机双模无缝切换**：
   - 若在「运行设置」配置了 `part_dataset_admin_url`（指向远端 Linux 训练服务器的 `dataset_admin` 9012 端口），
     自动以 HTTP 透明转发，保证 Web 平台与远端 GPU 训练机同源读写；
   - 未配置远端地址时，直接读写本机 `DATA_DIR / "part_datasets"` 文件系统（四层目录：
     `<root>/<业务>/<领域>/<分类>/<数据集>/<版本>/{manifest.json, samples/*.npz, raw/*}`）。
3. **内置 `.pgd -> .npz` 真实样本转换**：直接复用 `pointcloud_server/dataset/pgd_to_training_sample.py`，
   可在平台界面把某分类下的 `.pgd`（支持 v3 自带逐面标签或 v2 `label_map.json` 回退）一键转成训练数据集。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from ..core.config import BASE_DIR, DATA_DIR
from ..core.errors import err
from . import runtime_cfg

logger = logging.getLogger(__name__)

PART_DATASETS_DIR = DATA_DIR / "part_datasets"
PART_DATASETS_DIR.mkdir(parents=True, exist_ok=True)
DOMAINS_PATH = PART_DATASETS_DIR / "domains.json"
POINTCLOUD_SERVER_DIR = BASE_DIR / "pointcloud_server"

DEFAULT_DOMAINS = [
    {"id": "aircraft", "name": "飞机", "desc": "固定翼/民机/战机气动部件", "order": 10},
    {"id": "aerospace", "name": "空天飞机", "desc": "升力体与高超声速飞行器部件", "order": 20},
    {"id": "missile", "name": "导弹", "desc": "弹头/弹身/弹翼/尾段部件", "order": 30},
    {"id": "common", "name": "通用", "desc": "跨构型通用部件样本", "order": 40},
]

BUSINESSES = [
    {"id": "part-recognition", "name": "部件自动识别", "status": "active"},
    {"id": "mesh-optimization", "name": "网格自动优化", "status": "planned"},
    {"id": "topology-partition", "name": "网格拓扑自动划分", "status": "planned"},
]

DOMAIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_NAME_RE = re.compile(r'^[^\\/:*?"<>|\x00-\x1f]{1,80}$')
_VERSION_RE = re.compile(r"^v?(\d+)$", re.IGNORECASE)
_MAX_FILES = 100
_LOCK = threading.RLock()
_PGD_MOD = None


def _remote_base() -> str:
    return (runtime_cfg.get("part_dataset_admin_url") or "").strip().rstrip("/")


def _remote_call(method: str, path: str, *, params: dict | None = None, json_body: dict | None = None) -> dict:
    base = _remote_base()
    url = base + path
    if params:
        qs = urlencode({k: v for k, v in params.items() if v is not None and v != ""})
        if qs:
            url = f"{url}?{qs}"
    try:
        with httpx.Client(timeout=12.0, trust_env=False) as cli:
            resp = cli.request(method, url, json=json_body)
    except Exception as exc:
        raise err("SERVICE_UNAVAILABLE", f"远端数据集服务不可达（{url}）：{exc}") from exc
    try:
        data = resp.json()
    except Exception:
        data = {}
    if resp.status_code >= 400:
        msg = (data.get("error") or data.get("detail") or f"HTTP {resp.status_code}") if isinstance(data, dict) else f"HTTP {resp.status_code}"
        code = "DUPLICATE_FOUND" if resp.status_code == 409 else ("NOT_FOUND" if resp.status_code == 404 else "VALIDATION_ERROR")
        raise err(code, str(msg))
    return data if isinstance(data, dict) else {"items": data}


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


# ------------------------------------------------------------------ 领域注册表
def _ensure_domains_seeded() -> dict:
    if not DOMAINS_PATH.is_file():
        domains = [dict(x) for x in DEFAULT_DOMAINS]
        _atomic_write_json(DOMAINS_PATH, {"revision": 1, "domains": domains})
        return {"revision": 1, "domains": domains}
    try:
        raw = json.loads(DOMAINS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise err("INTERNAL_ERROR", f"领域注册表读取失败：{exc}") from exc
    domains = []
    for item in (raw.get("domains") or []) if isinstance(raw, dict) else []:
        if not isinstance(item, dict):
            continue
        did = str(item.get("id") or "").strip().lower()
        if not DOMAIN_ID_RE.match(did):
            continue
        domains.append({
            "id": did,
            "name": (str(item.get("name") or "").strip() or did)[:32],
            "desc": str(item.get("desc") or "").strip()[:200],
            "order": int(item.get("order") or 0),
        })
    domains.sort(key=lambda x: (x["order"], x["id"]))
    return {"revision": int((raw or {}).get("revision") or 1), "domains": domains}


def list_domains() -> dict:
    if _remote_base():
        data = _remote_call("GET", "/domains")
        data["mode"] = "remote"
        data["endpoint"] = _remote_base()
        return data
    with _LOCK:
        state = _ensure_domains_seeded()
        enriched = []
        for d in state["domains"]:
            enriched.append({
                **d,
                "classification_count": _count_classifications_local(d["id"]),
                "dataset_count": _count_datasets_local(d["id"]),
            })
        return {"revision": state["revision"], "domains": enriched, "mode": "local", "root": str(PART_DATASETS_DIR)}


def get_domain_local(domain_id: str) -> dict | None:
    target = str(domain_id or "").strip().lower()
    with _LOCK:
        for item in _ensure_domains_seeded()["domains"]:
            if item["id"] == target:
                return item
    return None


def create_domain(payload: dict) -> dict:
    if _remote_base():
        return _remote_call("POST", "/domains", json_body=payload or {})
    payload = payload or {}
    did = str(payload.get("id") or "").strip().lower()
    name = str(payload.get("name") or "").strip()
    desc = str(payload.get("desc") or "").strip()[:200]
    if not DOMAIN_ID_RE.match(did):
        raise err("VALIDATION_ERROR", "领域标识只能使用 1-32 位小写字母、数字、下划线或连字符")
    if not name:
        raise err("VALIDATION_ERROR", "领域名称不能为空")
    with _LOCK:
        state = _ensure_domains_seeded()
        if any(x["id"] == did for x in state["domains"]):
            raise err("DUPLICATE_FOUND", f"领域标识 {did} 已存在")
        max_order = max((x["order"] for x in state["domains"]), default=0)
        state["domains"].append({"id": did, "name": name[:32], "desc": desc, "order": max_order + 10})
        rev = state["revision"] + 1
        _atomic_write_json(DOMAINS_PATH, {"revision": rev, "domains": state["domains"]})
    return list_domains()


def update_domain(domain_id: str, payload: dict) -> dict:
    if _remote_base():
        return _remote_call("PATCH", f"/domains/{domain_id}", json_body=payload or {})
    target = str(domain_id or "").strip().lower()
    payload = payload or {}
    with _LOCK:
        state = _ensure_domains_seeded()
        hit = next((x for x in state["domains"] if x["id"] == target), None)
        if not hit:
            raise err("NOT_FOUND", "领域不存在")
        if "name" in payload:
            nm = str(payload.get("name") or "").strip()
            if not nm:
                raise err("VALIDATION_ERROR", "领域名称不能为空")
            hit["name"] = nm[:32]
        if "desc" in payload:
            hit["desc"] = str(payload.get("desc") or "").strip()[:200]
        rev = state["revision"] + 1
        _atomic_write_json(DOMAINS_PATH, {"revision": rev, "domains": state["domains"]})
    return list_domains()


def delete_domain(domain_id: str) -> dict:
    if _remote_base():
        return _remote_call("DELETE", f"/domains/{domain_id}")
    target = str(domain_id or "").strip().lower()
    with _LOCK:
        state = _ensure_domains_seeded()
        if not any(x["id"] == target for x in state["domains"]):
            raise err("NOT_FOUND", "领域不存在")
        if _count_classifications_local(target) > 0 or _count_datasets_local(target) > 0:
            raise err("DUPLICATE_FOUND", "该领域下仍有分类或数据集，请先清空后再删除")
        kept = [x for x in state["domains"] if x["id"] != target]
        rev = state["revision"] + 1
        _atomic_write_json(DOMAINS_PATH, {"revision": rev, "domains": kept})
    return list_domains()


# ------------------------------------------------------------------ 四层数据集目录
def _subdirs(parent: Path) -> list[Path]:
    if not parent.is_dir():
        return []
    return sorted(
        (p for p in parent.iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda p: p.name.lower(),
    )


def _version_dirs(dataset_dir: Path) -> list[Path]:
    if not dataset_dir.is_dir():
        return []
    vs = [p for p in dataset_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]
    return sorted(
        vs,
        key=lambda p: (int(m.group(1)) if (m := _VERSION_RE.match(p.name)) else -1, p.name.lower()),
    )


def _count_files(directory: Path, suffixes: set[str] | None = None) -> int:
    if not directory.is_dir():
        return 0
    total = 0
    for item in directory.iterdir():
        if item.is_file() and not item.name.startswith("."):
            if suffixes and item.suffix.lower() not in suffixes:
                continue
            total += 1
    return total


def _dir_size(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    total = 0
    for base, _dirs, files in os.walk(directory):
        for fn in files:
            try:
                total += (Path(base) / fn).stat().st_size
            except OSError:
                continue
    return total


def _read_manifest(version_dir: Path | None) -> dict:
    if not version_dir:
        return {}
    mf = version_dir / "manifest.json"
    if not mf.is_file():
        return {}
    try:
        raw = json.loads(mf.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _require_business(business_id: str) -> dict:
    target = str(business_id or "part-recognition").strip()
    hit = next((b for b in BUSINESSES if b["id"] == target), None)
    if not hit:
        raise err("NOT_FOUND", "业务方向不存在")
    return hit


def _require_domain_local(domain_id: str) -> dict:
    hit = get_domain_local(domain_id)
    if not hit:
        raise err("NOT_FOUND", "领域不存在")
    return hit


def _safe_name(name: str) -> str:
    val = str(name or "").strip()
    if not val or val in (".", "..") or not _NAME_RE.match(val):
        raise err("VALIDATION_ERROR", "名称不合法（仅允许 1-80 位常规目录字符）")
    return val


def _safe_cls_dir(business_id: str, domain_id: str, name: str) -> Path:
    b = _require_business(business_id)
    d = _require_domain_local(domain_id)
    nm = _safe_name(name)
    root = PART_DATASETS_DIR.resolve()
    target = (root / b["id"] / d["id"] / nm).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise err("VALIDATION_ERROR", "分类路径越界") from None
    return target


def _safe_ds_dir(business_id: str, domain_id: str, classification: str, name: str) -> Path:
    cls_dir = _safe_cls_dir(business_id, domain_id, classification)
    nm = _safe_name(name)
    root = PART_DATASETS_DIR.resolve()
    target = (cls_dir / nm).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise err("VALIDATION_ERROR", "数据集路径越界") from None
    return target


def _dataset_summary(ds_dir: Path) -> dict:
    versions = _version_dirs(ds_dir)
    latest = versions[-1] if versions else None
    mf = _read_manifest(latest)
    classes = mf.get("classes")
    class_count = len(classes) if isinstance(classes, list) else int(mf.get("class_count") or 0)
    sample_count = int(mf.get("sample_count") or 0)
    if latest and not sample_count:
        sample_count = _count_files(latest / "samples", {".npz", ".npy"})
    ts = latest.stat().st_mtime if latest else ds_dir.stat().st_mtime
    return {
        "name": ds_dir.name,
        "version": latest.name if latest else "",
        "version_count": len(versions),
        "sample_count": sample_count,
        "class_count": class_count,
        "status": str(mf.get("status") or ("ready" if sample_count else ("draft" if latest else "empty"))),
        "updated_at": str(mf.get("updated_at") or _iso(ts)),
    }


def _classification_summary(cls_dir: Path) -> dict:
    ds_dirs = _subdirs(cls_dir)
    sample_total = sum(_dataset_summary(d)["sample_count"] for d in ds_dirs)
    ts = cls_dir.stat().st_mtime
    for d in ds_dirs:
        try:
            ts = max(ts, d.stat().st_mtime)
        except OSError:
            pass
    pgd_files = [
        {"name": p.name, "size": p.stat().st_size}
        for p in sorted(cls_dir.iterdir(), key=lambda x: x.name.lower())
        if p.is_file() and p.suffix.lower() == ".pgd"
    ]
    return {
        "name": cls_dir.name,
        "dataset_count": len(ds_dirs),
        "sample_count": sample_total,
        "geometry_count": len(pgd_files),
        "pgd_files": pgd_files[:50],
        "updated_at": _iso(ts),
    }


def _count_classifications_local(domain_id: str) -> int:
    return sum(len(_subdirs(PART_DATASETS_DIR / b["id"] / domain_id)) for b in BUSINESSES)


def _count_datasets_local(domain_id: str) -> int:
    total = 0
    for b in BUSINESSES:
        for cls_dir in _subdirs(PART_DATASETS_DIR / b["id"] / domain_id):
            total += len(_subdirs(cls_dir))
    return total


def dataset_tree() -> dict:
    if _remote_base():
        data = _remote_call("GET", "/datasets/tree")
        data["mode"] = "remote"
        data["endpoint"] = _remote_base()
        return data
    domains = _ensure_domains_seeded()["domains"]
    businesses = []
    for b in BUSINESSES:
        domain_items = []
        with_data = 0
        for d in domains:
            ddir = PART_DATASETS_DIR / b["id"] / d["id"]
            classifications = []
            ds_total = 0
            geo_total = 0
            for cdir in _subdirs(ddir):
                ds_list = _subdirs(cdir)
                geo_cnt = _count_files(cdir, {".pgd"})
                ds_total += len(ds_list)
                geo_total += geo_cnt
                classifications.append({
                    "name": cdir.name,
                    "dataset_count": len(ds_list),
                    "geometry_count": geo_cnt,
                })
            if classifications:
                with_data += 1
            domain_items.append({
                "id": d["id"],
                "name": d["name"],
                "desc": d.get("desc", ""),
                "classification_count": len(classifications),
                "dataset_count": ds_total,
                "geometry_count": geo_total,
                "classifications": classifications,
            })
        businesses.append({
            "id": b["id"],
            "name": b["name"],
            "status": b["status"],
            "domain_count": with_data,
            "domains": domain_items,
        })
    return {"root": str(PART_DATASETS_DIR), "mode": "local", "businesses": businesses}


def list_classifications(business_id: str, domain_id: str) -> dict:
    if _remote_base():
        return _remote_call("GET", "/classifications", params={"business": business_id, "domain": domain_id})
    b = _require_business(business_id)
    d = _require_domain_local(domain_id)
    ddir = PART_DATASETS_DIR / b["id"] / d["id"]
    items = [_classification_summary(c) for c in _subdirs(ddir)]
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return {"business": b, "domain": d, "path": str(ddir), "classifications": items}


def create_classification(business_id: str, domain_id: str, payload: dict) -> dict:
    if _remote_base():
        return _remote_call("POST", "/classifications", params={"business": business_id, "domain": domain_id}, json_body=payload or {})
    b = _require_business(business_id)
    if b["status"] != "active":
        raise err("PERMISSION_DENIED", "该业务方向尚未开放")
    target = _safe_cls_dir(b["id"], domain_id, (payload or {}).get("name", ""))
    if target.exists():
        raise err("DUPLICATE_FOUND", "同名分类已存在")
    target.mkdir(parents=True)
    return {"name": target.name, "path": str(target), "dataset_count": 0, "business": b, "domain": {"id": domain_id}}


def delete_classification(business_id: str, domain_id: str, name: str) -> dict:
    if _remote_base():
        return _remote_call("DELETE", f"/classifications/{business_id}/{domain_id}/{name}")
    target = _safe_cls_dir(business_id, domain_id, name)
    if not target.is_dir():
        raise err("NOT_FOUND", "分类不存在")
    if _subdirs(target):
        raise err("DUPLICATE_FOUND", "该分类下还有数据集，请先清空后再删除")
    leftovers = [p.name for p in target.iterdir() if not p.name.startswith(".")]
    if leftovers:
        raise err("DUPLICATE_FOUND", f"该分类下还有 {len(leftovers)} 个文件（如 {leftovers[0]}），请先清空再删除")
    target.rmdir()
    return {"name": name, "deleted": True}


def list_datasets(business_id: str, domain_id: str, classification: str) -> dict:
    if _remote_base():
        return _remote_call("GET", "/datasets", params={"business": business_id, "domain": domain_id, "classification": classification})
    b = _require_business(business_id)
    d = _require_domain_local(domain_id)
    cdir = _safe_cls_dir(b["id"], d["id"], classification)
    if not cdir.is_dir():
        raise err("NOT_FOUND", "分类不存在")
    items = [_dataset_summary(p) for p in _subdirs(cdir)]
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return {"business": b, "domain": d, "classification": classification, "path": str(cdir), "datasets": items}


def create_dataset(business_id: str, domain_id: str, classification: str, payload: dict) -> dict:
    if _remote_base():
        return _remote_call("POST", "/datasets", params={"business": business_id, "domain": domain_id, "classification": classification}, json_body=payload or {})
    b = _require_business(business_id)
    if b["status"] != "active":
        raise err("PERMISSION_DENIED", "该业务方向尚未开放")
    cdir = _safe_cls_dir(b["id"], domain_id, classification)
    if not cdir.is_dir():
        raise err("NOT_FOUND", "分类不存在，请先新建分类")
    ds_dir = _safe_ds_dir(b["id"], domain_id, classification, (payload or {}).get("name", ""))
    if ds_dir.exists():
        raise err("DUPLICATE_FOUND", "同名数据集已存在")
    ts = datetime.now().isoformat(timespec="seconds")
    v1 = ds_dir / "v1"
    (v1 / "samples").mkdir(parents=True)
    (v1 / "raw").mkdir(parents=True)
    _atomic_write_json(v1 / "manifest.json", {
        "name": ds_dir.name,
        "desc": str((payload or {}).get("desc") or "").strip()[:200],
        "status": "draft",
        "sample_count": 0,
        "classes": [],
        "created_at": ts,
        "updated_at": ts,
    })
    out = _dataset_summary(ds_dir)
    out["path"] = str(ds_dir)
    return out


def dataset_detail(business_id: str, domain_id: str, classification: str, name: str) -> dict:
    if _remote_base():
        return _remote_call("GET", f"/datasets/{business_id}/{domain_id}/{classification}/{name}")
    b = _require_business(business_id)
    d = _require_domain_local(domain_id)
    ds_dir = _safe_ds_dir(b["id"], d["id"], classification, name)
    if not ds_dir.is_dir():
        raise err("NOT_FOUND", "数据集不存在")
    versions = []
    for vdir in _version_dirs(ds_dir):
        mf = _read_manifest(vdir)
        classes = mf.get("classes")
        versions.append({
            "version": vdir.name,
            "sample_count": int(mf.get("sample_count") or _count_files(vdir / "samples", {".npz", ".npy"})),
            "class_count": len(classes) if isinstance(classes, list) else int(mf.get("class_count") or 0),
            "status": str(mf.get("status") or "ready"),
            "updated_at": str(mf.get("updated_at") or _iso(vdir.stat().st_mtime)),
            "size_bytes": _dir_size(vdir),
        })
    latest = versions[-1] if versions else None
    files = []
    if latest:
        ldir = ds_dir / latest["version"]
        for sub in (ldir / "samples", ldir / "raw"):
            if not sub.is_dir():
                continue
            for item in sorted(sub.iterdir(), key=lambda x: x.name.lower())[:_MAX_FILES]:
                if item.is_file():
                    files.append({"name": f"{sub.name}/{item.name}", "kind": sub.name, "size": item.stat().st_size})
    return {
        "business": b,
        "domain": d,
        "classification": classification,
        "name": ds_dir.name,
        "path": str(ds_dir),
        "versions": versions,
        "files": files,
    }


def delete_dataset(business_id: str, domain_id: str, classification: str, name: str) -> dict:
    if _remote_base():
        return _remote_call("DELETE", f"/datasets/{business_id}/{domain_id}/{classification}/{name}")
    ds_dir = _safe_ds_dir(business_id, domain_id, classification, name)
    if not ds_dir.is_dir():
        raise err("NOT_FOUND", "数据集不存在")
    shutil.rmtree(str(ds_dir))
    return {"name": name, "classification": classification, "deleted": True}


# ------------------------------------------------------------------ .pgd 上传与一键转 .npz 训练样本
def _load_pgd_converter():
    global _PGD_MOD
    if _PGD_MOD is not None:
        return _PGD_MOD
    script = POINTCLOUD_SERVER_DIR / "dataset" / "pgd_to_training_sample.py"
    if not script.is_file():
        raise err("INTERNAL_ERROR", f"未找到 .pgd 转换器：{script}")
    spec = importlib.util.spec_from_file_location("pgd_to_training_sample", str(script))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _PGD_MOD = mod
    return mod


def save_pgd_file(business_id: str, domain_id: str, classification: str, filename: str, raw_bytes: bytes) -> dict:
    """上传 .pgd 几何文件到本机指定分类目录。"""
    if _remote_base():
        raise err("VALIDATION_ERROR", "当前已连接远端数据集服务，请通过 GridStar 客户端直传至远端仓库端口（默认 9010）")
    cdir = _safe_cls_dir(business_id, domain_id, classification)
    cdir.mkdir(parents=True, exist_ok=True)
    clean_fn = Path(filename or "").name.strip()
    if not clean_fn.lower().endswith(".pgd") or not _NAME_RE.match(clean_fn):
        raise err("VALIDATION_ERROR", "仅支持上传合法名称的 .pgd 预处理点云几何文件")
    dst = cdir / clean_fn
    if dst.exists():
        stem = dst.stem
        idx = 2
        while (cdir / f"{stem}_{idx}.pgd").exists():
            idx += 1
        dst = cdir / f"{stem}_{idx}.pgd"
    dst.write_bytes(raw_bytes)
    return {"ok": True, "name": dst.name, "size": len(raw_bytes), "path": str(dst)}


def convert_pgd_to_dataset(business_id: str, domain_id: str, classification: str, dataset_name: str,
                           unmatched: str = "ignore") -> dict:
    """将本机某分类目录下的全部 .pgd 转换为目标数据集 v1/samples/*.npz 样本。"""
    if _remote_base():
        raise err("VALIDATION_ERROR", "当前已连接远端数据集服务，请在远端 dataset_manager_server 执行 convert 命令")
    cdir = _safe_cls_dir(business_id, domain_id, classification)
    if not cdir.is_dir():
        raise err("NOT_FOUND", "分类目录不存在")
    pgds = sorted(p for p in cdir.iterdir() if p.is_file() and p.suffix.lower() == ".pgd")
    if not pgds:
        raise err("VALIDATION_ERROR", f"分类「{classification}」下没有可转换的 .pgd 文件")

    ds_dir = _safe_ds_dir(business_id, domain_id, classification, dataset_name)
    v_dirs = _version_dirs(ds_dir)
    if not v_dirs:
        v_dir = ds_dir / "v1"
        (v_dir / "samples").mkdir(parents=True, exist_ok=True)
        (v_dir / "raw").mkdir(parents=True, exist_ok=True)
    else:
        v_dir = v_dirs[-1]
        (v_dir / "samples").mkdir(parents=True, exist_ok=True)

    mod = _load_pgd_converter()
    map_path = POINTCLOUD_SERVER_DIR / "dataset" / "label_map.json"
    label_map = json.loads(map_path.read_text(encoding="utf-8")) if map_path.is_file() else {"rules": [], "label_names": []}

    converted = []
    failed = []
    seen_labels: set[int] = set()
    for pgd in pgds:
        try:
            res = mod.convert_one(str(pgd), str(v_dir / "samples"), label_map, unmatched)
            for cid in (res.get("label_counts") or {}):
                if int(cid) >= 0:
                    seen_labels.add(int(cid))
            converted.append({
                "pgd": pgd.name,
                "npz": Path(res["out_file"]).name,
                "points": res["points"],
                "faces": res["faces"],
                "label_source": res["label_source"],
                "unmatched_groups": res.get("unmatched_groups") or [],
            })
        except Exception as exc:
            failed.append({"pgd": pgd.name, "error": str(exc)})

    sample_count = _count_files(v_dir / "samples", {".npz", ".npy"})
    ts = datetime.now().isoformat(timespec="seconds")
    label_names = label_map.get("label_names") or []
    classes = [
        label_names[c] if 0 <= c < len(label_names) else f"class_{c}"
        for c in sorted(seen_labels)
    ]
    _atomic_write_json(v_dir / "manifest.json", {
        "name": ds_dir.name,
        "status": "ready" if sample_count > 0 else "draft",
        "sample_count": sample_count,
        "class_count": len(classes),
        "classes": classes,
        "updated_at": ts,
    })
    return {
        "ok": len(converted) > 0,
        "dataset": ds_dir.name,
        "version": v_dir.name,
        "converted_count": len(converted),
        "failed_count": len(failed),
        "sample_count": sample_count,
        "classes": classes,
        "items": converted,
        "failures": failed,
    }
