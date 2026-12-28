"""3D 点云部件分割模型训练与推理编排服务（自 GridStarAgent `server/training` 合并适配）。

设计定位：
1. **远端 GPU 训练机无缝直连**：
   当在运行设置中配置了 `part_training_url`（指向运行 `pointcloud_server/training/training_service.py --http-port 9013`
   的 GPU 服务器）时，全部 `/training/*` 操作透明转发至训练服务器，支持真实 Pointcept 分布式/单卡训练、
   实时日志读取、任务取消、以及推理服务端口自动拉起（`activate` / `deactivate`）。
2. **本机离线优雅降级（绝不 404）**：
   修复了原 GridStarAgent 在未配训练服务器时前端回退同源直接报 HTTP 404 的断层。
   未配远端训练服务时，本模块直接读取本机 `DATA_DIR / "part_models"` 已登记模型与
   `pointcloud_server/training/training_presets.json` 预设，并复用 `materialize_dataset.py`
   提供真实的本地数据集样本数与划分干跑预检；提交 GPU 训练时明确提示配置训练服务器地址。
"""
from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path
from urllib.parse import urlencode

import httpx

from ..core.config import BASE_DIR, DATA_DIR
from ..core.errors import err
from . import part_datasets, runtime_cfg

logger = logging.getLogger(__name__)

PART_MODELS_DIR = DATA_DIR / "part_models"
PART_MODELS_DIR.mkdir(parents=True, exist_ok=True)
POINTCLOUD_SERVER_DIR = BASE_DIR / "pointcloud_server"
PRESETS_PATH = POINTCLOUD_SERVER_DIR / "training" / "training_presets.json"

MODEL_CLASSES_BY_DOMAIN = {
    "aircraft": [
        {"id": 0, "en": "nose", "zh": "机头"},
        {"id": 1, "en": "fuselage", "zh": "机身"},
        {"id": 2, "en": "vertical_tail", "zh": "垂直尾翼"},
        {"id": 3, "en": "horizontal_tail", "zh": "水平尾翼"},
        {"id": 4, "en": "main_wing", "zh": "主机翼"},
        {"id": 5, "en": "engine", "zh": "发动机"},
        {"id": 6, "en": "tail", "zh": "机尾"},
    ],
    "missile": [
        {"id": 0, "en": "nose", "zh": "弹头"},
        {"id": 1, "en": "fuselage", "zh": "弹身"},
        {"id": 2, "en": "fin", "zh": "弹翼"},
        {"id": 3, "en": "rudder", "zh": "尾翼/舵面"},
        {"id": 4, "en": "tail", "zh": "尾段"},
    ],
    "aerospace": [
        {"id": 0, "en": "nose", "zh": "机头"},
        {"id": 1, "en": "fuselage", "zh": "机身/升力体"},
        {"id": 2, "en": "wing", "zh": "机翼"},
        {"id": 3, "en": "vertical_tail", "zh": "垂尾"},
        {"id": 4, "en": "inlet", "zh": "进气道"},
        {"id": 5, "en": "nozzle", "zh": "尾喷管"},
    ],
}

_MAT_MOD = None


def _training_url() -> str:
    return (runtime_cfg.get("part_training_url") or "").strip().rstrip("/")


def _remote_call(method: str, path: str, *, params: dict | None = None,
                 json_body: dict | None = None, timeout: float = 15.0) -> dict:
    base = _training_url()
    url = base + path
    if params:
        qs = urlencode({k: v for k, v in params.items() if v is not None and v != ""})
        if qs:
            url = f"{url}?{qs}"
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as cli:
            resp = cli.request(method, url, json=json_body)
    except Exception as exc:
        raise err("SERVICE_UNAVAILABLE", f"GPU 训练服务不可达（{url}）：{exc}") from exc
    try:
        data = resp.json()
    except Exception:
        data = {"ok": False, "error": f"非 JSON 响应（HTTP {resp.status_code}）"}
    if resp.status_code >= 400 or (isinstance(data, dict) and data.get("ok") is False):
        msg = (data.get("error") or data.get("detail") or f"HTTP {resp.status_code}") if isinstance(data, dict) else f"HTTP {resp.status_code}"
        raise err("VALIDATION_ERROR", str(msg))
    return data if isinstance(data, dict) else {"ok": True, "items": data}


def load_presets() -> dict:
    if PRESETS_PATH.is_file():
        try:
            raw = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
    return {}


def connection_info() -> dict:
    ds_url = (runtime_cfg.get("part_dataset_admin_url") or "").strip().rstrip("/")
    tr_url = _training_url()
    inf_host = (runtime_cfg.get("part_inference_host") or "127.0.0.1").strip()
    tr_online = False
    tr_note = "本机离线模式（数据集与样本预检在本机完成；启动真实 Pointcept GPU 训练需配置训练服务器地址）"
    if tr_url:
        try:
            with httpx.Client(timeout=3.5, trust_env=False) as cli:
                r = cli.get(f"{tr_url}/health")
                tr_online = r.status_code == 200
                tr_note = f"已连接 GPU 训练服务（{tr_url}）" if tr_online else f"训练服务响应异常 HTTP {r.status_code}"
        except Exception as exc:
            tr_note = f"训练服务未连通（{tr_url}）：{exc}"
    return {
        "dataset_admin_url": ds_url,
        "training_url": tr_url,
        "inference_host": inf_host,
        "training_online": tr_online,
        "mode": "remote" if tr_url else "local",
        "note": tr_note,
        "presets": load_presets(),
        "default_classes": MODEL_CLASSES_BY_DOMAIN,
        "local_datasets_root": str(part_datasets.PART_DATASETS_DIR),
        "local_models_root": str(PART_MODELS_DIR),
    }


def update_endpoints(payload: dict) -> dict:
    updates = {}
    for k in ("part_dataset_admin_url", "part_training_url", "part_inference_host"):
        if k in (payload or {}):
            updates[k] = str((payload or {}).get(k) or "").strip().rstrip("/")
    if updates:
        runtime_cfg.set_many(updates)
    return connection_info()


def _scan_local_models() -> dict:
    """本机离线模式下扫描 DATA_DIR/part_models/<domain>/<name>/meta.json。"""
    models = []
    active_by_domain = {}
    if PART_MODELS_DIR.is_dir():
        for dom_dir in sorted(p for p in PART_MODELS_DIR.iterdir() if p.is_dir()):
            active_file = dom_dir / "active.json"
            active_meta = {}
            if active_file.is_file():
                try:
                    active_meta = json.loads(active_file.read_text(encoding="utf-8"))
                    if isinstance(active_meta, dict) and active_meta.get("name"):
                        active_by_domain[dom_dir.name] = active_meta
                except Exception:
                    active_meta = {}
            for m_dir in sorted(p for p in dom_dir.iterdir() if p.is_dir()):
                meta_file = m_dir / "meta.json"
                meta = {}
                if meta_file.is_file():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    except Exception:
                        meta = {}
                is_active = active_meta.get("name") == m_dir.name
                models.append({
                    "name": m_dir.name,
                    "dataset_type": dom_dir.name,
                    "num_classes": meta.get("num_classes"),
                    "label_names": meta.get("label_names") or meta.get("labels") or [],
                    "created_at": meta.get("created_at") or "",
                    "metrics": meta.get("metrics") or {},
                    "active": is_active,
                    "state": "ready" if is_active else "idle",
                    "inference": active_meta if is_active else {},
                })
    return {"ok": True, "mode": "local", "models": models, "active": active_by_domain}


def list_models() -> dict:
    if _training_url():
        data = _remote_call("GET", "/training/models")
        data["mode"] = "remote"
        return data
    return _scan_local_models()


def _load_materialize():
    global _MAT_MOD
    if _MAT_MOD is not None:
        return _MAT_MOD
    script = POINTCLOUD_SERVER_DIR / "training" / "materialize_dataset.py"
    if not script.is_file():
        raise err("INTERNAL_ERROR", f"未找到数据集物化器：{script}")
    spec = importlib.util.spec_from_file_location("materialize_dataset", str(script))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _MAT_MOD = mod
    return mod


def resolve_dataset_preview(payload: dict) -> dict:
    """干跑解析数据集样本数量与 train/val 划分预览。"""
    if _training_url():
        return _remote_call("POST", "/training/resolve_dataset", json_body=payload or {}, timeout=30.0)
    ds_spec = (payload or {}).get("dataset") or payload or {}
    if not isinstance(ds_spec, dict):
        raise err("VALIDATION_ERROR", "dataset 参数必须是对象")
    business = str(ds_spec.get("business") or "part-recognition").strip()
    domain = str(ds_spec.get("domain") or "").strip()
    classification = str(ds_spec.get("classification") or "").strip()
    dataset_name = str(ds_spec.get("dataset") or "").strip()
    if not domain or not classification:
        raise err("VALIDATION_ERROR", "请先选择领域与分类")

    cls_dir = part_datasets.PART_DATASETS_DIR / business / domain / classification
    if not cls_dir.is_dir():
        raise err("NOT_FOUND", f"分类目录不存在：{business}/{domain}/{classification}")

    npz_files: list[Path] = []
    if dataset_name:
        ds_dir = cls_dir / dataset_name
        if not ds_dir.is_dir():
            raise err("NOT_FOUND", f"数据集不存在：{dataset_name}")
        for vdir in sorted(p for p in ds_dir.iterdir() if p.is_dir()):
            sdir = vdir / "samples"
            if sdir.is_dir():
                npz_files = sorted(sdir.glob("*.npz"))
    else:
        for ds_dir in sorted(p for p in cls_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
            for vdir in sorted(p for p in ds_dir.iterdir() if p.is_dir()):
                sdir = vdir / "samples"
                if sdir.is_dir():
                    npz_files.extend(sorted(sdir.glob("*.npz")))

    pgd_files = sorted(cls_dir.glob("*.pgd"))
    total_samples = len(npz_files)
    small = 0 < total_samples < 20
    train_cnt = total_samples if small else int(round(total_samples * 0.8))
    val_cnt = total_samples if small else max(0, total_samples - train_cnt)
    return {
        "ok": True,
        "mode": "local",
        "business": business,
        "domain": domain,
        "classification": classification,
        "dataset": dataset_name,
        "sample_count": total_samples,
        "pgd_count": len(pgd_files),
        "train_count": train_cnt,
        "val_count": val_cnt,
        "small_dataset": small,
        "note": (
            f"已找到 {total_samples} 个 .npz 样本（划分 train={train_cnt} / test={val_cnt}"
            + ("，小样本自动复用验证集" if small else "") + "）"
            if total_samples > 0
            else (
                f"分类下有 {len(pgd_files)} 个 .pgd 待转换，请先点击「一键转换 .pgd 为训练样本」"
                if pgd_files else "当前分类下暂无 .npz 样本与 .pgd 几何文件"
            )
        ),
    }


def submit_job(payload: dict) -> dict:
    if not _training_url():
        raise err(
            "SERVICE_UNAVAILABLE",
            "尚未配置 GPU 训练服务器地址（Pointcept 依赖 Linux CUDA + spconv 环境）。"
            "请在面板右上角「服务连接设置」中填入训练服务 HTTP 地址（如 http://7.31.130.92:9013）。"
        )
    return _remote_call("POST", "/training/submit", json_body=payload or {}, timeout=30.0)


def list_jobs() -> dict:
    if not _training_url():
        return {"ok": True, "mode": "local", "jobs": []}
    return _remote_call("GET", "/training/jobs")


def job_status(job_id: str) -> dict:
    if not _training_url():
        raise err("NOT_FOUND", "当前未连接远端训练服务")
    return _remote_call("GET", "/training/status", params={"job_id": job_id})


def job_log(job_id: str, tail: int = 80) -> dict:
    if not _training_url():
        return {"ok": True, "job_id": job_id, "lines": ["[提示] 当前处于本机离线模式，无远端训练日志"]}
    return _remote_call("GET", "/training/log", params={"job_id": job_id, "tail": max(10, min(int(tail or 80), 500))})


def cancel_job(job_id: str) -> dict:
    if not _training_url():
        raise err("SERVICE_UNAVAILABLE", "当前未连接远端训练服务")
    return _remote_call("POST", "/training/cancel", json_body={"job_id": job_id})


def activate_model(payload: dict) -> dict:
    if not _training_url():
        raise err("SERVICE_UNAVAILABLE", "启用/拉起 PTv3 点云推理实例需连接 GPU 训练/推理服务器")
    return _remote_call("POST", "/training/model/activate", json_body=payload or {}, timeout=20.0)


def deactivate_model(payload: dict) -> dict:
    if not _training_url():
        raise err("SERVICE_UNAVAILABLE", "停用推理实例需连接 GPU 训练/推理服务器")
    return _remote_call("POST", "/training/model/deactivate", json_body=payload or {}, timeout=15.0)
