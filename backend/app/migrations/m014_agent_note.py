"""m014：智能体草稿纸 agent_note（P1-1）。

工具长回执被截断后中间数值永久丢失、模型没有落盘通道。新增按会话隔离的
key/value 草稿纸工具（write_note / read_note），让模型把精确参数/对象 ID/
失败根因外置，突破单轮回执截断与上下文窗口限制。
"""
from __future__ import annotations

VERSION = 14
NAME = "agent_note"


def upgrade(c) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS agent_note(
          session_id TEXT NOT NULL,
          key TEXT NOT NULL,
          value TEXT,
          updated_at TEXT,
          PRIMARY KEY(session_id, key))
    """)
