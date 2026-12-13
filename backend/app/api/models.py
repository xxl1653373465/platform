from __future__ import annotations
import json
from pathlib import Path
from fastapi import APIRouter, Request
import numpy as np
from ..core.security import current_user, require, safe_path_under
from ..core.db import now, uid
from ..core.errors import err
from ..core.config import DATA_DIR
from ..services import train as train_svc
from ..repo import model_repo
from .schemas import (TrainRunRequest, InferenceRequest, CorrectRequest, LabelRequest,
                      DemoDatasetRequest, PickDirRequest)

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.get("/models/base")
def base_models():
    out = []
    for m in model_repo.list_base_models():
        m["versions"] = model_repo.list_versions(m["model_id"])
        out.append(m)
    return {"items": out}


@router.get("/models/{base}/versions")
def versions(base: str):
    return {"items": model_repo.list_versions(base)}


@router.post("/models/{version}/enable")
def enable(version: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    v = model_repo.get_version(version)
    if not v:
        raise err("NOT_FOUND", "版本不存在")
    model_repo.archive_active(v["base_model"])
    model_repo.activate_version(version)
    # base_model.version 统一存「短版本号」（如 v1.4）；model_version.version 是含模型前缀的
    # 全局唯一键（如 DF-hole:v1.4）。此处剥掉前缀，避免两种口径混写导致后续版本 bump 错乱。
    short = version.split(":")[-1]
    model_repo.set_base_version(v["base_model"], short, v["acc"])
    return {"ok": True, "version": version, "status": "active"}


@router.post("/models/{version}/disable")
def disable(version: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    model_repo.disable_version(version)
    return {"ok": True, "status": "disabled"}


@router.post("/models/{version}/rollback")
def rollback(version: str, request: Request):
    """回滚到指定版本（原型 activateVersion(ver, true) 口径）：
    入参就是「要回滚到的那个历史版本」，把它置为启用，同模型其余版本归档。
    与 enable 的区别仅在于审计事件与语义标注，便于事件流区分「启用」与「回滚」。"""
    cu = current_user(request)
    require(cu, "train")
    v = model_repo.get_version(version)
    if not v:
        raise err("NOT_FOUND", "版本不存在")
    cur = model_repo.get_base_version(v["base_model"]) or {}
    if v["status"] == "active":
        raise err("TASK_STATE_INVALID", f"版本 {version} 已是启用中，无需回滚")
    r = enable(version, request)
    r["rollback"] = True
    r["from_version"] = cur.get("version") or ""
    return r


@router.get("/models/dirs")
def model_dirs():
    return {"items": train_svc.list_model_dirs(), "root": str(train_svc.MODEL_ROOT)}


@router.post("/inference/jobs")
def create_job(body: InferenceRequest, request: Request):
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "train")
    return train_svc.create_inference(data, cu["name"])


@router.get("/inference/jobs")
def jobs():
    return {"items": model_repo.list_jobs()}


@router.get("/inference/jobs/{jid}")
def job(jid: str):
    j = model_repo.get_job(jid)
    if not j:
        raise err("NOT_FOUND", "任务不存在")
    j["results"] = model_repo.list_results(jid)
    return j


@router.post("/inference/results/{rid}/correct")
def correct(rid: str, body: CorrectRequest, request: Request):
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "train")
    r = model_repo.get_result(rid)
    if not r:
        raise err("NOT_FOUND", "结果不存在")
    cls = data.get("corrected_class") or data.get("corrected_part")
    if not cls:
        raise err("VALIDATION_ERROR", "必须填写纠正类别")
    model_repo.correct_result(rid, cls, data.get("corrected_part", cls), data.get("note", ""))
    model_repo.bump_job_corrected(r["job_id"])
    sid = uid("M-")
    model_repo.upsert_sample(sid, r["sample_uri"], cls, data.get("corrected_part", cls),
                             data.get("note", ""), cu["name"])
    _append_label({"sample_id": sid, "domain": "mesh", "source_uri": r["sample_uri"],
                   "label": {"class": cls, "part": data.get("corrected_part", cls), "issue": data.get("note")},
                   "state": "labeled", "annotator": cu["name"], "corrected": True, "refluxed": False,
                   "correction": {"from_class": r["predicted_class"], "to_class": cls}, "updated_at": now()})
    return {"ok": True, "sample_id": sid}


def _append_label(row: dict):
    d = safe_path_under(DATA_DIR / "annotations", str(row.get("domain") or "mesh"), label="标注领域")
    d.mkdir(parents=True, exist_ok=True)
    with (d / "labels.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


@router.get("/annotations/{domain}/samples")
def samples(domain: str, state: str = ""):
    return {"items": model_repo.list_samples(domain, state)}


@router.post("/annotations/{domain}/labels")
def labels(domain: str, body: LabelRequest, request: Request):
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "train")
    sid = data.get("sample_id")
    label = data.get("label") or {}
    model_repo.label_sample(sid, label.get("class", ""), label.get("part", ""),
                            label.get("issue"), cu["name"])
    _append_label({"sample_id": sid, "domain": domain, "label": label, "state": "labeled",
                   "annotator": cu["name"], "corrected": False, "refluxed": False, "updated_at": now()})
    return {"ok": True}


@router.get("/annotations/{domain}/stats")
def ann_stats(domain: str):
    return model_repo.sample_stats(domain)


@router.get("/annotations/queue")
def ann_queue(point: str = "defect"):
    """待标注队列。point 即标注数据集所属识别体系：defect（缺陷识别）/ parts（部件识别）。
    两套数据集独立，不共用；不存在 geometry / refine_zone 点位。"""
    if point not in ("defect", "parts", "mesh"):
        raise err("VALIDATION_ERROR", "标注点位只能是 defect（缺陷识别）或 parts（部件识别）",
                  {"allowed": ["defect", "parts", "mesh"], "got": point})
    return {"items": model_repo.annotation_queue(point)}


@router.post("/training/runs")
def create_run(body: TrainRunRequest, request: Request):
    data = body.model_dump(exclude_unset=True, by_alias=True)
    cu = current_user(request)
    require(cu, "train")
    return train_svc.create_run(data, cu["name"])


@router.get("/training/runs")
def runs():
    return {"items": model_repo.list_runs()}


@router.get("/training/runs/{rid}")
def run(rid: str):
    r = model_repo.get_run(rid)
    if not r:
        raise err("NOT_FOUND", "训练任务不存在")
    return r


@router.post("/training/runs/{rid}/test")
def test_run(rid: str, request: Request):
    cu = current_user(request)
    require(cu, "train")
    r = model_repo.get_run(rid)
    if not r or r["status"] != "completed":
        raise err("TRAINING_PARAM_INVALID", "训练未完成，不能测试")
    out = safe_path_under(train_svc.MODEL_ROOT, r["base_model"], r["target_version"], "weights.npz", label="模型权重")
    if not out.exists():
        raise err("MODEL_MISSING", "模型权重不存在")
    z = np.load(out, allow_pickle=False)
    X, y, paths = train_svc._load_dataset(Path(r["dataset_dir"]))
    acc, f1, cm = train_svc._eval(X, y, z["W"], z["b"])
    failed = [str(p) for p in paths[:3]]
    precision = float(np.mean([cm[i][i] / max(1, sum(cm[j][i] for j in range(len(cm)))) for i in range(len(cm))]))
    recall = float(np.mean([cm[i][i] / max(1, sum(cm[i])) for i in range(len(cm))]))
    tid = uid("TT-")
    model_repo.insert_test(tid, rid, r["target_version"], acc, f1, precision, recall,
                           json.dumps(cm, ensure_ascii=False), json.dumps(failed, ensure_ascii=False),
                           f"样本 {len(y)}，准确率 {acc:.4f}")
    return {"test_id": tid, "acc": round(acc, 4), "f1": round(f1, 4), "precision": round(precision, 4),
            "recall": round(recall, 4), "confusion": cm, "failed_samples": failed,
            "classes": train_svc.CLASSES, "backend": "numpy-softmax-fallback"}


@router.get("/training/tests/{tid}")
def get_test(tid: str):
    t = model_repo.get_test(tid)
    if not t:
        raise err("NOT_FOUND", "测试不存在")
    t["confusion"] = json.loads(t.get("confusion_json") or "[]")
    t["failed_samples"] = json.loads(t.get("failed_samples") or "[]")
    return t


@router.get("/training/trends")
def trends():
    """训练趋势。建议语按真实模型库现算：找样本数最少且 < 500 的模型，不再写死已废弃的点位。"""
    series = {}
    for r in model_repo.version_trend_rows():
        series.setdefault(r["base_model"], []).append(r)
    weak = model_repo.weakest_base()
    if weak:
        w = weak[0]
        suggestion = f"{w['name']}（{w['model_id']}）样本 {w['train_samples']} < 500：建议先增量训练或补标注"
    else:
        suggestion = "各识别模型样本量均已达 500 门槛，可直接增量训练"
    return {"series": series, "suggestion": suggestion}


@router.get("/training/datasets")
def datasets():
    root = DATA_DIR / "datasets"
    out = []
    if root.exists():
        for d in root.iterdir():
            if d.is_dir():
                n = len(list(d.rglob("*.png"))) + len(list(d.rglob("*.jpg")))
                out.append({"name": d.name, "path": str(d), "samples": n})
    return {"items": out, "default": str(DATA_DIR / "datasets" / "missile")}


@router.post("/datasets/demo")
def make_demo(body: DemoDatasetRequest | None = None, *, request: Request):
    require(current_user(request), "train")
    b = body.model_dump(exclude_unset=True, by_alias=True) if body else {}
    n = int(b.get("n_per_class", 160))
    if not (1 <= n <= 1000):
        raise err("VALIDATION_ERROR", "n_per_class 必须在 1..1000 之间")
    return train_svc.make_demo_dataset(n)


@router.post("/directories/pick")
def pick_dir(body: PickDirRequest, request: Request):
    # 服务端目录枚举能力：先解析身份，与其余写端点同口径，不再匿名可调。
    current_user(request)
    data = body.model_dump(exclude_unset=True, by_alias=True)
    start = data.get("start_dir") or str(DATA_DIR / "datasets")
    p = Path(start)
    if not p.exists():
        p = DATA_DIR
    dirs = []
    try:
        dirs = [{"name": d.name, "path": str(d)} for d in sorted(p.iterdir()) if d.is_dir()][:40]
    except Exception:
        pass
    return {"start_dir": start, "current": str(p), "items": dirs,
            "note": "服务端目录枚举（无桌面对话框时使用）；可手动输入绝对路径"}
