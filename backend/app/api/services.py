from __future__ import annotations
from urllib.parse import urlparse
from fastapi import APIRouter, Request
from ..core.security import current_user, require
from ..core.errors import err
from ..repo import tool_repo
from ..services import services_mgr, runtime_cfg

router = APIRouter(prefix="/api/v1", tags=["services"])


@router.get("/settings/runtime")
def runtime_settings(request: Request):
    """GridStar 运行时设置（DB 存储，UI 可改）：程序路径 / 后端 HTTP 地址 / MCP 端口。"""
    require(current_user(request), "config")
    return {"items": runtime_cfg.get_all(), "defaults": runtime_cfg.DEFAULTS}


@router.patch("/settings/runtime")
def update_runtime_settings(body: dict, request: Request):
    """保存运行时设置。下次启动/重启服务与状态检查即按新值执行；
    MCP 端口变更时同步内置 svc-gridstar 端点，直注工具路由随之跟随。"""
    require(current_user(request), "config")
    vals = {}
    if "gridstar_exe" in body:
        v = str(body.get("gridstar_exe") or "").strip()
        if not v:
            raise err("VALIDATION_ERROR", "GridStar 程序路径不能为空")
        vals["gridstar_exe"] = v
    if "gridstar_http_url" in body:
        v = str(body.get("gridstar_http_url") or "").strip().rstrip("/")
        p = urlparse(v)
        if p.scheme not in ("http", "https") or not p.hostname or not p.port:
            raise err("VALIDATION_ERROR", "后端 HTTP 地址需形如 http://主机:端口（如 http://127.0.0.1:1313）")
        vals["gridstar_http_url"] = v
    if "mcp_port" in body:
        raw_mp = body.get("mcp_port")
        try:
            mp = int(raw_mp) if raw_mp is not None else 0
        except (TypeError, ValueError):
            raise err("VALIDATION_ERROR", "MCP 端口需为整数") from None
        if raw_mp is None or not 1 <= mp <= 65535:
            raise err("VALIDATION_ERROR", "MCP 端口需在 1–65535 之间")
        vals["mcp_port"] = str(mp)
    out = runtime_cfg.set_many(vals)
    if "mcp_port" in vals:
        try:
            tool_repo.update_service("svc-gridstar", {"endpoint": runtime_cfg.mcp_endpoint()})
        except Exception:
            pass
    return {"items": out, "note": "设置已保存，重启 GridStar 服务后生效"}


@router.get("/services")
def services():
    items = services_mgr.list_services()
    return {"items": items,
            "connected": sum(1 for s in items if s["status"] == "connected"),
            "integrated": sum(1 for s in items if s["integrated"])}


@router.post("/services/{service_id}/start")
def start(service_id: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    return services_mgr.start(service_id)


@router.post("/services/{service_id}/stop")
def stop(service_id: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    return services_mgr.stop(service_id)


@router.post("/services/{service_id}/restart")
def restart(service_id: str, request: Request):
    """重启服务（原型 07 页服务卡「重启」按钮）。与 start/stop 同权限。"""
    cu = current_user(request)
    require(cu, "config")
    return services_mgr.restart(service_id)


@router.get("/services/{service_id}/health")
def health(service_id: str):
    return services_mgr.health(service_id)
