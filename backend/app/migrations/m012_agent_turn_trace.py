"""m012：最小逐轮 LLM trace + 工具审计 run_id 串联。

P0-6：此前只有 agent_tool_call（工具级审计），没有逐轮 prompt/response 规模、
token、耗时、stop_reason 的记录；且 max_turns 一个值混了轮数耗尽/时间预算耗尽。
本迁移：
1. 新增 agent_turn_trace 表，每轮 stream_chat 结束后写一条；
2. agent_tool_call 加 run_id 列，与逐轮 trace 用同一 run_id 串联。
所有变更幂等，存量行 run_id 留空。
"""
from __future__ import annotations

from . import add_columns

VERSION = 12
NAME = "agent_turn_trace"


def upgrade(c) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS agent_turn_trace(
          trace_id TEXT PRIMARY KEY,
          run_id TEXT,
          session_id TEXT,
          turn INT DEFAULT 0,
          model TEXT,
          sys_chars INT DEFAULT 0,
          msg_chars INT DEFAULT 0,
          tool_chars INT DEFAULT 0,
          prompt_tokens INT DEFAULT 0,
          completion_tokens INT DEFAULT 0,
          stop_reason TEXT,
          tool_calls INT DEFAULT 0,
          latency_ms INT DEFAULT 0,
          created_at TEXT)
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_turn_trace_run "
              "ON agent_turn_trace(run_id, turn)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turn_trace_session "
              "ON agent_turn_trace(session_id, turn)")
    add_columns(c, "agent_tool_call", (("run_id", "TEXT"),))
