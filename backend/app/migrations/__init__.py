"""Schema 版本化迁移机制（PRAGMA user_version）。

规则
----
1. 每个迁移是一个编号模块 ``mNNN_xxx.py``，暴露 ``VERSION`` / ``NAME`` / ``upgrade(c)``。
2. ``run_migrations`` 按编号升序执行所有 ``VERSION > user_version`` 的迁移，
   每个成功后立即落版本号并 commit —— 中途崩溃可从断点重跑。
3. **所有迁移必须幂等**（补列先查 PRAGMA table_info、建表用 IF NOT EXISTS、
   数据修复用条件 UPDATE / INSERT OR IGNORE）。这样存量老库（user_version=0
   但补丁早已手工打过）也能安全重放并补盖版本戳。
4. ``core/db.py`` 的 ``SCHEMA`` 已冻结为 m001 基线，**不再往里加表/加列**；
   之后任何 schema 变更 = 新增一个编号迁移文件。
5. 幂等 seed（seed_all / defect_store.seed_if_empty）不属于迁移，
   仍由 init_db 每次启动执行，口径与历史一致。

新增迁移示例
------------
    # m004_add_foo.py
    VERSION = 4
    NAME = "add_foo"
    def upgrade(c):
        c.execute("CREATE TABLE IF NOT EXISTS foo(id TEXT PRIMARY KEY)")
然后在本文件 MIGRATIONS 末尾登记即可。
"""
from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger("migrations")


def add_columns(c: sqlite3.Connection, table: str, cols) -> None:
    """幂等补列：cols 为 (列名, DDL 片段) 序列，已存在的列跳过。"""
    have = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    for col, ddl in cols:
        if col not in have:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _registry():
    from . import (m001_baseline, m002_legacy_repair, m003_incremental_columns,
                   m004_facet_tombstone, m005_agent_knowledge_config,
                   m006_hot_query_indexes, m007_entry_file_and_indexes,
                   m008_agent_mount_modes, m009_tool_gs_function,
                   m010_app_setting, m011_mcp_service_protocol,
                   m012_agent_turn_trace, m013_plan_lifecycle, m014_agent_note,
                   m015_multimodal_kb)
    return [m001_baseline, m002_legacy_repair, m003_incremental_columns,
            m004_facet_tombstone, m005_agent_knowledge_config,
            m006_hot_query_indexes, m007_entry_file_and_indexes,
            m008_agent_mount_modes, m009_tool_gs_function,
            m010_app_setting, m011_mcp_service_protocol,
            m012_agent_turn_trace, m013_plan_lifecycle, m014_agent_note,
            m015_multimodal_kb]


def run_migrations(c: sqlite3.Connection) -> int:
    """按序应用未执行的迁移，返回最终 user_version。调用方需持有 db 全局锁。"""
    version = c.execute("PRAGMA user_version").fetchone()[0]
    mods = sorted(_registry(), key=lambda m: m.VERSION)
    # 编号必须连续且唯一，防止登记时手误造成静默跳版
    expect = [m.VERSION for m in mods]
    if expect != list(range(1, len(mods) + 1)):
        raise RuntimeError(f"迁移编号不连续: {expect}")
    for m in mods:
        if m.VERSION <= version:
            continue
        logger.info("应用迁移 %03d_%s", m.VERSION, m.NAME)
        m.upgrade(c)
        c.execute(f"PRAGMA user_version = {m.VERSION}")
        c.commit()
        version = m.VERSION
    return version
