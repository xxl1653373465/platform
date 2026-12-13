"""m001：基线 schema（冻结自 core/db.py 的 SCHEMA 常量）。

全部为 CREATE TABLE/INDEX IF NOT EXISTS，天然幂等。
SCHEMA 从此冻结：新表/新列一律走后续编号迁移，不再改基线。
"""
from __future__ import annotations

VERSION = 1
NAME = "baseline"


def upgrade(c) -> None:
    # 运行时延迟导入：避免 migrations ↔ core.db 循环依赖
    from ..core.db import SCHEMA
    c.executescript(SCHEMA)
