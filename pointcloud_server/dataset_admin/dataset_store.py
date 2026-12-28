"""数据集目录扫描：文件系统是唯一事实来源，不建索引库。

目录约定：<root>/<业务>/<领域>/<分类>/<数据集>/<版本>/{manifest.json,samples/*.npz,raw/*}

其中「分类」是领域下的一格文件夹（名字即磁盘上的目录名），GridStar 上传标注产物时
按分类落盘；「数据集」是分类下的一组训练样本，带版本与 manifest。

WebUI 只做目录浏览与轻量统计，绝不把样本文件读进内存。
"""
import json
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import domain_store
from paths import DATASETS_DIR

logger = logging.getLogger(__name__)

BUSINESSES = [
    {"id": "part-recognition", "name": "部件自动识别", "status": "active"},
    {"id": "mesh-optimization", "name": "网格自动优化", "status": "planned"},
    {"id": "topology-partition", "name": "网格拓扑自动划分", "status": "planned"},
]

_NAME_RE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]{1,80}$")
_VERSION_RE = re.compile(r"^v?(\d+)$", re.IGNORECASE)
_MAX_FILES = 100


class DatasetError(Exception):
    """数据集操作失败；status 直接透传给 HTTP 层。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _root() -> Path:
    return Path(DATASETS_DIR)


def business_by_id(business_id: str) -> Optional[dict]:
    target = str(business_id or "").strip()
    return next((item for item in BUSINESSES if item["id"] == target), None)


def _require_business(business_id: str) -> dict:
    business = business_by_id(business_id)
    if business is None:
        raise DatasetError("业务方向不存在", 404)
    return business


def _require_domain(domain_id: str) -> dict:
    domain = domain_store.get_domain(domain_id)
    if domain is None:
        raise DatasetError("领域不存在", 404)
    return domain


def _subdirs(parent: Path) -> List[Path]:
    """父目录下的一级子目录（跳过隐藏目录），按名称排序。"""
    if not parent.is_dir():
        return []
    return sorted(
        (item for item in parent.iterdir() if item.is_dir() and not item.name.startswith(".")),
        key=lambda item: item.name.lower(),
    )


def _classification_dirs(domain_dir: Path) -> List[Path]:
    """领域下的分类目录。"""
    return _subdirs(domain_dir)


def _dataset_dirs(classification_dir: Path) -> List[Path]:
    """分类下的数据集目录。"""
    return _subdirs(classification_dir)


def _version_dirs(dataset_dir: Path) -> List[Path]:
    if not dataset_dir.is_dir():
        return []
    versions = [item for item in dataset_dir.iterdir() if item.is_dir() and not item.name.startswith(".")]
    return sorted(versions, key=_version_sort_key)


def _version_sort_key(item: Path):
    match = _VERSION_RE.match(item.name)
    return (int(match.group(1)) if match else -1, item.name.lower())


def _read_manifest(version_dir: Path) -> dict:
    path = version_dir / "manifest.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("数据集 manifest 读取失败: %s", path)
        return {}
    return raw if isinstance(raw, dict) else {}


def _count_files(directory: Path, suffixes=None) -> int:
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
        for filename in files:
            try:
                total += (Path(base) / filename).stat().st_size
            except OSError:
                continue
    return total


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def _dataset_summary(dataset_dir: Path) -> dict:
    versions = _version_dirs(dataset_dir)
    latest = versions[-1] if versions else None
    manifest = _read_manifest(latest) if latest else {}
    classes = manifest.get("classes")
    class_count = len(classes) if isinstance(classes, list) else int(manifest.get("class_count") or 0)
    sample_count = int(manifest.get("sample_count") or 0)
    if latest and not sample_count:
        sample_count = _count_files(latest / "samples", {".npz", ".npy"})
    updated_ts = latest.stat().st_mtime if latest else dataset_dir.stat().st_mtime
    return {
        "name": dataset_dir.name,
        "version": latest.name if latest else "",
        "version_count": len(versions),
        "sample_count": sample_count,
        "class_count": class_count,
        "status": str(manifest.get("status") or ("ready" if latest else "empty")),
        "updated_at": str(manifest.get("updated_at") or _iso(updated_ts)),
    }


def _classification_summary(classification_dir: Path) -> dict:
    datasets = _dataset_dirs(classification_dir)
    sample_total = 0
    for dataset_dir in datasets:
        sample_total += _dataset_summary(dataset_dir)["sample_count"]
    updated_ts = classification_dir.stat().st_mtime
    for dataset_dir in datasets:
        try:
            updated_ts = max(updated_ts, dataset_dir.stat().st_mtime)
        except OSError:
            continue
    return {
        "name": classification_dir.name,
        "dataset_count": len(datasets),
        "sample_count": sample_total,
        # 分类目录下的原始几何（待转换的 .pgd）：WebUI 用它显示「传了几个毛坯」
        "geometry_count": _count_files(classification_dir, {".pgd"}),
        "updated_at": _iso(updated_ts),
    }


def tree() -> dict:
    """业务 -> 领域 -> 分类（含数据集数量）。注册表里的领域即使没有数据也展示。"""
    domains = domain_store.list_domains()["domains"]
    root = _root()
    businesses = []
    for business in BUSINESSES:
        domain_items = []
        with_data = 0
        for domain in domains:
            domain_dir = root / business["id"] / domain["id"]
            classifications = []
            dataset_total = 0
            for classification_dir in _classification_dirs(domain_dir):
                datasets = _dataset_dirs(classification_dir)
                dataset_total += len(datasets)
                classifications.append({
                    "name": classification_dir.name,
                    "dataset_count": len(datasets),
                })
            if classifications:
                with_data += 1
            domain_items.append({
                "id": domain["id"],
                "name": domain["name"],
                "desc": domain.get("desc", ""),
                "classification_count": len(classifications),
                "dataset_count": dataset_total,
                "classifications": classifications,
            })
        businesses.append({
            "id": business["id"],
            "name": business["name"],
            "status": business["status"],
            "domain_count": with_data,
            "domains": domain_items,
        })
    return {"root": str(root), "businesses": businesses}


def count_classifications(domain_id: str) -> int:
    """某领域下所有业务方向的分类总数（删除领域前做引用检查）。"""
    root = _root()
    total = 0
    for business in BUSINESSES:
        total += len(_classification_dirs(root / business["id"] / domain_id))
    return total


def count_datasets(domain_id: str) -> int:
    """某领域下所有业务方向的数据集总数（删除领域前做引用检查）。"""
    root = _root()
    total = 0
    for business in BUSINESSES:
        for classification_dir in _classification_dirs(root / business["id"] / domain_id):
            total += len(_dataset_dirs(classification_dir))
    return total


# ---------------------------------------------------------------------------
#  分类：领域下的一格文件夹
# ---------------------------------------------------------------------------
def list_classifications(business_id: str, domain_id: str) -> dict:
    business = _require_business(business_id)
    domain = _require_domain(domain_id)
    directory = _root() / business["id"] / domain["id"]
    items = [_classification_summary(item) for item in _classification_dirs(directory)]
    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return {
        "business": {"id": business["id"], "name": business["name"]},
        "domain": {"id": domain["id"], "name": domain["name"]},
        "path": str(directory),
        "classifications": items,
    }


def create_classification(business_id: str, domain_id: str, payload: dict) -> dict:
    business = _require_business(business_id)
    if business["status"] != "active":
        raise DatasetError("该业务方向尚未开放", 403)
    _require_domain(domain_id)
    payload = payload or {}
    name = _safe_name(payload.get("name"))
    target = _safe_classification_path(business["id"], domain_id, name)
    if target.exists():
        raise DatasetError("同名分类已存在", 409)
    target.mkdir(parents=True)
    logger.info("分类已创建: %s/%s/%s", business["id"], domain_id, name)
    return {
        "name": name,
        "path": str(target),
        "dataset_count": 0,
        "business": {"id": business["id"], "name": business["name"]},
        "domain": {"id": domain_id},
    }


def delete_classification(business_id: str, domain_id: str, name: str) -> dict:
    business = _require_business(business_id)
    _require_domain(domain_id)
    target = _safe_classification_path(business["id"], domain_id, name)
    if not target.is_dir():
        raise DatasetError("分类不存在", 404)
    if _dataset_dirs(target):
        raise DatasetError("该分类下还有数据集，先清空再删除", 409)
    leftovers = [item.name for item in target.iterdir() if not item.name.startswith(".")]
    if leftovers:
        # 分类目录下还躺着原始几何（.pgd）之类的文件：rmdir 会失败，这里给个清楚的错
        raise DatasetError("该分类下还有 %d 个文件（如 %s），先清空再删除"
                           % (len(leftovers), leftovers[0]), 409)
    target.rmdir()
    logger.info("分类已删除: %s/%s/%s", business["id"], domain_id, name)
    return {"name": name, "deleted": True}


# ---------------------------------------------------------------------------
#  数据集：分类下的一组样本
# ---------------------------------------------------------------------------
def list_datasets(business_id: str, domain_id: str, classification: str) -> dict:
    business = _require_business(business_id)
    domain = _require_domain(domain_id)
    directory = _safe_classification_path(business["id"], domain["id"], classification)
    if not directory.is_dir():
        raise DatasetError("分类不存在", 404)
    datasets = [_dataset_summary(item) for item in _dataset_dirs(directory)]
    datasets.sort(key=lambda item: item["updated_at"], reverse=True)
    return {
        "business": {"id": business["id"], "name": business["name"]},
        "domain": {"id": domain["id"], "name": domain["name"]},
        "classification": classification,
        "path": str(directory),
        "datasets": datasets,
    }


def dataset_detail(business_id: str, domain_id: str, classification: str, name: str) -> dict:
    business = _require_business(business_id)
    domain = _require_domain(domain_id)
    dataset_dir = _safe_dataset_path(business["id"], domain["id"], classification, name)
    if not dataset_dir.is_dir():
        raise DatasetError("数据集不存在", 404)
    versions = []
    for version_dir in _version_dirs(dataset_dir):
        manifest = _read_manifest(version_dir)
        classes = manifest.get("classes")
        versions.append({
            "version": version_dir.name,
            "sample_count": int(manifest.get("sample_count") or _count_files(version_dir / "samples", {".npz", ".npy"})),
            "class_count": len(classes) if isinstance(classes, list) else int(manifest.get("class_count") or 0),
            "status": str(manifest.get("status") or "ready"),
            "updated_at": str(manifest.get("updated_at") or _iso(version_dir.stat().st_mtime)),
            "size_bytes": _dir_size(version_dir),
        })
    latest = versions[-1] if versions else None
    files = []
    if latest:
        latest_dir = dataset_dir / latest["version"]
        for target in (latest_dir / "samples", latest_dir / "raw"):
            if not target.is_dir():
                continue
            kind = target.name
            for item in list(target.iterdir())[:_MAX_FILES]:
                if item.is_file():
                    files.append({"name": "%s/%s" % (kind, item.name), "kind": kind, "size": item.stat().st_size})
    return {
        "business": {"id": business["id"], "name": business["name"]},
        "domain": {"id": domain["id"], "name": domain["name"]},
        "classification": classification,
        "name": dataset_dir.name,
        "path": str(dataset_dir),
        "versions": versions,
        "files": files,
    }


def _safe_name(name: str) -> str:
    value = str(name or "").strip()
    if not value or value in (".", "..") or not _NAME_RE.match(value):
        raise DatasetError("名称不合法")
    return value


def _safe_classification_path(business_id: str, domain_id: str, name: str) -> Path:
    business = _require_business(business_id)
    domain = _require_domain(domain_id)
    value = _safe_name(name)
    root = _root().resolve()
    target = (root / business["id"] / domain["id"] / value).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise DatasetError("分类路径越界") from None
    return target


def _safe_dataset_path(business_id: str, domain_id: str, classification: str, name: str) -> Path:
    classification_dir = _safe_classification_path(business_id, domain_id, classification)
    value = _safe_name(name)
    root = _root().resolve()
    target = (classification_dir / value).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise DatasetError("数据集路径越界") from None
    return target


def create_dataset(business_id: str, domain_id: str, classification: str, payload: dict) -> dict:
    business = _require_business(business_id)
    if business["status"] != "active":
        raise DatasetError("该业务方向尚未开放", 403)
    _require_domain(domain_id)
    classification_dir = _safe_classification_path(business["id"], domain_id, classification)
    if not classification_dir.is_dir():
        raise DatasetError("分类不存在，请先新建分类", 404)
    payload = payload or {}
    name = _safe_name(payload.get("name"))
    dataset_dir = _safe_dataset_path(business["id"], domain_id, classification, name)
    if dataset_dir.exists():
        raise DatasetError("同名数据集已存在", 409)
    now = datetime.now().isoformat(timespec="seconds")
    version_dir = dataset_dir / "v1"
    (version_dir / "samples").mkdir(parents=True)
    (version_dir / "raw").mkdir(parents=True)
    manifest = {
        "name": name,
        "desc": str(payload.get("desc") or "").strip()[:200],
        "status": "draft",
        "sample_count": 0,
        "classes": [],
        "created_at": now,
        "updated_at": now,
    }
    (version_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("数据集已创建: %s/%s/%s/%s", business["id"], domain_id, classification, name)
    summary = _dataset_summary(dataset_dir)
    summary["path"] = str(dataset_dir)
    return summary


def delete_dataset(business_id: str, domain_id: str, classification: str, name: str) -> dict:
    """删除整个数据集目录（含所有版本）。

    不校验业务方向是否 active——业务下线后，旧数据仍要能清理。
    """
    dataset_dir = _safe_dataset_path(business_id, domain_id, classification, name)
    if not dataset_dir.is_dir():
        raise DatasetError("数据集不存在", 404)
    try:
        shutil.rmtree(str(dataset_dir))
    except OSError as exc:
        raise DatasetError("数据集删除失败：%s" % exc, 500) from exc
    logger.info("数据集已删除: %s/%s/%s/%s", business_id, domain_id, classification, name)
    return {"name": name, "classification": classification, "deleted": True}
