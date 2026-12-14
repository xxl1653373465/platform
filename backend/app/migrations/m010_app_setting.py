"""m010：app_setting 运行时设置表。

GridStar.exe 路径、后端 HTTP 地址、MCP 端口改为 UI 可配、存 DB、即时生效：
平台整体搬迁部署时只需在服务页改设置，无需改代码或 .env。
默认值兜底见 services/runtime_cfg.py（来自 core.config）。
"""
from __future__ import annotations

VERSION = 10
NAME = "app_setting"


def upgrade(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS app_setting(
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL DEFAULT '',
        updated_at TEXT
    )""")
