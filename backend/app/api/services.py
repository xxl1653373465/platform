from __future__ import annotations
from fastapi import APIRouter, Request
from ..core.security import current_user, require
from ..services import services_mgr

router = APIRouter(prefix="/api/v1", tags=["services"])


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
