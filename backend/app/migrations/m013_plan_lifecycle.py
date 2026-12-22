"""m013：计划生命周期绑定 run_id + 归档状态（P1-3）。

此前 agent_plan 以 session_id 为主键、无 run_id/status，新用户消息进来时
无法区分「继续当前任务」与「开启了新任务」，旧计划被当作当前计划继续强推。
本迁移补：
- run_id：创建该计划的运行标识（新一轮新任务会重建）
- status：active / archived（旧任务归档而非删除，保留历史）
- user_text：创建计划时的用户诉求摘要，供跨任务判定参考
幂等补列，存量行默认 active。
"""
from __future__ import annotations

from . import add_columns

VERSION = 13
NAME = "plan_lifecycle"


def upgrade(c) -> None:
    add_columns(c, "agent_plan", (
        ("run_id", "TEXT DEFAULT ''"),
        ("status", "TEXT DEFAULT 'active'"),
        ("user_text", "TEXT DEFAULT ''"),
    ))
