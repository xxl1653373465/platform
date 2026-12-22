"""运行时设置（app_setting 表）：GridStar 路径 / 后端地址 / MCP 端口。

UI 可改、存 DB、即时生效；默认值兜底来自 core.config（.env / 环境变量），
老部署零迁移。services_mgr 启动服务、mesh_engine / capability 取端点时读本模块。

多后端说明：本模块描述的是平台「托管的本地主实例」。第二个后端（如 :1314）
自行运行第二个封装实例（GRIDSTAR_HTTP_URL + MCP_PORT 环境变量），
在平台注册为独立 MCP 客户端 / MCP 服务即可，不受本设置影响。
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

from ..core.config import GRIDSTAR_EXE
from ..core.db import one, execute, now

DEFAULTS = {
    "gridstar_exe": str(GRIDSTAR_EXE),
    "gridstar_http_url": "http://127.0.0.1:1313",
    "mcp_port": "5656",
    "part_dataset_admin_url": os.environ.get(
        "PART_DATASET_ADMIN_URL", os.environ.get("GRIDSTAR_DATASET_ADMIN_URL", "")
    ).strip(),
    "part_training_url": os.environ.get(
        "PART_TRAINING_URL", os.environ.get("GRIDSTAR_TRAINING_URL", "")
    ).strip(),
    "part_inference_host": os.environ.get("PART_INFERENCE_HOST", "127.0.0.1").strip(),
}


def get(key: str) -> str:
    row = one("SELECT v FROM app_setting WHERE k=?", (key,))
    v = (row or {}).get("v")
    return v if v not in (None, "") else DEFAULTS.get(key, "")


def get_all() -> dict:
    return {k: get(k) for k in DEFAULTS}


def set_many(values: dict) -> dict:
    for k, v in values.items():
        if k not in DEFAULTS:
            continue
        execute("INSERT INTO app_setting(k,v,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at",
                (k, str(v), now()))
    return get_all()


def http_url() -> str:
    return get("gridstar_http_url").rstrip("/")


def http_port() -> int:
    return int(urlparse(http_url()).port or 1313)


def mcp_port() -> int:
    try:
        return int(get("mcp_port") or 5656)
    except (TypeError, ValueError):
        return 5656


def mcp_endpoint() -> str:
    return f"http://127.0.0.1:{mcp_port()}"


def mcp_sse() -> str:
    return mcp_endpoint() + "/sse"
