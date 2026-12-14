"""m009：tool 表 gs_function 列 —— GridStar 直注工具。

背景
----
MCP 薄封装移植进平台（backend/gridstar_mcp）后，GridStar.exe 侧新注册的函数
不再需要逐个写封装：前端在 tool 表登记「函数名 + 描述 + 参数 schema」，
执行时 tool_exec 翻译为 CallGridStarFunction 通用转发调用。

gs_function 记录 GridStar 侧真实函数名；为空 = 纯目录工具（不可直接调用）。
存量种子数据（mesh.import 等）gs_function 保持为空，行为不变。
"""
from __future__ import annotations

from . import add_columns

VERSION = 9
NAME = "tool_gs_function"


def upgrade(c) -> None:
    add_columns(c, "tool", (("gs_function", "TEXT"),))
