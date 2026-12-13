"""m007：knowledge_entry.file_id 外键关联 + 剩余高频查询复合索引。

1. knowledge_entry 新增 file_id 列及索引：解决删除知识条目时无法精准级联清理
   ingest_file / kb_chunk / kb_fts / Milvus 向量以及 auto-tag 错拿首文件的问题。
2. 补齐高频热查询复合索引：
   - chat_message(session_id, seq)          对话历史排序与 MAX(seq)
   - agent_tool_call(session_id, created_at) 智能体审计流水与管道快照
   - graph_edge_cache(source_id) / (target_id) 节点关联边查询
   - approval_item(status, created_at)      待审列表排序
   - knowledge_entry(library_id, updated_at) 知识库条目列表排序
"""
from __future__ import annotations

import sqlite3

from . import add_columns

VERSION = 7
NAME = "entry_file_and_indexes"

_INDEXES = [
    ("idx_knowledge_entry_file", "knowledge_entry(file_id)"),
    ("idx_chat_msg_session_seq", "chat_message(session_id, seq)"),
    ("idx_agent_call_session_ts", "agent_tool_call(session_id, created_at)"),
    ("idx_graph_edge_source", "graph_edge_cache(source_id)"),
    ("idx_graph_edge_target", "graph_edge_cache(target_id)"),
    ("idx_approval_status_created", "approval_item(status, created_at)"),
    ("idx_kb_entry_lib_updated", "knowledge_entry(library_id, updated_at)"),
]


def upgrade(c: sqlite3.Connection) -> None:
    add_columns(c, "knowledge_entry", [("file_id", "TEXT DEFAULT ''")])
    for name, expr in _INDEXES:
        c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {expr}")
