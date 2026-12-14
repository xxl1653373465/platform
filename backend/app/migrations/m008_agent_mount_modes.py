"""m008：智能体三路挂载模式开关（tools_mode / skills_mode / knowledge_mode）。

背景
----
此前「空数组 = 全平台能力」的隐式约定与「挂在哪个智能体上、哪个智能体才能用」的直觉冲突。
本迁移为工具(MCP)、Skill、知识库分别增加显式模式列，取值均为 `'mounted'`（仅已挂载，未挂=0）
或 `'all'`（显式允许全平台）：
- 新建智能体默认三路全为 `'mounted'`（严格按挂载隔离）；
- 迁移存量老数据时做一次性平滑赋值，确保既有 6 个智能体升级后不突然失能：
  - 总调度（ag-dispatcher）：tools_mode='all'（仍受只读硬约束）、skills_mode='mounted'、knowledge_mode='all'；
  - 知识检索智能体（ag-knowledge）：tools_mode='mounted'、skills_mode='mounted'、knowledge_mode='all'；
  - 其余既有业务智能体：skills_mode='mounted'；若存量 tools_json 为空则暂赋 tools_mode='all'，
    若 knowledge_libs_json 为空则暂赋 knowledge_mode='all'（界面可随时一键切回严格挂载）。
"""
from __future__ import annotations

from . import add_columns

VERSION = 8
NAME = "agent_mount_modes"


def upgrade(c) -> None:
    have = {r[1] for r in c.execute("PRAGMA table_info(agent_def)").fetchall()}
    fresh_cols = not ({"tools_mode", "skills_mode", "knowledge_mode"} <= have)
    add_columns(c, "agent_def", (
        ("tools_mode", "TEXT DEFAULT 'mounted'"),
        ("skills_mode", "TEXT DEFAULT 'mounted'"),
        ("knowledge_mode", "TEXT DEFAULT 'mounted'"),
    ))
    if not fresh_cols:
        return
    # 平滑迁移已有行：逐行显式落库，避免升级瞬间把已配置好的业务智能体变成零能力
    rows = c.execute(
        "SELECT agent_id, is_dispatcher, tools_json, skills_json, knowledge_libs_json FROM agent_def"
    ).fetchall()
    for aid, is_disp, t_json, _s_json, k_json in rows:
        t_empty = (t_json or "").strip() in ("", "[]", "null")
        k_empty = (k_json or "").strip() in ("", "[]", "null")
        if aid == "ag-dispatcher" or is_disp:
            tm, sm, km = ("all" if t_empty else "mounted"), "mounted", ("all" if k_empty else "mounted")
        elif aid == "ag-knowledge":
            tm, sm, km = "mounted", "mounted", ("all" if k_empty else "mounted")
        else:
            tm = "all" if t_empty else "mounted"
            sm = "mounted"
            km = "all" if k_empty else "mounted"
        c.execute(
            "UPDATE agent_def SET tools_mode=?, skills_mode=?, knowledge_mode=? WHERE agent_id=?",
            (tm, sm, km, aid),
        )
