"""repo：数据访问层（SQL 唯一落点）。

分层约定（渐进式推广，新代码强制、旧代码改动时顺手迁移）
--------------------------------------------------------
- ``api/``      只做 HTTP 语义：鉴权(current_user/require)、scope 过滤、
                参数解析、编排 services/repo、事件广播。**不再 import core.db。**
- ``repo/``     每张表（或紧密关联的表组）一个模块，封装全部 SQL。
                函数签名用业务值，不出现 Request/body 等 HTTP 概念。
                列白名单等数据完整性约束放在这里。
- ``services/`` 跨表业务逻辑与外部集成，可调 repo，不直接写 SQL。
- ``core/db.py`` 只提供连接/事务/执行原语，不含业务 SQL。

已完成：``memory_repo``（v3.28）、``approval_repo`` / ``model_repo``（v3.29）、
``tool_repo`` / ``knowledge_repo``（v3.30）、``mesh_repo`` / ``flow_repo``（v3.31，
含 api/flow.py；model_repo 同期扩充缺陷/部件增量训练共用函数）、
``chat_repo``（收口 chat.py::_accept_user 与 agent_mode.py::_accept_user_message
共用的 user 消息原子写入，取 MAX(seq)+1 与 INSERT 同一事务单点）。
**全部 API 模块 SQL 下沉完成**。v3.32 再收口服务层六模块：train.py（model_repo，
含样本回流 scope 隔离规则）、capability.py / services_mgr.py / mcp_bridge.py
（tool_repo）、knowledge/ingest.py / retrieve.py（knowledge_repo）。
v3.33 收口五个 SQL 密集服务模块：defect_store（defect_catalog_repo）、
llm_config（llm_repo）、graph（graph_repo）、knowledge/facets（facet_repo）、
taxonomy（taxonomy_repo）。均为纯 SQL 搬移、语义零变化，逐一临时库冒烟通过；
facets 曾误重写，已用 zip 底本 + 残留 pyc 字节码取证精确恢复后再下沉。
v3.34 收口服务层最后 12 个残留 SQL 模块，**services/ 全层零 SQL 原语**：
- knowledge/gate、knowledge/embed、knowledge/lib_seed → knowledge_repo
  （新增 library_ids_by_domain / seed_library / seed_entry / fill_library_domain /
  backfill_library_counts / library_exists / entry_exists / library_id_mode_rows /
  count_libraries / entries_without_tags；播种/回填不 touch updated_at、ts 由服务层传入）；
  embed 复用 llm_repo.set_dimension；lib_seed 维度名复用 facet_repo.get_tag、
  原始 link 用 taxonomy_repo.link_tag_ids（不 JOIN，孤儿 link 也返回）。
- chat_memory、agent/session → chat_repo（历史/摘要缓存/session_memory CRUD/
  会话创建与消息落库；事务边界留 session.persist）。
- capture_judge → approval_repo.insert_capture_card。
- mesh_engine → 新 mesh_task_repo（mesh_task/mesh_stage/mesh_review/
  mesh_artifact_version）；跨域写 memory_ledger→memory_repo.upsert_ledger、
  flow_context→flow_repo.set_mesh_loopback、defect_session→mesh_repo.set_defect_loopback
  （后者不 touch updated_at，区别于 patch_defect_session）。
- agent_registry、agent/planner、agent/checkpoint、agent/tool_exec → 新 agent_repo
  （agent_def/agent_plan/agent_checkpoint/agent_tool_call）；
  模型存在性 llm_repo.model_exists、Skill 解析 tool_repo.skill_ids_by_name。
- agent/loop → tool_repo.get_skill_source_path。
均为纯 SQL 搬移、语义零变化；ruff/pyright 0 错、全 API+app.main 导入通过、
12 模块临时库功能冒烟 SINK_SMOKE_OK。
推广顺序：memory ✓ → approvals ✓ → models ✓ → tools ✓ → knowledge ✓ → mesh_ops ✓
→ services 全层 ✓。每搬一个模块跑对应 smoke/离线检查兜底，不做大爆炸式重构。
"""
