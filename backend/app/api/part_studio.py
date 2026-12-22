"""部件识别 3D 点云数据集与 Pointcept 训练工作台 API（自 GridStarAgent 合并）。

分层原则：
- 零直写 SQL，全部业务逻辑收口于 `services/part_datasets.py`、`services/part_training.py` 与 `services/gridstar_process.py`；
- 与缺陷识别（DF-*）严格隔离：本模块仅服务「部件自动识别（part-recognition）」点云分割链路；
- 写操作统一校验平台 `train` 或 `config` 权限，并写入平台事件总线。
"""
from __future__ import annotations

import asyncio
from fastapi import APIRouter, File, Form, Request, UploadFile

from ..core import events
from ..core.errors import err
from ..core.security import current_user, require
from ..services import gridstar_process, part_datasets, part_training

router = APIRouter(prefix="/api/v1/parts-studio", tags=["parts-studio"])


# ------------------------------------------------------------------ GridStar 唤起/前置
@router.post("/gridstar/open")
async def open_gridstar(request: Request):
    """一键确保本机 GridStar.exe 运行并将其主窗口提到前台（标注或查看模型）。"""
    cu = current_user(request)
    res = await asyncio.to_thread(gridstar_process.open_main_window)
    events.publish(
        "mesh.parts.gridstar.opened",
        {"running": bool(res.get("running")), "launched": bool(res.get("launched")),
         "focused": bool(res.get("focused")), "by": cu["name"]},
        producer="PartStudio",
    )
    return res


@router.get("/gridstar/status")
async def gridstar_status():
    pids = await asyncio.to_thread(gridstar_process.running_pids)
    exe, source, _ = await asyncio.to_thread(gridstar_process.resolve_executable)
    return {
        "running": bool(pids),
        "pids": pids,
        "executable": str(exe) if exe else "",
        "source": source,
    }


# ------------------------------------------------------------------ 服务连接配置
@router.get("/config")
def get_studio_config():
    return part_training.connection_info()


@router.patch("/config")
def patch_studio_config(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    info = part_training.update_endpoints(body or {})
    events.publish("mesh.parts.studio.configured", {"mode": info["mode"], "by": cu["name"]}, producer="PartStudio")
    return info


# ------------------------------------------------------------------ 领域注册表
@router.get("/domains")
def list_domains():
    return part_datasets.list_domains()


@router.post("/domains")
def create_domain(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_datasets.create_domain(body or {})


@router.patch("/domains/{domain_id}")
def update_domain(domain_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_datasets.update_domain(domain_id, body or {})


@router.delete("/domains/{domain_id}")
def delete_domain(domain_id: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_datasets.delete_domain(domain_id)


# ------------------------------------------------------------------ 四层数据集与 .pgd 转换
@router.get("/datasets/tree")
def dataset_tree():
    return part_datasets.dataset_tree()


@router.get("/classifications")
def list_classifications(business: str = "part-recognition", domain: str = ""):
    return part_datasets.list_classifications(business, domain)


@router.post("/classifications")
def create_classification(body: dict, request: Request, business: str = "part-recognition", domain: str = ""):
    cu = current_user(request)
    require(cu, "train")
    b = business or (body or {}).get("business") or "part-recognition"
    d = domain or (body or {}).get("domain") or ""
    return part_datasets.create_classification(b, d, body or {})


@router.delete("/classifications/{business}/{domain}/{name}")
def delete_classification(business: str, domain: str, name: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_datasets.delete_classification(business, domain, name)


@router.get("/datasets")
def list_datasets(business: str = "part-recognition", domain: str = "", classification: str = ""):
    return part_datasets.list_datasets(business, domain, classification)


@router.post("/datasets")
def create_dataset(body: dict, request: Request,
                   business: str = "part-recognition", domain: str = "", classification: str = ""):
    cu = current_user(request)
    require(cu, "train")
    b = business or (body or {}).get("business") or "part-recognition"
    d = domain or (body or {}).get("domain") or ""
    c = classification or (body or {}).get("classification") or ""
    return part_datasets.create_dataset(b, d, c, body or {})


@router.get("/datasets/{business}/{domain}/{classification}/{name}")
def dataset_detail(business: str, domain: str, classification: str, name: str):
    return part_datasets.dataset_detail(business, domain, classification, name)


@router.delete("/datasets/{business}/{domain}/{classification}/{name}")
def delete_dataset(business: str, domain: str, classification: str, name: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_datasets.delete_dataset(business, domain, classification, name)


@router.post("/pgd/upload")
async def upload_pgd(
    request: Request,
    file: UploadFile = File(...),
    business: str = Form("part-recognition"),
    domain: str = Form(""),
    classification: str = Form(""),
):
    cu = current_user(request)
    require(cu, "train")
    raw = await file.read()
    if not raw:
        raise err("VALIDATION_ERROR", "上传的 .pgd 文件为空")
    if len(raw) > 200 * 1024 * 1024:
        raise err("VALIDATION_ERROR", "单个 .pgd 文件上限为 200MB")
    return await asyncio.to_thread(
        part_datasets.save_pgd_file, business, domain, classification, file.filename or "sample.pgd", raw
    )


@router.post("/pgd/convert")
async def convert_pgd(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    business = str((body or {}).get("business") or "part-recognition")
    domain = str((body or {}).get("domain") or "")
    classification = str((body or {}).get("classification") or "")
    dataset_name = str((body or {}).get("dataset") or f"{classification}-samples")
    unmatched = str((body or {}).get("unmatched") or "ignore")
    res = await asyncio.to_thread(
        part_datasets.convert_pgd_to_dataset, business, domain, classification, dataset_name, unmatched
    )
    events.publish(
        "mesh.parts.pgd.converted",
        {"domain": domain, "classification": classification, "dataset": dataset_name,
         "converted": res["converted_count"], "samples": res["sample_count"], "by": cu["name"]},
        producer="PartStudio",
    )
    return res


# ------------------------------------------------------------------ Pointcept 训练与模型启停
@router.get("/training/models")
def training_models():
    return part_training.list_models()


@router.post("/training/resolve_dataset")
def resolve_dataset(body: dict):
    return part_training.resolve_dataset_preview(body or {})


@router.post("/training/submit")
def training_submit(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    res = part_training.submit_job(body or {})
    events.publish("mesh.parts.training.submitted", {"job_id": res.get("job_id"), "by": cu["name"]}, producer="PartStudio")
    return res


@router.get("/training/jobs")
def training_jobs():
    return part_training.list_jobs()


@router.get("/training/status")
def training_status(job_id: str = ""):
    return part_training.job_status(job_id)


@router.get("/training/log")
def training_log(job_id: str = "", tail: int = 80):
    return part_training.job_log(job_id, tail=tail)


@router.post("/training/cancel")
def training_cancel(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return part_training.cancel_job(str((body or {}).get("job_id") or ""))


@router.post("/training/model/activate")
def activate_model(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    res = part_training.activate_model(body or {})
    events.publish("mesh.parts.model.activated", {"model": (body or {}).get("name"), "by": cu["name"]}, producer="PartStudio")
    return res


@router.post("/training/model/deactivate")
def deactivate_model(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    res = part_training.deactivate_model(body or {})
    events.publish("mesh.parts.model.deactivated", {"domain": (body or {}).get("dataset_type"), "by": cu["name"]}, producer="PartStudio")
    return res
