"""m006：热查询索引补齐（性能审计修复）。

背景
----
基线 SCHEMA 只给事件表/分面表/智能体表建了索引，多张高频业务表的
WHERE/ORDER BY 列一直在做全表扫描。数据量小的时候无感，条目/消息/样本
增长后列表页与对话回放会明显变慢。本迁移按 repo 层实际查询补索引：

- chat_message(session_id, seq)：对话回放/历史裁剪/seq 取最大值，
  chat.py、agent_mode.py、agent/session.py、chat_memory.py 共 6+ 处。
- kb_chunk(library_id) / kb_chunk(file_id, seq)：按库统计/清理、按文件取块。
- knowledge_entry(library_id) / ingest_file(library_id)：库内条目/文件列表。
- inference_result(job_id, confidence)：推理结果按置信度排序取低置信样本。
- annotation_sample(domain, updated_at)：标注样本按领域倒序列表与计数。
- approval_item(module, status)：待审批列表与重复检查。
- capture_card(session_id)：按会话取沉淀卡片。
- graph_node_cache(doc_id) / graph_edge_cache(doc_id)：按文档重抽/清理。

全部 IF NOT EXISTS，幂等。chat_message 的 (session_id, seq) 刻意**不建唯一**：
存量库可能已有并发写入产生的重复 seq（seq 竞态已在应用层用事务修复），
唯一索引会让老库迁移直接失败；去重属于数据修复，不在本迁移职责内。
"""
from __future__ import annotations

VERSION = 6
NAME = "hot_query_indexes"

_INDEXES = (
    ("idx_chat_message_session_seq", "chat_message(session_id, seq)"),
    ("idx_kb_chunk_library", "kb_chunk(library_id)"),
    ("idx_kb_chunk_file_seq", "kb_chunk(file_id, seq)"),
    ("idx_knowledge_entry_library", "knowledge_entry(library_id)"),
    ("idx_ingest_file_library", "ingest_file(library_id)"),
    ("idx_inference_result_job_conf", "inference_result(job_id, confidence)"),
    ("idx_annotation_sample_domain_upd", "annotation_sample(domain, updated_at)"),
    ("idx_approval_item_module_status", "approval_item(module, status)"),
    ("idx_capture_card_session", "capture_card(session_id)"),
    ("idx_graph_node_cache_doc", "graph_node_cache(doc_id)"),
    ("idx_graph_edge_cache_doc", "graph_edge_cache(doc_id)"),
)


def upgrade(c) -> None:
    for name, target in _INDEXES:
        c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
