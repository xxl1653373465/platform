"""大模型配置中心 API（独立路由，不碰既有 chat/tools 接口）。

权限：读 = 登录即可（对话选模型下拉需要）；写 = config 权限（管理员）。
api_key 全链路脱敏：GET 永远 ********，PATCH 回传 ******** 表示不修改。
"""
from __future__ import annotations
from fastapi import APIRouter, Request
from ..core.security import current_user, require
from ..services import llm_config

router = APIRouter(prefix="/api/v1", tags=["llm-config"])


@router.get("/llm/providers")
def providers(request: Request):
    current_user(request)
    return {"items": llm_config.list_providers(redact=True), "apis": list(llm_config.SUPPORTED_APIS)}


@router.post("/llm/providers")
def add_provider(body: dict, request: Request):
    require(current_user(request), "config")
    pid = llm_config.save_provider(body)
    return {"provider_id": pid}


@router.patch("/llm/providers/{pid}")
def edit_provider(pid: str, body: dict, request: Request):
    require(current_user(request), "config")
    llm_config.save_provider(body, provider_id=pid)
    return {"ok": True}


@router.delete("/llm/providers/{pid}")
def remove_provider(pid: str, request: Request):
    require(current_user(request), "config")
    llm_config.delete_provider(pid)
    return {"ok": True}


@router.post("/llm/providers/{pid}/discover")
def discover(pid: str, request: Request):
    """调服务商 /models 自动发现模型名列表（不自动入库，由用户勾选添加）。"""
    require(current_user(request), "config")
    return {"models": llm_config.discover_models(pid)}


@router.get("/llm/models")
def models(request: Request, kind: str = "", all: int = 0):
    current_user(request)
    items = llm_config.list_models(kind=kind or None, enabled_only=not all)
    return {"items": items}


@router.post("/llm/models")
def add_model(body: dict, request: Request):
    require(current_user(request), "config")
    mid = llm_config.save_model(body)
    return {"model_id": mid}


@router.patch("/llm/models/{mid}")
def edit_model(mid: str, body: dict, request: Request):
    require(current_user(request), "config")
    llm_config.save_model(body, model_id=mid)
    return {"ok": True}


@router.delete("/llm/models/{mid}")
def remove_model(mid: str, request: Request):
    require(current_user(request), "config")
    llm_config.delete_model(mid)
    return {"ok": True}


@router.post("/llm/models/{mid}/test")
def test(mid: str, request: Request):
    """连通性测试：chat 发一句话 / embedding 编一词并回报维度。"""
    require(current_user(request), "config")
    return llm_config.test_model(mid)
