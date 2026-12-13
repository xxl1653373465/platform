from __future__ import annotations
import json
from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from ..core.security import current_user, require, safe_path_under
from ..core.db import query, one, execute
from ..core.config import DATA_DIR
from ..core.errors import err
from ..core import events
from ..services import mesh_engine
from ..services.mesh_dag import STAGES

router = APIRouter(prefix="/api/v1", tags=["tasks"])


def _task_out(t: dict, detail: bool = False) -> dict:
    try:
        params = json.loads(t.get("params_json") or "{}")
    except Exception:
        params = {}
    out = {**t, "params": params, "id": t["task_id"]}
    if detail:
        stages = query("SELECT * FROM mesh_stage WHERE task_id=? ORDER BY seq", (t["task_id"],))
        stage_status = {st["stage_key"]: st["status"] for st in stages}
        out["stages"] = stages
        out["dag"] = [{"key": s["key"], "name": s["name"], "agent": s["agent"],
                       "status": stage_status.get(s["key"], "pending")}
                      for s in STAGES]
        out["quality_rows"] = json.loads(t.get("quality") or "[]") if t.get("quality") else []
        out["artifacts"] = _artifacts(t)
        vs = query("SELECT * FROM mesh_artifact_version WHERE task_id=? ORDER BY attempt DESC", (t["task_id"],))
        out["versions"] = [{k: v[k] for k in ("version", "attempt", "cells", "gates_passed",
                                              "gates_total", "created_at")} | {"sandbox": bool(v["sandbox"])}
                           for v in vs]
        out["current_version"] = vs[0]["version"] if vs else ""
        out["review"] = one("SELECT * FROM mesh_review WHERE task_id=?", (t["task_id"],)) or {
            "verdict": "none", "reason": "", "root_cause": "", "reviewer": ""}
    return out


def _artifacts(t: dict) -> list[dict]:
    proj = t.get("project_id") or ("proj-" + t["task_id"])
    try:
        root = safe_path_under(DATA_DIR / "projects", proj, label="project_id")
    except Exception:
        return []
    out = []
    if root.exists():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out.append({"name": p.name, "path": str(p), "size": p.stat().st_size,
                            "kind": p.suffix.lstrip("."), "download_url": f"/api/v1/tasks/{t['task_id']}/artifacts/{p.name}"})
    return out


@router.get("/tasks")
def list_tasks(status: str | None = None, page: int = 1, size: int = 50):
    sql = "SELECT * FROM mesh_task"
    args = []
    if status and status != "all":
        sql += " WHERE status=?"; args.append(status)
    sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"; args += [size, (page - 1) * size]
    rows = query(sql, args)
    total = (one("SELECT COUNT(*) c FROM mesh_task" + (" WHERE status=?" if status and status != "all" else ""),
                 tuple(args[:1] if status and status != "all" else ())) or {"c": 0})["c"]
    return {"items": [_task_out(t) for t in rows], "total": total}


@router.post("/tasks")
def create(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    return mesh_engine.create_task(body, cu["name"], source=body.get("source", "ui"))


@router.get("/tasks/{task_id}")
def detail(task_id: str):
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    return _task_out(t, detail=True)


@router.post("/tasks/{task_id}/approve")
def approve(task_id: str, request: Request):
    cu = current_user(request)
    require(cu, "approve")
    return mesh_engine.approve(task_id, cu["name"])


@router.post("/tasks/{task_id}/retry")
def retry(task_id: str, body: dict | None = None, *, request: Request):
    require(current_user(request), "train")
    b = body or {}
    return mesh_engine.retry(task_id, b.get("mode", "resume"), b.get("params") or None)


@router.post("/tasks/{task_id}/rerun")
def rerun(task_id: str, body: dict | None = None, *, request: Request):
    """调参重跑（全阶段），产出新的产物版本；旧版本保留可回看。"""
    require(current_user(request), "train")
    return mesh_engine.rerun(task_id, (body or {}).get("params") or None)


@router.post("/tasks/{task_id}/cancel")
def cancel(task_id: str, request: Request):
    require(current_user(request), "train")
    return mesh_engine.cancel(task_id)


@router.get("/tasks/{task_id}/events")
def task_events(task_id: str, seq_from: int = 0, seq_to: int = 0):
    evs = events.events_since(seq_from, 500, correlation_id=task_id)
    if seq_to:
        evs = [e for e in evs if e["seq"] <= seq_to]
    return evs if seq_from or seq_to else {"items": evs}


@router.get("/tasks/{task_id}/artifacts")
def artifacts(task_id: str):
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    return {"items": _artifacts(t)}


@router.get("/tasks/{task_id}/artifacts/{name}")
def artifact_file(task_id: str, name: str, version: str = ""):
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    if version:
        v = one("SELECT dir FROM mesh_artifact_version WHERE task_id=? AND version=?", (task_id, version))
        if not v:
            raise err("NOT_FOUND", f"产物版本不存在：{version}")
        # name 必须是纯文件名：原来直接拼接，URL 编码的 ..%2F 可跳出
        # 版本目录读取服务端任意文件（非版本分支走白名单匹配，不受影响）。
        if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
            raise err("BAD_REQUEST", "非法产物名")
        root = Path(v["dir"]).resolve()
        p = (root / name).resolve()
        if not p.is_relative_to(root):
            raise err("BAD_REQUEST", "非法产物名")
        if not p.exists():
            raise err("NOT_FOUND", f"版本 {version} 下无产物 {name}")
        return FileResponse(str(p), filename=f"{version}_{name}")
    for a in _artifacts(t):
        if a["name"] == name:
            return FileResponse(a["path"], filename=name)
    raise err("NOT_FOUND", "产物不存在")


@router.get("/tasks/{task_id}/versions")
def versions(task_id: str):
    """产物版本列表（每次成功运行/重试产生一版，旧版保留可回看）。"""
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    rows = query("SELECT * FROM mesh_artifact_version WHERE task_id=? ORDER BY attempt DESC", (task_id,))
    items = []
    for i, r in enumerate(rows):
        d = Path(r["dir"])
        files = [{"name": p.name, "size": p.stat().st_size, "kind": p.suffix.lstrip(".")}
                 for p in sorted(d.iterdir()) if p.is_file()] if d.exists() else []
        items.append({**r, "current": i == 0, "sandbox": bool(r["sandbox"]), "files": files})
    return {"items": items, "current": items[0]["version"] if items else ""}


@router.get("/tasks/{task_id}/report")
def report(task_id: str, version: str = ""):
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    proj = t.get("project_id") or ("proj-" + task_id)
    if not version:
        v = one("SELECT version FROM mesh_artifact_version WHERE task_id=? ORDER BY attempt DESC LIMIT 1", (task_id,))
        version = (v or {}).get("version") or "v1"
    p = safe_path_under(DATA_DIR / "projects", proj, "03_mesh", version, "mesh-report.md", label="报告版本")
    if not p.exists():
        raise err("NOT_FOUND", f"报告尚未生成（版本 {version}）")
    return {"version": version, "md_path": str(p),
            "download_url": f"/api/v1/tasks/{task_id}/artifacts/{p.name}?version={version}",
            "content": p.read_text(encoding="utf-8")}


@router.get("/tasks/{task_id}/review")
def get_review(task_id: str):
    r = one("SELECT * FROM mesh_review WHERE task_id=?", (task_id,))
    return r or {"task_id": task_id, "verdict": "none", "reason": "", "root_cause": "", "reviewer": ""}


@router.post("/tasks/{task_id}/review")
def set_review(task_id: str, body: dict, request: Request):
    """网格产物人工确认：闸门通过 ≠ 人工满意。bad 必须选根因（geometry→02A / params→02 重试）。"""
    cu = current_user(request)
    require(cu, "approve")
    return mesh_engine.review_task(task_id, body.get("verdict") or "", cu["name"],
                                   body.get("reason") or "", body.get("root_cause") or "")


@router.get("/tasks/{task_id}/failure")
def failure(task_id: str):
    return mesh_engine.failure_card(task_id)


@router.post("/tasks/{task_id}/escalate")
def escalate(task_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    from ..services.approvals import create_pending
    a = create_pending("memory", title="任务求助：" + (body.get("question") or "")[:40],
                       summary=(body.get("question") or "") + "\n选项：" + json.dumps(body.get("options") or [], ensure_ascii=False),
                       source="失败升级", scope="项目", submitter=cu["name"], rule="人工求助，需专家裁决", type_="experience")
    execute("UPDATE mesh_task SET error_message=COALESCE(error_message,'')||' [已升级人工]' WHERE task_id=?", (task_id,))
    events.publish("task.escalated", {"task_id": task_id, "approval_id": a["uid"], "question": body.get("question")},
                   correlation_id=task_id, producer="MeshTaskEngine")
    return {"approval_id": a["uid"], "status": "pending"}


@router.get("/tasks/{task_id}/dag")
def dag(task_id: str):
    t = one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    return {"task_id": task_id, "nodes": _task_out(t, detail=True)["dag"]}


@router.get("/tasks/{task_id}/agent-log")
def agent_log(task_id: str):
    evs = events.events_since(0, 500, correlation_id=task_id)
    rows = []
    for e in evs:
        if e["event_type"].startswith("task.stage"):
            rows.append({"ts": e["occurred_at"], "agent": e["payload"].get("agent") or e["producer"],
                         "stage": e["payload"].get("stage"), "type": e["event_type"],
                         "message": e["payload"].get("summary") or e["payload"].get("error", {}).get("message", "")
                         if isinstance(e["payload"].get("error"), dict) else e["payload"].get("summary", "")})
    return {"items": rows}


@router.get("/tasks/{task_id}/swimlane")
def swimlane(task_id: str):
    stages = query("SELECT * FROM mesh_stage WHERE task_id=? ORDER BY seq", (task_id,))
    rows = {}
    for s in stages:
        rows.setdefault(s["name"], []).append({"stage": s["stage_key"], "status": s["status"],
                                               "duration_ms": s["duration_ms"], "seq": s["seq"]})
    return {"rows": [{"name": k, "bars": v} for k, v in rows.items()]}


@router.get("/tasks/{task_id}/topology/projection")
def projection(task_id: str, seq: int = 0):
    evs = events.events_since(0, 500, correlation_id=task_id)
    if seq:
        evs = [e for e in evs if e["seq"] <= seq]
    status = {s["key"]: "pending" for s in STAGES}
    for e in evs:
        if e["event_type"] == "task.stage.started":
            status[e["payload"].get("stage")] = "running"
        elif e["event_type"] == "task.stage.completed":
            status[e["payload"].get("stage")] = e["payload"].get("status") or "success"
        elif e["event_type"] == "task.stage.failed":
            status[e["payload"].get("stage")] = "failed"
    nodes = [{"key": s["key"], "status": status.get(s["key"], "pending"), "agent": s["agent"], "name": s["name"]} for s in STAGES]
    edges = [{"from": STAGES[i]["key"], "to": STAGES[i + 1]["key"], "artifact": STAGES[i]["key"] + ".json"} for i in range(len(STAGES) - 1)]
    return {"nodes": nodes, "edges": edges, "seq": seq or (evs[-1]["seq"] if evs else 0)}
