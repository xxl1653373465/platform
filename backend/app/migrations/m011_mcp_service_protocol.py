"""m011：mcp_service 表新增 protocol 列（支持多端口 HTTP 函数直调，免 MCP 中转）。

取值：
- 'mcp'      （默认，兼容既有 svc-gridstar :5656）：走 FastMCP SSE/HTTP 协议；
- 'http-rpc' （如 :1313 / :1314 / :1315 等 GridStar 同款原生 HTTP 端口）：
             平台 tool_exec 直接 POST {"function": 函数名, "param": 参数}，
             无需为每个新端口单独拉起额外的 MCP 封装进程。
"""
from __future__ import annotations

from . import add_columns

VERSION = 11
NAME = "mcp_service_protocol"


def upgrade(c) -> None:
    add_columns(c, "mcp_service", (("protocol", "TEXT DEFAULT 'mcp'"),))
