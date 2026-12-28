from __future__ import annotations
import sqlite3, threading, uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from .config import DB_PATH

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
# 事务标记：按线程/协程隔离，事务内的 execute 不逐条 commit。
# 用 ContextVar 而非全局布尔，避免并发请求互相误判。
_in_tx: ContextVar[bool] = ContextVar("db_in_tx", default=False)


@contextmanager
def transaction():
    """多写操作的原子性保障（架构评审 P0 修复）。

    用法：
        with transaction():
            execute("INSERT ...")
            execute("UPDATE ...")
    块内任一语句抛异常 → 整体回滚，不留半截数据；正常结束 → 一次 commit。
    嵌套调用安全：内层不重复 BEGIN/COMMIT，由最外层统一收口。
    注意：事务期间持有全局锁，块内不要做网络请求等慢操作。
    """
    with _lock:
        if _in_tx.get():          # 已在事务内（嵌套），直接复用外层事务
            yield
            return
        token = _in_tx.set(True)
        try:
            conn().execute("BEGIN")
            yield
            conn().commit()
        except Exception:
            conn().rollback()
            raise
        finally:
            _in_tx.reset(token)


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def uid(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.execute("PRAGMA busy_timeout=10000")
    return _conn


def execute(sql: str, params=()) -> sqlite3.Cursor:
    with _lock:
        cur = conn().execute(sql, params)
        # 处于 transaction() 事务内时不逐条 commit，由事务统一提交/回滚
        if not _in_tx.get():
            conn().commit()
        return cur


def executemany(sql: str, rows) -> None:
    with _lock:
        conn().executemany(sql, rows)
        if not _in_tx.get():
            conn().commit()


def query(sql: str, params=()) -> list[dict]:
    with _lock:
        rows = conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def one(sql: str, params=()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def scalar(sql: str, params=(), default=None):
    r = one(sql, params)
    if not r:
        return default
    return next(iter(r.values()))


# ⚠️ 基线已冻结（migrations/m001_baseline.py 引用）：
# 新表/新列一律新增编号迁移（app/migrations/mNNN_*.py），不要再改这里。
SCHEMA = r"""
CREATE TABLE IF NOT EXISTS role(
 role TEXT PRIMARY KEY, label TEXT, approve INT DEFAULT 0, write INT DEFAULT 0,
 train INT DEFAULT 0, config INT DEFAULT 0, memory_read INT DEFAULT 1, scope TEXT);

CREATE TABLE IF NOT EXISTS user(
 user_id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
 team TEXT, project TEXT, status TEXT DEFAULT 'active',
 location TEXT, last_active_at TEXT, avatar TEXT);

CREATE TABLE IF NOT EXISTS service(
 service_id TEXT PRIMARY KEY, name TEXT, software TEXT, domain TEXT, endpoint TEXT,
 status TEXT DEFAULT 'stopped', pid TEXT, uptime TEXT, started_at TEXT,
 last_check_at TEXT, error TEXT, integrated INT DEFAULT 0, port INT, version TEXT);

CREATE TABLE IF NOT EXISTS mesh_task(
 task_id TEXT PRIMARY KEY, title TEXT, project_id TEXT, pipeline TEXT,
 status TEXT DEFAULT 'draft', stage TEXT, progress REAL DEFAULT 0,
 priority TEXT DEFAULT 'P1', approval TEXT DEFAULT 'pending',
 owner TEXT, agent TEXT, eta TEXT, cells TEXT, mesh_file TEXT, quality TEXT,
 error_code TEXT, error_message TEXT, retryable INT DEFAULT 0, attempt INT DEFAULT 0,
 source TEXT DEFAULT 'ui', model_path TEXT, params_json TEXT,
 created_at TEXT, updated_at TEXT, finished_at TEXT);

CREATE TABLE IF NOT EXISTS mesh_stage(
 task_id TEXT, stage_key TEXT, seq INT, name TEXT, tools TEXT, status TEXT DEFAULT 'pending',
 attempt INT DEFAULT 0, duration_ms INT DEFAULT 0, summary TEXT, note TEXT,
 started_at TEXT, finished_at TEXT, PRIMARY KEY(task_id, stage_key));

CREATE TABLE IF NOT EXISTS domain_event(
 event_id TEXT PRIMARY KEY, seq INTEGER UNIQUE NOT NULL, event_type TEXT NOT NULL,
 producer_id TEXT, producer_name TEXT, node_id TEXT, correlation_id TEXT,
 causation_id TEXT, payload TEXT, occurred_at TEXT, retention_until TEXT);
CREATE INDEX IF NOT EXISTS idx_event_corr ON domain_event(correlation_id, seq);
CREATE INDEX IF NOT EXISTS idx_event_type ON domain_event(event_type, seq);

CREATE TABLE IF NOT EXISTS knowledge_category(
 id TEXT PRIMARY KEY, name TEXT, parent_id TEXT, count INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS knowledge_library(
 library_id TEXT PRIMARY KEY, name TEXT, description TEXT, scope TEXT,
 docs INT DEFAULT 0, vectors INT DEFAULT 0, updated_at TEXT, color TEXT,
 mode TEXT DEFAULT 'vector', folder TEXT, owner TEXT);
CREATE TABLE IF NOT EXISTS knowledge_entry(
 entry_id TEXT PRIMARY KEY, library_id TEXT, title TEXT, summary TEXT, tags TEXT,
 source TEXT, scope TEXT, owner TEXT, team TEXT, project TEXT, domain TEXT,
 model TEXT, part TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS ingest_file(
 file_id TEXT PRIMARY KEY, library_id TEXT, file_name TEXT, scope TEXT,
 chunk_size INT, step TEXT DEFAULT 'uploaded', percent REAL DEFAULT 0,
 error TEXT, updated_at TEXT, raw_path TEXT, text_len INT);
CREATE TABLE IF NOT EXISTS kb_chunk(
 chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT, seq INT, text TEXT,
 token_count INT, library_id TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(chunk_id UNINDEXED, library_id UNINDEXED, text);

CREATE TABLE IF NOT EXISTS capture_card(
 card_id TEXT PRIMARY KEY, session_id TEXT, type TEXT, summary TEXT,
 suggested_kb TEXT, tags TEXT, source TEXT, expires_at TEXT, action TEXT,
 rule TEXT, judged_by TEXT, created_at TEXT);

CREATE TABLE IF NOT EXISTS approval_item(
 uid TEXT PRIMARY KEY, module TEXT, source TEXT, type TEXT, target TEXT,
 title TEXT, summary TEXT, tags TEXT, submitter TEXT, scope TEXT,
 status TEXT DEFAULT 'pending', reason TEXT, created_at TEXT, decided_at TEXT,
 decided_by TEXT, rule TEXT, moved_from TEXT, moved_at TEXT,
 convert_from TEXT, convert_entry_id TEXT, convert_experience_id TEXT,
 domain TEXT, model TEXT, part TEXT, payload TEXT);

CREATE TABLE IF NOT EXISTS memory_param(
 id TEXT PRIMARY KEY, key TEXT, value TEXT, scope TEXT, source_task TEXT,
 confidence REAL DEFAULT 0.8, status TEXT DEFAULT 'published', updated_at TEXT,
 domain TEXT, model TEXT, part TEXT, owner TEXT, team TEXT, project TEXT);
CREATE TABLE IF NOT EXISTS memory_experience(
 id TEXT PRIMARY KEY, title TEXT, statement TEXT, evidence TEXT, scope TEXT,
 status TEXT DEFAULT 'published', frequency INT DEFAULT 1, updated_at TEXT,
 domain TEXT, model TEXT, part TEXT, owner TEXT, team TEXT, project TEXT);
CREATE TABLE IF NOT EXISTS memory_ledger(
 task_id TEXT PRIMARY KEY, result TEXT, lesson TEXT, reusable_params TEXT,
 artifacts TEXT, updated_at TEXT, scope TEXT DEFAULT '全平台', project TEXT);

CREATE TABLE IF NOT EXISTS base_model(
 model_id TEXT PRIMARY KEY, name TEXT, point TEXT, version TEXT, metric REAL,
 baseline_score REAL, train_samples INT, updated_at TEXT, enabled INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS model_version(
 version TEXT PRIMARY KEY, base_model TEXT, train_type TEXT, dataset_version TEXT,
 sample_count INT, corrected_count INT, baseline_version TEXT, acc REAL, f1 REAL,
 trained_at TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS inference_job(
 job_id TEXT PRIMARY KEY, base_model TEXT, model_dir TEXT, scope TEXT, dataset_id TEXT,
 total INT, processed INT DEFAULT 0, status TEXT, correct INT DEFAULT 0,
 suspicious INT DEFAULT 0, wrong INT DEFAULT 0, corrected INT DEFAULT 0,
 accuracy REAL DEFAULT 0, started_at TEXT, finished_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS inference_result(
 result_id TEXT PRIMARY KEY, job_id TEXT, sample_uri TEXT, predicted_class TEXT,
 predicted_part TEXT, confidence REAL, verdict TEXT, corrected INT DEFAULT 0,
 corrected_class TEXT, corrected_part TEXT, issue TEXT, refluxed INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS training_run(
 run_id TEXT PRIMARY KEY, train_type TEXT, base_model TEXT, dataset_dir TEXT,
 epochs INT, lr REAL, batch_size INT, input_size INT, sample_count INT,
 corrected_count INT, baseline_version TEXT, target_version TEXT, status TEXT,
 progress REAL DEFAULT 0, epoch INT DEFAULT 0, loss REAL, started_at TEXT,
 finished_at TEXT, reason TEXT, log TEXT);
CREATE TABLE IF NOT EXISTS training_test(
 test_id TEXT PRIMARY KEY, run_id TEXT, version TEXT, acc REAL, f1 REAL,
 precision REAL, recall REAL, confusion_json TEXT, failed_samples TEXT,
 report TEXT, tested_at TEXT);

CREATE TABLE IF NOT EXISTS tool(
 tool_id TEXT PRIMARY KEY, label TEXT, domain TEXT, mcp_service_id TEXT,
 enabled INT DEFAULT 1, description TEXT, schema_json TEXT, created_at TEXT,
 calls INT DEFAULT 0, avg_ms INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS mcp_client(
 client_id TEXT PRIMARY KEY, name TEXT, endpoint TEXT, transport TEXT,
 auth TEXT, token TEXT, status TEXT, discovered_tools_json TEXT, created_at TEXT,
 last_error TEXT, tools_count INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS mcp_service(
 service_id TEXT PRIMARY KEY, name TEXT, endpoint TEXT, domain TEXT,
 version TEXT, status TEXT DEFAULT 'draft', created_at TEXT);
CREATE TABLE IF NOT EXISTS mcp_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS skill(
 skill_id TEXT PRIMARY KEY, name TEXT, domain TEXT, trigger TEXT,
 description TEXT, created_at TEXT,
 -- Skill 从「登记表」升级为「可加载能力」：
 -- content 是正文（可来自磁盘 SKILL.md 或界面编写），steps_json 是阶段化步骤，
 -- 智能体运行时真实读取并注入提示词，不再只是一行名字。
 content TEXT, steps_json TEXT, source TEXT DEFAULT 'manual',
 source_path TEXT, enabled INT DEFAULT 1, version TEXT DEFAULT '1.0.0',
 tags TEXT, updated_at TEXT);

CREATE TABLE IF NOT EXISTS app_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, source TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS resource_metric(
 ts TEXT PRIMARY KEY, cpu REAL, gpu REAL, memory REAL, disk REAL, queue_len INT);

CREATE TABLE IF NOT EXISTS flow_context(
 id INTEGER PRIMARY KEY CHECK(id=1), v INT DEFAULT 1, dir TEXT, defects INT DEFAULT 0,
 plan INT DEFAULT 0, plan_executed INT DEFAULT 0, clean_files TEXT, clean_dir TEXT,
 parts_confirmed INT DEFAULT 0, task_id TEXT, last_error TEXT, wrong_parts INT DEFAULT 0,
 updated_at TEXT, loopback INT DEFAULT 0, loop_reason TEXT, review TEXT DEFAULT 'none');

CREATE TABLE IF NOT EXISTS chat_session(
 session_id TEXT PRIMARY KEY, title TEXT, agent TEXT, task_id TEXT,
 created_at TEXT, updated_at TEXT, owner TEXT);
CREATE TABLE IF NOT EXISTS chat_message(
 message_id TEXT PRIMARY KEY, session_id TEXT, role TEXT, agent TEXT,
 content TEXT, meta TEXT, created_at TEXT, seq INTEGER);

CREATE TABLE IF NOT EXISTS annotation_sample(
 sample_id TEXT PRIMARY KEY, domain TEXT, source_uri TEXT, width INT, height INT,
 label_class TEXT, part TEXT, issue TEXT, state TEXT, annotator TEXT,
 corrected INT DEFAULT 0, refluxed INT DEFAULT 0, updated_at TEXT, sha256 TEXT);

CREATE TABLE IF NOT EXISTS graph_node_cache(
 node_id TEXT PRIMARY KEY, type TEXT, label TEXT, properties TEXT, refs TEXT,
 doc_id TEXT, schema_version INTEGER, fresh INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS graph_edge_cache(
 edge_id TEXT PRIMARY KEY, source_id TEXT, target_id TEXT, relation TEXT,
 confidence REAL, doc_id TEXT, schema_version INTEGER, fresh INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS graph_candidate(
 candidate_id TEXT PRIMARY KEY, doc_id TEXT, proposed_type TEXT, sample_text TEXT,
 status TEXT, decided_by TEXT, decided_at TEXT, label TEXT);

CREATE TABLE IF NOT EXISTS idempotency(
 key TEXT PRIMARY KEY, created_at TEXT, response TEXT);
CREATE TABLE IF NOT EXISTS geometry_export(
 export_id TEXT PRIMARY KEY, kind TEXT, source_name TEXT, source_path TEXT, out_name TEXT,
 out_path TEXT, size INT, simulated INT DEFAULT 0, created_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS graph_schema(
 id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT, version INT DEFAULT 1, updated_at TEXT);

-- 02A 脏几何会话：轮次 / 人工判定 / 人工确认 / 方案 全部落库，刷新与换页不丢
CREATE TABLE IF NOT EXISTS defect_session(
 id INTEGER PRIMARY KEY CHECK(id=1), round INT DEFAULT 1, dir TEXT,
 models_json TEXT, files_json TEXT, detections_json TEXT, judge_json TEXT,
 plan_json TEXT, process_status TEXT DEFAULT 'idle', review TEXT DEFAULT 'none',
 clean_files_json TEXT, loopback INT DEFAULT 0, loop_reason TEXT,
 sandbox INT DEFAULT 1, updated_at TEXT);
CREATE TABLE IF NOT EXISTS defect_round(
 round_id TEXT PRIMARY KEY, round INT, result TEXT, method_count INT,
 before_count INT, after_count INT, note TEXT, created_at TEXT);
-- 人工缺陷修复流水（轻交互标注示例工具产出）。
-- 与 defect_round 分表：defect_round 的不变量是「每轮一条」（确定性主键 dr-r<轮次>，
-- result 只有 pass/fail），人工修复是同一轮内可发生多次的动作流水，混写会破坏去重，
-- 且启动清理（DELETE ... NOT LIKE 'dr-r%'）会把它删掉。故独立成表，重启不丢。
CREATE TABLE IF NOT EXISTS defect_manual_fix(
 fix_id TEXT PRIMARY KEY, round INT, file TEXT, type TEXT, methods_json TEXT,
 method_count INT, before_count INT, after_count INT, simulated INT DEFAULT 1,
 matched INT DEFAULT 0, note TEXT, by_user TEXT, created_at TEXT);
-- 02 分部件识别会话（人工判定门控）
CREATE TABLE IF NOT EXISTS part_session(
 id INTEGER PRIMARY KEY CHECK(id=1), model_path TEXT, domain TEXT,
 parts_json TEXT, judge TEXT, confirmed INT DEFAULT 0, raw_count INT DEFAULT 0,
 degraded INT DEFAULT 0, note TEXT, updated_at TEXT,
 -- 批量分部件（原型 PBASE 口径）：多领域模型 × 多数模 × 部件三层
 dir TEXT, selected_json TEXT, checked_json TEXT, files_json TEXT,
 round INT DEFAULT 0, batch_json TEXT, log_json TEXT);
-- 02 网格产物人工确认（闸门通过 ≠ 人工满意）
CREATE TABLE IF NOT EXISTS mesh_review(
 task_id TEXT PRIMARY KEY, verdict TEXT DEFAULT 'none', reason TEXT,
 root_cause TEXT, reviewer TEXT, updated_at TEXT);
-- 02 网格产物版本（每次重试产生新版本目录 v1/v2/v3…）
CREATE TABLE IF NOT EXISTS mesh_artifact_version(
 task_id TEXT, version TEXT, attempt INT, dir TEXT, mesh_file TEXT,
 cells TEXT, gates_passed INT, gates_total INT, sandbox INT DEFAULT 0,
 created_at TEXT, PRIMARY KEY(task_id, version));
-- Schema 候选类型的批准/驳回需要留痕（graph_candidate 已存在，这里补重抽记录）
CREATE TABLE IF NOT EXISTS graph_reextract(
 id TEXT PRIMARY KEY, doc_id TEXT, reason TEXT, nodes_removed INT, edges_removed INT,
 nodes_added INT, edges_added INT, schema_version INT, created_at TEXT);

-- ============ 知识库多维分面体系（faceted knowledge）============
-- 设计要点：分类不再是单一的「数模树」，而是多个彼此正交的「维度(facet)」。
-- 一个知识条目可以同时挂多个维度的多个标签（多对多），
-- 因此「航天领域库」「结构学科库」「失败教训库」都是同一批条目的不同视图，
-- 不需要把文件复制多份。新增一个维度只写 kb_facet 一行，业务代码零改动。
CREATE TABLE IF NOT EXISTS kb_facet(
 facet_id TEXT PRIMARY KEY,          -- 维度键，如 domain / discipline / nature
 name TEXT,                          -- 维度中文名，如「应用领域」
 description TEXT,
 color TEXT DEFAULT '#1f5fbf',
 multi INT DEFAULT 1,                -- 1=一个条目可挂多个标签；0=单选
 builtin INT DEFAULT 0,              -- 1=系统内置维度（可改标签不可删维度）
 sort INT DEFAULT 0,
 created_at TEXT);
-- 维度下的标签（章节）。parent_id 支持任意层级，形成章节树。
CREATE TABLE IF NOT EXISTS kb_tag(
 tag_id TEXT PRIMARY KEY,
 facet_id TEXT NOT NULL,
 parent_id TEXT,                     -- 上级标签，NULL=该维度顶层章节
 name TEXT,
 code TEXT,                          -- 机器可读短码，供检索/编排按码寻址，如 missile / failure
 description TEXT,
 aliases TEXT,                       -- JSON 数组，同义词，供自动打标与检索归一
 sort INT DEFAULT 0,
 builtin INT DEFAULT 0,
 created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_kb_tag_facet ON kb_tag(facet_id, parent_id);
-- 条目 ↔ 标签 多对多。origin: manual=人工挂 / auto=规则自动打标 / inherit=随库继承
CREATE TABLE IF NOT EXISTS kb_entry_tag(
 entry_id TEXT NOT NULL, tag_id TEXT NOT NULL, origin TEXT DEFAULT 'manual',
 confidence REAL DEFAULT 1.0, created_at TEXT,
 PRIMARY KEY(entry_id, tag_id));
CREATE INDEX IF NOT EXISTS idx_kb_entry_tag_tag ON kb_entry_tag(tag_id);
-- 视图库：不搬数据，只存一组标签筛选条件，按条件动态聚合条目。
-- filters_json 形如 {"domain":["missile"],"nature":["failure"]}，
-- 同维度内 OR、跨维度 AND；这是「成功经验库/失败教训库」的实现方式。
CREATE TABLE IF NOT EXISTS kb_view(
 view_id TEXT PRIMARY KEY, name TEXT, description TEXT, color TEXT,
 filters_json TEXT, scope TEXT DEFAULT '全平台', owner TEXT,
 builtin INT DEFAULT 0, sort INT DEFAULT 0, updated_at TEXT);

-- ============ 全平台统一分类体系（跨模块共用同一套维度与章节）============
-- 维度/章节的唯一权威来源仍是上面的 kb_facet / kb_tag（不复制、不另建一套）。
-- 本表只做「任意业务对象 ↔ 章节」的多对多关联：
--   entity_type: kb_entry / kb_library / memory_param / memory_experience /
--                tool / mcp_client / mcp_service / skill / agent
-- 新建一个分类（章节）后，知识库、记忆、MCP、Skill、智能体的新增/编辑表单
-- 都能直接选到它 —— 各模块只多调一次 taxonomy.set_tags，不改自身检索/执行逻辑。
CREATE TABLE IF NOT EXISTS taxonomy_link(
 entity_type TEXT NOT NULL,
 entity_id TEXT NOT NULL,
 tag_id TEXT NOT NULL,
 origin TEXT DEFAULT 'manual',      -- manual=人工选 / auto=规则建议 / inherit=随属主继承
 created_at TEXT,
 PRIMARY KEY(entity_type, entity_id, tag_id));
CREATE INDEX IF NOT EXISTS idx_taxonomy_link_tag ON taxonomy_link(tag_id, entity_type);
CREATE INDEX IF NOT EXISTS idx_taxonomy_link_entity ON taxonomy_link(entity_type, entity_id);

-- ============ 智能体模式（移植自 DeepAgent，与确定性引擎并存）============
-- 计划树整棵存一行 JSON：树本身不大（≤3 层、几十个节点），
-- 整存整取比拆成节点表更简单，也避免父子状态传播时的多行事务。
CREATE TABLE IF NOT EXISTS agent_plan(
 session_id TEXT PRIMARY KEY,
 plan_json TEXT,                     -- PlanNode.to_dict() 的完整树
 title TEXT,
 done INT DEFAULT 0, total INT DEFAULT 0,
 updated_at TEXT);
-- 断点快照：DeepAgent 原实现建了管理器却从未调用 save()，这里真正接线。
-- 粒度为「计划阶段」，一个阶段完成即落一份，恢复时取最近一份。
CREATE TABLE IF NOT EXISTS agent_checkpoint(
 ck_id TEXT PRIMARY KEY,
 session_id TEXT NOT NULL,
 phase_id TEXT,                      -- 触发保存的阶段节点 id
 plan_json TEXT,                     -- 当时的完整计划树
 history_json TEXT,                  -- 最近若干条对话（含 tool 消息，保证 role 序列合法）
 turn INT DEFAULT 0,
 elapsed_ms INT DEFAULT 0,
 knowledge_json TEXT,                -- 当时注入的知识摘要，恢复后可复现依据
 created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_agent_ck_session ON agent_checkpoint(session_id, created_at);
-- 智能体运行留痕：每次工具调用一行，供审计与回放（对齐平台既有 domain_event 风格）
CREATE TABLE IF NOT EXISTS agent_tool_call(
 call_id TEXT PRIMARY KEY,
 session_id TEXT, turn INT, tool_name TEXT, args_json TEXT,
 result TEXT, ok INT DEFAULT 1, verdict TEXT,
 duration_ms INT DEFAULT 0, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_agent_call_session ON agent_tool_call(session_id, turn);

-- ============ 大模型配置中心（借鉴 GridStarAgent config.json 两级结构）============
-- provider 管「连接与鉴权」（base_url/api_key/协议），model 管「具体模型」。
-- 存 SQLite 而非 .env：运行时可增删改、对话时可选模型，无需重启。
-- .env 的 LLM_* 仍作为首次启动的种子与兜底，不破坏既有部署。
CREATE TABLE IF NOT EXISTS llm_provider(
 provider_id TEXT PRIMARY KEY,
 name TEXT,
 base_url TEXT,
 api_key TEXT,                       -- 明文只存后端；API 返回一律脱敏 ********
 api TEXT DEFAULT 'openai-chat',     -- 协议：openai-chat / anthropic-messages
 headers_json TEXT,                  -- 额外请求头（网关鉴权等），JSON 对象
 enabled INT DEFAULT 1,
 is_default INT DEFAULT 0,
 created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS llm_model(
 model_id TEXT PRIMARY KEY,          -- 平台内部 id，如 lm-xxxx
 provider_id TEXT NOT NULL,
 api_model TEXT,                     -- 服务商侧真实模型名（可含路径，如 /root/models/Qwen2.5-32B）
 label TEXT,                         -- 界面显示名
 kind TEXT DEFAULT 'chat',           -- chat=对话 / embedding=向量化
 dimension INT DEFAULT 0,            -- embedding 输出维度（0=未知，首次调用探测）
 context_window INT DEFAULT 0,
 enabled INT DEFAULT 1,
 is_default INT DEFAULT 0,           -- 同 kind 内唯一默认
 created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS idx_llm_model_provider ON llm_model(provider_id, kind);

-- ============ 智能体注册表（智能体成为可管理实体，不再是字符串常量）============
-- category: business=业务域（几何/网格/质量…） / function=功能（调度/检索/沉淀…）
-- tools_json / skills_json 存挂载的能力 id 数组；执行时按挂载裁剪能力发现范围。
-- is_dispatcher=1 的总调度智能体可发现并调用其他智能体（call_agent 内部工具）。
CREATE TABLE IF NOT EXISTS agent_def(
 agent_id TEXT PRIMARY KEY,
 name TEXT NOT NULL,
 category TEXT DEFAULT 'business',
 description TEXT,                   -- 任务描述：告诉调度器它是干什么的
 system_prompt TEXT,                 -- 专属系统提示词（空=用平台默认）
 tools_json TEXT,                    -- 挂载的平台工具/远程工具名数组
 skills_json TEXT,                   -- 挂载的 skill_id 数组
 model_id TEXT,                      -- 绑定的对话模型（空=用默认）
 is_dispatcher INT DEFAULT 0,
 enabled INT DEFAULT 1,
 builtin INT DEFAULT 0,              -- 内置智能体可改不可删
 created_at TEXT, updated_at TEXT);

-- ============ 缺陷目录入库（v3.25：从硬编码迁移到可编辑数据库）============
-- 执行层：11 类缺陷类型（对应 GridStar 工具菜单）
CREATE TABLE IF NOT EXISTS defect_type(
 type_key TEXT PRIMARY KEY,
 category TEXT DEFAULT 'A',          -- A 水密性 / B 干涉 / C 尺度
 name TEXT NOT NULL,
 model TEXT,                         -- 识别模型名
 ver TEXT DEFAULT 'v1.0',
 acc REAL DEFAULT 0,
 f1 REAL DEFAULT 0,
 samples INT DEFAULT 0,
 impact TEXT,
 enabled INT DEFAULT 1,
 builtin INT DEFAULT 1,              -- 内置类型可改不可删
 sort INT DEFAULT 0,
 created_at TEXT, updated_at TEXT);
-- 执行层：每类缺陷的处理方法
CREATE TABLE IF NOT EXISTS defect_method(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 type_key TEXT NOT NULL,
 method_key TEXT NOT NULL,
 name TEXT NOT NULL,
 is_default INT DEFAULT 0,
 description TEXT,
 sort INT DEFAULT 0,
 UNIQUE(type_key, method_key));
CREATE INDEX IF NOT EXISTS idx_defect_method_type ON defect_method(type_key);
-- 定义层：Excel 18 项几何缺陷与特征定义
CREATE TABLE IF NOT EXISTS defect_definition(
 def_key TEXT PRIMARY KEY,
 group_code TEXT NOT NULL,           -- A/B/C/D/E
 name TEXT NOT NULL,
 definition TEXT,                    -- 一句话定义
 criteria TEXT,                      -- 判据
 cause TEXT,                         -- 产生原因
 impact TEXT,                        -- 影响机理
 family TEXT,                        -- 处理技术族
 tools_text TEXT,                    -- 代表工具/命令
 maps_to TEXT,                       -- 映射到 defect_type.type_key
 enabled INT DEFAULT 1,
 builtin INT DEFAULT 1,
 sort INT DEFAULT 0,
 created_at TEXT, updated_at TEXT);
-- 分类管理：动态分组（水密性/干涉/尺度/保留型/简化型/自定义）
CREATE TABLE IF NOT EXISTS defect_group(
 code TEXT PRIMARY KEY,
 name TEXT NOT NULL,
 kind TEXT DEFAULT 'defect',         -- defect / feature
 color TEXT DEFAULT '#3b82f6',
 sort INT DEFAULT 0,
 builtin INT DEFAULT 1,
 created_at TEXT, updated_at TEXT);
"""


def init_db() -> None:
    # Schema 变更走版本化迁移（app/migrations/，PRAGMA user_version 记版本）。
    # 历史手工补丁已归位为 m001–m003，全部幂等：存量老库重放只补盖版本戳。
    with _lock:
        from ..migrations import run_migrations
        run_migrations(conn())
    from .seed import seed_all
    seed_all()
    # v3.25：缺陷目录入库（首次从 Python 常量 seed，之后以 DB 为准）
    from ..services.defect_store import seed_if_empty
    seed_if_empty()
    # 单目录自包含架构：目录移动/跨机解压后自动将库内路径列重定位到当前项目目录
    with _lock:
        from .relocate import auto_relocate_if_needed
        auto_relocate_if_needed(conn())


def log(level: str, source: str, message: str) -> None:
    execute("INSERT INTO app_log(ts,level,source,message) VALUES(?,?,?,?)",
            (now(), level, source, message))


def prune_old_records(max_events: int = 50000, max_logs: int = 20000) -> dict[str, int]:
    """按数量上限滚动裁剪历史 domain_event / app_log，防止 SQLite 长期运行无限膨胀。"""
    removed_events = 0
    removed_logs = 0
    with transaction():
        ev_cnt = int((one("SELECT COUNT(*) c FROM domain_event") or {"c": 0})["c"])
        if max_events > 0 and ev_cnt > max_events:
            cut = one(
                "SELECT seq FROM domain_event ORDER BY seq DESC LIMIT 1 OFFSET ?",
                (max_events - 1,),
            )
            if cut:
                cur = execute("DELETE FROM domain_event WHERE seq < ?", (cut["seq"],))
                removed_events = max(0, cur.rowcount or 0)
        log_cnt = int((one("SELECT COUNT(*) c FROM app_log") or {"c": 0})["c"])
        if max_logs > 0 and log_cnt > max_logs:
            cut = one(
                "SELECT id FROM app_log ORDER BY id DESC LIMIT 1 OFFSET ?",
                (max_logs - 1,),
            )
            if cut:
                cur = execute("DELETE FROM app_log WHERE id < ?", (cut["id"],))
                removed_logs = max(0, cur.rowcount or 0)
    return {"events_pruned": removed_events, "logs_pruned": removed_logs}
