from __future__ import annotations
import shutil
from datetime import datetime, timedelta, timezone
import psutil
from fastapi import APIRouter
from ..core.config import DATA_DIR
from ..core.db import query, one, now
from ..core import events
from ..services import services_mgr, usage_stats

# 预热非阻塞 CPU 采样：interval=None 首次调用返回 0，之后返回距上次调用的均值。
# 监控页 10s 轮询一次，正好得到这 10s 的真实平均占用，不再阻塞线程池 0.3s。
psutil.cpu_percent(interval=None)

router = APIRouter(prefix="/api/v1", tags=["monitor"])


@router.get("/monitor/kpi")
def kpi():
    total = (one("SELECT COUNT(*) c FROM mesh_task") or {"c": 0})["c"]
    completed = (one("SELECT COUNT(*) c FROM mesh_task WHERE status='completed'") or {"c": 0})["c"]
    failed = (one("SELECT COUNT(*) c FROM mesh_task WHERE status='failed'") or {"c": 0})["c"]
    n = completed + failed
    return {"tasks_total": total, "completed": completed, "failed": failed, "n": n,
            "success_rate": round(completed / n, 4) if n else None,
            "first_pass_rate": round(sum(1 for t in query("SELECT attempt FROM mesh_task WHERE status='completed'") if t["attempt"] == 0) / completed, 4) if completed else None,
            "sample_sufficient": n >= 30, "note": None if n >= 30 else "样本不足（n<30）"}


@router.get("/monitor/queue")
def queue():
    rows = query("SELECT status,COUNT(*) c FROM mesh_task GROUP BY status")
    return {"items": rows, "queued": next((r["c"] for r in rows if r["status"] == "queued"), 0),
            "running": next((r["c"] for r in rows if r["status"] == "running"), 0)}


@router.get("/monitor/resources")
def resources(window: int = 60):
    # 盘符跟随数据目录，不再硬编码 E:\（换盘符/换机器部署即 500）。
    disk = shutil.disk_usage(DATA_DIR.anchor or ".")
    mem = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=None)
    return {"ts": now(), "cpu": cpu, "gpu": None, "gpu_note": "未检测到可用 GPU 指标",
            "memory": round(mem.percent, 1), "disk": round(disk.used / disk.total * 100, 1),
            "queue_len": (one("SELECT COUNT(*) c FROM mesh_task WHERE status IN ('queued','running')") or {"c": 0})["c"]}


@router.get("/monitor/logs")
def logs(limit: int = 60):
    return {"items": query("SELECT * FROM app_log ORDER BY id DESC LIMIT ?", (limit,))}


@router.get("/monitor/errors")
def errors():
    return {"items": query("SELECT error_code code,COUNT(*) count FROM mesh_task WHERE error_code<>'' GROUP BY error_code ORDER BY count DESC")}


@router.get("/monitor/events")
def monitor_events(limit: int = 80):
    """监控首屏事件回填：取最近 limit 条领域事件（倒序）。"""
    limit = max(1, min(int(limit or 80), 300))
    mx = int((one("SELECT COALESCE(MAX(seq),0) m FROM domain_event") or {"m": 0})["m"])
    items = events.events_since(max(0, mx - limit), limit)
    return {"items": list(reversed(items)), "max_seq": mx}


@router.get("/monitor/services")
def svc():
    return {"items": services_mgr.list_services()}


@router.get("/monitor/token-usage")
def token_usage(days: int = 7):
    """按天与按模型聚合大模型 Token 用量（区分实测与估算）。"""
    return usage_stats.aggregate(days=days)


@router.get("/agents/activity")
def agent_activity(window: int = 3600):
    # 原实现 events_since(0,500) 按 seq ASC 取的是**最旧** 500 条，
    # 事件表增长后统计永久停滞，window 参数也从未被消费。
    # 现与 monitor_events 同口径取最近 500 条，再按时间窗过滤。
    mx = int((one("SELECT COALESCE(MAX(seq),0) m FROM domain_event") or {"m": 0})["m"])
    evs = events.events_since(max(0, mx - 500), 500)
    cutoff = (datetime.now(timezone.utc).astimezone()
              - timedelta(seconds=max(60, int(window or 3600)))).isoformat(timespec="seconds")
    out = {}
    for e in evs:
        if (e.get("occurred_at") or "") < cutoff:
            continue
        if e["event_type"] == "task.stage.started":
            a = e["payload"].get("agent") or e["producer"]
            d = out.setdefault(a, {"agent": a, "calls": 0, "failed": 0, "total_ms": 0})
            d["calls"] += 1
        if e["event_type"] == "task.stage.failed":
            a = e["payload"].get("agent") or e["producer"]
            out.setdefault(a, {"agent": a, "calls": 0, "failed": 0, "total_ms": 0})["failed"] += 1
        if e["event_type"] == "task.stage.completed":
            a = e["payload"].get("agent") or (e["payload"].get("agent") or e["producer"])
            d = out.setdefault(a, {"agent": a, "calls": 0, "failed": 0, "total_ms": 0})
            d["total_ms"] += int(e["payload"].get("duration_ms") or 0)
    return {"items": [{**v, "avg_ms": int(v["total_ms"] / v["calls"]) if v["calls"] else 0} for v in out.values()]}
