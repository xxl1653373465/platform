"""m003：历史增量补列（v3.23–v3.26 手工补丁归位，顺序与原 init_db 一致，幂等）。

SQLite 的 CREATE TABLE IF NOT EXISTS 不会给已存在的表补列，故显式 ALTER。
本迁移把散落在 init_db 里的十几段 PRAGMA table_info + ALTER 补丁收敛为一处；
之后新增列请开新编号迁移，不要再往这里堆。
"""
from __future__ import annotations

from . import add_columns

VERSION = 3
NAME = "incremental_columns"


def upgrade(c) -> None:
    # 老库的 part_session 只有单数模字段，批量分部件需要新增列。
    add_columns(c, "part_session", (
        ("dir", "TEXT"), ("selected_json", "TEXT"), ("checked_json", "TEXT"),
        ("files_json", "TEXT"), ("round", "INT DEFAULT 0"),
        ("batch_json", "TEXT"), ("log_json", "TEXT")))
    # 跨页回环：02 网格人工判「不满意 → 几何根因」要能回写 02A 的回环标记
    add_columns(c, "flow_context", (
        ("loopback", "INT DEFAULT 0"), ("loop_reason", "TEXT"),
        ("review", "TEXT DEFAULT 'none'")))
    # 知识条目补「性质/学科」等高频直读列：多维标签是权威来源，
    # 这些列只是冗余投影，方便旧 SQL 与列表页不 JOIN 也能显示与排序。
    add_columns(c, "knowledge_entry", (
        ("nature", "TEXT"), ("discipline", "TEXT"), ("stage", "TEXT"),
        ("defect", "TEXT"), ("method_code", "TEXT"), ("outcome", "TEXT")))
    # Skill 升级为可加载能力：老库只有登记表五列，这里补正文/步骤/来源/启停。
    add_columns(c, "skill", (
        ("content", "TEXT"), ("steps_json", "TEXT"), ("source", "TEXT DEFAULT 'manual'"),
        ("source_path", "TEXT"), ("enabled", "INT DEFAULT 1"),
        ("version", "TEXT DEFAULT '1.0.0'"), ("tags", "TEXT"), ("updated_at", "TEXT")))
    # v3.24 #70 MCP 客户端补原型同款字段：描述 / 启用开关 / 更新时间 / 逐工具停用名单。
    # 都是**真实生效**的：enabled=0 时 capability.list_remote_tools 直接跳过该客户端，
    # disabled_tools_json 里的工具名同样被剔除 → 智能体下一轮真的发现不到，不是摆设。
    add_columns(c, "mcp_client", (
        ("description", "TEXT"), ("enabled", "INT DEFAULT 1"),
        ("updated_at", "TEXT"), ("disabled_tools_json", "TEXT")))
    # 工具补可编辑字段：分类/标签/来源，支持界面增删改与按分类发现
    add_columns(c, "tool", (
        ("category", "TEXT"), ("tags", "TEXT"), ("source", "TEXT DEFAULT 'manual'"),
        ("updated_at", "TEXT"), ("remote_name", "TEXT")))
    # 知识库补「应用领域 + 向量模型」：建库时可选分类领域与 embedding 模型。
    # embed_model 存 llm_model.model_id 或 'local-bge'（默认本地 onnx）。
    add_columns(c, "knowledge_library", (
        ("domain", "TEXT"), ("embed_model", "TEXT DEFAULT 'local-bge'")))
    # v3.23 #65：新建知识库对齐原型 —— 分块策略/大小/重叠、向量库、直读存放位置。
    # 都是**真实生效**的字段：ingest.chunk_text 会按库级配置切块，不是摆设。
    add_columns(c, "knowledge_library", (
        ("chunk_strategy", "TEXT DEFAULT 'semantic'"),
        ("chunk_size", "INT DEFAULT 512"),
        ("chunk_overlap", "INT DEFAULT 64"),
        ("vector_store", "TEXT DEFAULT 'Milvus Lite（本地）'"),
        ("storage_type", "TEXT DEFAULT 'local'")))
    # v3.26：Reranker + 检索策略（内网部署模型直接添加使用）
    add_columns(c, "knowledge_library", (
        ("rerank_model", "TEXT"),
        ("retrieve_strategy", "TEXT DEFAULT 'hybrid_rrf'")))
    # v3.26：智能体知识检索模式（smart/always/off）
    add_columns(c, "agent_def", (("rag_mode", "TEXT DEFAULT 'smart'"),))
    # v3.26：会话上下文摘要缓存（压缩历史用，不每轮重新生成）
    add_columns(c, "chat_session", (("context_summary", "TEXT"),))
    # v3.26：会话级记忆（每轮提取的参数/决策，会话内有效）
    c.execute("""CREATE TABLE IF NOT EXISTS session_memory(
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
        kind TEXT DEFAULT 'param', title TEXT, value TEXT,
        created_at TEXT, updated_at TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sess_mem ON session_memory(session_id)")
    # 分块记录所用向量模型：换模型重建时按此列区分新旧向量，避免混检。
    add_columns(c, "kb_chunk", (("embed_model", "TEXT DEFAULT 'local-bge'"),))
