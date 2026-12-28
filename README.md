# CFD 网格生成智能平台（单目录自包含便携架构）

整个项目采用**单一目录全自包含架构**：前后端代码、便携式 Python 运行时、全部预装依赖与离线 `.whl` 包、本地 ONNX 中文向量模型、Milvus Lite 向量库、SQLite 业务数据库、内置多文件 Skill、演示 CAD 数模与可选本地 Neo4j 知识图谱全部收敛在同一项目根目录下。

**直接将本项目目录压缩为一个 `.zip` 拷贝至任意 Windows 机器、任意盘符（含中文路径），解压后双击根目录 `启动平台.bat` 即可一键运行，无需安装 Python、无需联网、无需手工重定位路径。**

## 目录架构

```text
platform/                           ← 唯一项目根目录（整包压缩即可跨机迁移）
├── 启动平台.bat                     ← 一键启动入口（自检环境 → 启动后端 → 自动打开浏览器）
├── 停止平台.bat                     ← 一键停止入口（优雅关闭 8010 后端 / 5656 MCP / 可选 Neo4j）
├── .env / .env.example             ← 环境变量与配置模板（所有目录默认自动按相对路径解析）
├── requirements.txt                ← Python 依赖精确锁定清单
├── backend/                        ← FastAPI 后端 + 多智能体编排核心 + 自有 GridStar MCP 封装
├── frontend/                       ← 零构建、零外部 CDN 的原生 ES Module 前端
├── builtin_skills/                 ← 内置 CFD 领域多文件 Skill 规范包
├── pointcloud_server/              ← 部件点云数据集管理 / 推理 / 训练服务端
├── runtime/                        ← 统一运行环境与离线依赖（随项目打包，Git 自动忽略）
│   ├── python/                     ← 便携式 CPython 3.12（已预装全部依赖库）
│   ├── models/bge-small-zh-v1.5/   ← 本地离线 ONNX 中文向量嵌入模型（512 维）
│   ├── wheels/                     ← 全量离线 .whl 安装包（供后续扩展或离线重装）
│   └── neo4j/                      ← 可选本地 Neo4j 5.26 + JDK 21（未启动时自动降级 SQLite 图谱投影）
├── data/                           ← 统一业务与向量持久化目录（随项目打包，Git 自动忽略）
│   ├── platform.db                 ← 核心 SQLite 数据库（启动内置跨盘符/跨目录路径自愈）
│   ├── milvus/milvus_lite.db/      ← Milvus Lite 本地向量数据库
│   ├── knowledge/                  ← 知识库原件与 multimodal/ 多模态样本图库
│   ├── skills/                     ← 用户上传与在线编辑的托管 Skill 包
│   ├── demo/                       ← 自包含演示 CAD 数模（missile.iges / Duct.igs / Spacecraft.stp 等）
│   ├── docs/                       ← 几何缺陷定义等业务参考资料
│   └── projects/ annotations/ datasets/ models/ geometry/ jobs/ logs/
├── scripts/                        ← 启停、脱敏打包（pack_for_intranet.py）与运维脚本
├── tools/                          ← 冒烟自检与维护工具
└── tests/                          ← 离线回归测试套件与静态质量门禁（lint_gate.py）
```

## 快速启动与迁移

- **一键启动**：双击根目录 `启动平台.bat`（或执行 `scripts\start_all.bat`），自动打开 `http://127.0.0.1:8010/#/index`；如需同时拉起本地 Neo4j 图谱服务，执行 `启动平台.bat --neo4j`（或双击 `runtime\neo4j\启动Neo4j.bat`）。
- **一键停止**：双击根目录 `停止平台.bat`（连同停止 Neo4j 可传 `停止平台.bat --neo4j`）。
- **跨机迁移 / 打包**：
  1. **自用整包迁移**：直接将整个项目文件夹压缩为 `.zip`，拷到目标机任意位置解压后双击 `启动平台.bat` 即可（首次启动时 `backend/app/core/relocate.py` 会自动把数据库内历史路径重定位到新目录；若路径含中文，`backend/app/core/config.py` 会自动维护免管理员权限的纯 ASCII 目录联接供 Milvus/ONNX 使用）。
  2. **脱敏分发打包**：双击 `scripts\pack.bat`（或运行 `runtime\python\python.exe scripts\pack_for_intranet.py --out ..\cfd-platform-release --zip`），自动做 WAL 一致性快照、清空云端 API Key、剔除临时日志与缓存并产出单文件 `.zip`。
- **离线安装扩展依赖**：
  ```bat
  runtime\python\python.exe -m pip install --no-index --find-links runtime\wheels <包名>
  ```

## 模块

| 模块 | 位置 | 能力 |
|---|---|---|
| 系统/事件 | backend/app/api/system.py、core/events.py | health/meta、LLM 状态、SSE `/events`（Last-Event-ID 补发） |
| 用户权限 | api/users.py、core/security.py | 5 角色 × 11 权限、身份切换、scope 过滤 |
| 服务 | api/services.py、services/services_mgr.py | GridStar 真实启动、MCP 5656、geom/solver 501 |
| 网格任务 | api/tasks.py、services/mesh_engine.py | 8 阶段 DAG、HITL、水位/质量闸门、失败卡、重试、产物 |
| 脏几何 | api/mesh_ops.py、pages/defect.js | 11 类缺陷清单、方案执行、干净数模交接；模型未提供时返回 MODEL_MISSING |
| 智能问答 | api/chat.py、services/llm.py、capture_judge.py | 真实 LLM + RRF RAG、可选模型、来源标注（知识库+记忆）、Enter 发送、智能沉淀（先判值不值）、5 秒提示卡 |
| 智能体模式 | api/agent_mode.py、services/agent/* | 多智能体并行/串行协同、父子结构化 `<handoff_context>` 与工具证据回传、会话记忆原地更新与长期记忆跨轮继承 |
| 大模型配置 | api/llm_admin.py、services/llm_config.py | 多服务商 Provider+Model 两级（chat/embedding/reranker/mm_embedding）、发现模型、测试、Key 脱敏 |
| 智能体注册表 | api/agent_registry.py、services/agent_registry.py | 可新增/分类（业务/功能）/三路严格挂载隔离；总调度 call_agent 并行/串行互调 |
| 知识库 | api/knowledge.py、api/multimodal_kb.py | 文本+多模态视觉双模检索（以图搜图/以文搜图/GridStar 截图缺陷核验与机型识别）、FTS5+Milvus RRF |
| 记忆/审批 | api/memory.py、api/approvals.py | 参数/经验/台账、会话记忆与共享草稿纸、卡片内审批、改投/升级/降级/去重 |
| 模型训练 | api/models.py、services/train.py | 目录选择、参数校验、增量/从零、测试混淆矩阵、推理与纠正 |
| 工具/MCP | api/tools.py、services/mcp_bridge.py | MCP 客户端注册与 tools/list、多端口 HTTP-RPC 网关、工具/Skill 多文件包 |
| 用户管理 | api/governance 页面、api/monitor.py | 用户/权限矩阵、资源采样、日志、错误码、Agent 活动 |

前端为无构建的 ES Module SPA（`frontend/assets/js`），零外部 CDN；所有密钥仅存后端 `.env` 或本地 SQLite（交付打包自动脱敏）。

## 测试与质量门禁

```bat
runtime\python\python.exe tests\lint_gate.py
runtime\python\python.exe tools\agent_smoke.py
runtime\python\python.exe tests\agent_interaction_memory_check.py
runtime\python\python.exe tests\platform_audit_regression_check.py
```

## v3.54 功能增强（2026-12-14）· Skill 多文件包与目录树 + 对话体验修复 + 三路检索闭环与严格挂载隔离

### 1. Skill 多文件上传与 IDE 式双栏目录树
- 新增 `services/skill_pkg.py`：支持单/多文件、保留层级文件夹与 ZIP 安全解包，启动自动关联内置 Skill 目录包。
- 新增 `POST /skills/upload` 与 `GET /skills/{id}/files`；前端提供上传预览与宽屏双栏目录树 / Markdown / 源码查看器。

### 2. 会话切换防空白与智能自动滚动
- `core.js` 改为按完整 `location.hash` 拦截过期渲染；`chat.js` 并行加载 + 20s 宽限期回放；`agent_mode.py` 中断/异常/仅工具调用场景的持久化兜底。
- 新增智能自动跟随滚动与悬浮「↓ 回到底部」提示按钮；管道日志与深度思考区同步防抢滚。

### 3. Skill / 知识库 / 记忆三路检索闭环
- 提示词显式输出 `skill_id`，`read_skill` 支持 id/名称双兜底；修复中文 n-gram 与跨语言词根匹配及白名单截断顺序。
- `query_knowledge` 透传 agent 与 `explicit=True`，区分显式白名单与启发式路由；`fts_probe` 真实生效，facets 包容 general 条目。
- `agent_mode.py` 接入 `session_memory` 回写并扩充 CFD 参数正则；`memory_recall` 增补同义词与 `published_only` 分离；记忆预算提至 1200 并统一 `chat.py` 口径。

### 4. 方案 A 三路严格挂载隔离（m008）
- 新增 `m008_agent_mount_modes` 迁移（`tools_mode / skills_mode / knowledge_mode`）：新建默认「全部仅已挂载」（未挂=0），存量平滑迁移。
- 全链路裁剪工具/Skill/知识库目录提示词与执行期权限（覆盖 `read_skill / query_knowledge / read_knowledge_entry / read_knowledge_chunk / chat.py`）。
- 前端升级三标签统一挂载选择器：支持按 MCP 客户端整包一键勾选、只读快捷选与新建/编辑统一配置。

## v3.53 体验优化（2026-12-13）· 智能体验与视觉升级 + 进行中会话断点续接修复

### 前端智能体验与视觉质感
- `chat.js`：接入 `reasoning_chunk` 可折叠深度思考卡、红色停止生成按钮（联动 `POST /agent/cancel/{sid}`）、文内 `[n]/(Mn)` 高亮可点击证据溯源抽屉、回答底部上下文行动芯片及工作台预填交接。
- `flow-pipeline.js`：高频 CFD/平台工具中文业务语义映射、关键入参摘要与运行中节点实时秒表。
- 新增 `copilot.js` 全局 AI 副驾驶侧滑抽屉（顶栏按钮 + Ctrl+K 呼出，自动感知页面/任务/服务上下文并提供快捷建议，支持流式思考与完整页交接）。
- `workbench.js`：顶部新增自然语言智能指挥舱指令栏，替换原生 `prompt()` 驳回弹窗为自定义模态框。
- `core.js / platform.css`：浅色/深色工程蓝图主题一键切换（localStorage 持久化）、骨架屏加载与全局 tabular-nums。

### 进行中会话断点续接
- `chat_runs.py`：为进行中会话新增事件缓冲（相邻 `text_chunk/reasoning_chunk` 自动合并）与线程安全实时订阅广播 `subscribe()/record_event()`。
- `agent_mode.py / chat.py`：新增 `GET /api/v1/agent/stream/{sid}` 断点续接流端点，并在异常/取消/收尾路径确保广播 `agent.run.finished`。
- `chat.js`：打开状态为「进行中」但本地 `_runs` 无登记的会话（刷新页面、从副驾驶跳入或跨页签）时，自动展示运行态与停止按钮，通过 `/agent/stream/{sid}` 重放缓冲事件并无缝续接实时流。

### 回归证据
ruff 0 / pyright 0、前端 ESM 36 模块 / 101 import / 578 符号 0 错误、`event_schema_check` 15/15、实机浏览器 0 报错、断点续接端到端通过。

## v3.52 架构优化（2026-12-13）· 全栈架构与安全性能深度优化（Phase 1-4）

### Phase 1 · 核心 Bug 止血与高危安全防线
- 修复 `events.publish` seq 竞态、`services_mgr.restart` 端口缓存击穿与 FD 泄漏、`mesh_engine.retry` 取消标志与版本覆盖、`flow.py` cleanFiles 双重序列化、`tools(/test)` 误建测试客户端、`defect_store/m002` 事务与删除安全。
- 修复 agent loop 原地改写 history 破坏 `_dirty_from` 游标、`context.py` 负预算切片、`llm_stream` 重试污染 `tool_states`、`chat_memory` 摘要缓存失效与 orphan tool 消息。
- 补齐执行期工具白名单与只读约束、`call_agent` 调度权与递归深度校验、路径穿越守卫（`safe_segment/safe_path_under/ensure_under_any`）、禁用 `allow_pickle=True`、MCP token 脱敏与 stdio 限制、前端多处 XSS 转义与弹窗活体容器刷新修复。

### Phase 2 · 并发异步与数据一致性加固
- SSE `/events` 改纯异步 `async_wait_for_change`（0 线程池占用）；agent loop 同步 I/O 卸载 `asyncio.to_thread`；`mcp_bridge` 原生 async `acall_tool` + 真实超时 + token 透传 + 跨会话端点写锁。
- `chat_runs` 会话级互斥锁（409 冲突保护）、取消回调与 `/agent/cancel/{sid}`、有界队列背压、删会话取消后台任务；子智能体 `sub_sid` 复用隔离、剩余预算裁剪与 usage 汇总。
- 新增迁移 m007（`knowledge_entry.file_id` + 7 个复合热索引）；入库单事务+失败回滚、删条目级联清理、taxonomy 统一双写、`approvals.approve` 原子条件更新与 catalog 失效。

### Phase 3 · 性能热点、N+1 消除与前端泄漏优化
- 消除 facets（`tag_tree` 2 SQL / `facet_matrix` 4 SQL / `resolve_for` 5 SQL）、`chat/sessions` 窗口函数查询、capability 单次 `list_skills`、`agent_registry` 批量标签 N+1；graph 合并去重 refs、写真实 `schema_version`、Neo4j 锁与退避重连及删边同步。
- 新增 `core/http_pool.py` 共享 httpx 连接池并接入 lifespan；`llm_config` 新增 `embed_batch_via_api` 批量向量化。
- 前端 `flow-pipeline.js` 动态绑解全局指针监听 + `beginBatch/endBatch` 批量回放；`mesh.js` SSE 防抖单飞合并；`chat.js` 流式 AbortController 与事件缓冲上限；`kb-facets.js` 并发拉取。

### Phase 4 · 架构治理与模块化收口
- 补齐 `defect_ops / parts_ops` 22 个工作流写端点 `require(train)` 鉴权、文档上传大小/二进制校验、`CORS_ORIGINS` 环境变量支持与 `/api/v1/meta` 路径下发。
- capability 提示词远程工具名去重（约减半 token）、`context.prune_messages_for_window` 早期工具回执折叠、`db.prune_old_records` 启动滚动归档。
- `loop.py`（1320 → 814 行）拆分为 `loop_knowledge.py` 与 `loop_builtin.py`（100% 兼容导出）。
- `mesh.js` 统一复用 `ui.js mdToHtml`、核心页面接入动态 `defaultPath` 替换硬编码绝对路径、`platform.css` 对齐 `.sidebar` 246px 宽度。

### 回归证据
ruff 0 / pyright 0、前端 ESM 35 模块 / 98 import / 561 符号 0 错误、专项 86/86、离线回归 390/390、8010 实时冒烟 128/128 PASS。

## v3.51 工程优化（2026-12-13）· 门禁转绿 + 目录缓存失效接线 + v3.50 离线回归 + Git 版本控制

本轮清偿审计发现的 P0/P1 项，并建立版本控制（不改任何业务语义）。

### P0 · lint 门禁转绿 + 诊断脚本恢复真离线
`tests/v327_persist_diag.py` 的 monkeypatch 仍指向 `session.query/one/execute/uid`，但 SQL 早已下沉 `chat_repo`，这些属性已不存在 → pyright 报 4 个新增违规、门禁红；更危险的是注入失效后脚本会经 `chat_repo` **写进生产库**（违背其「不写库」契约）。
- 注入点改为 `chat_repo` 具名函数（`message_rows_desc/next_seq/insert_message/touch_session/session_exists/insert_session`）+ `sess_mod.now/transaction`，并假掉 planner 构造读取的 `agent_repo.get_plan_row`，全程零真实 DB 访问。
- 假实现签名与原函数一致（避免 pyright `reportAssignmentType`）；三场景去重断言不变（user=1 / 新落 user=0 / 可见 user=1、内部行=2）。
- 只读核实生产库 `diag-%` 会话为 0，未被污染。

### P1 · 知识目录缓存失效接线（catalog.invalidate）
`services/knowledge/catalog.py::invalidate()` 此前**零调用**（死代码）——建库/删库后智能体知识目录最长陈旧 60s。在 `api/knowledge.py` 7 个变更点接上：建库 / 改库 / 删库 / 老入库 / 流式入库 / 改条目 / 删条目，目录即时反映（路由不再指向已删库）。

### P1 · v3.50 新功能离线回归（新增 tests/v350_knowledge_memory_check.py，30/30）
v3.50 的知识路由 / 长期记忆召回 / 会话级知识缓存此前无任何测试覆盖。新增假取数离线回归：
- M（memory_recall）：词项打分、published 优先 + 置信度排序、领域/kind 过滤、零分剔除、异常降级、渲染（参数值不截断 / max_chars）。
- C（knowledge.catalog）：路由强弱项打分、resolve_library 宽容匹配、目录 TTL 缓存与 invalidate、render_catalog 正文段数标注与预算。
- K（loop._knowledge_cached）：命中复用、问句归一化、key 维度（库/limit/智能体配置库）、session=None 旁路、64 条上限。

### 工程 · Git 版本控制
`git init -b main`，强化 `.gitignore`（密钥 `.env*`、缓存、`data/`、`*.log`、`*.db`、临时探针 `_tmp_*` 等），核验 `.env`/日志/缓存均排除，182 个源码文件入库。

### 回归证据
`lint_gate` ruff 0 / pyright 0（门禁通过）、`agent_smoke` 111/111、`v350_knowledge_memory_check` 30/30、`migrations_check` 31/31、`event_schema_check` 15/15、`repo_knowledge_check` 通过、前端 import 校验通过、`v327_persist_diag` 三场景符合预期。

## v3.49 体验优化（2026-12-11）· 会话状态可见/断连不丢 + 整页防闪烁 + 对话预算放宽 + 沉淀落库服务端化

针对用户反馈的 4 个体验问题逐一修复：①会话历史可折叠、状态一眼可见、执行中切走再回来不丢；
②问答切会话 / 记忆 scope / 流程条步骤点击的整页闪烁；③任务未结束就「预算/轮次已用尽」自断；
④自动弹出的沉淀卡内容与会话无关、像假卡。

- **问题1 · 会话状态 + 断连不丢**：
  - 后端新增 `services/chat_runs.py` 进程内进行中登记（start/finish/is_running）；`/chat/sessions`
    增 `status` 字段（running=登记在跑；pending=最近可见 assistant 消息 `meta.stop_reason=='waiting_user'`；否则 done）。
  - **流与 HTTP 响应解耦**：`agent_mode.run` 把循环改到后台任务 `pump()`，事件经 `asyncio.Queue`
    喂 `consumer()`；删除 `is_disconnected → break`，客户端断连只取消消费者，pump 仍跑完并落库结论
    （外层 finally 恒 `chat_runs.finish`）。`chat.py` RAG 流式同构改 `threading.Thread + queue.Queue`。
    切走/刷新不再「任务自断、回来就没有了」。
  - 前端 `chat.js` 引入模块级 `_runs` 活动流 registry + `createView` 统一渲染/重挂：切回正在跑的会话
    自动回放缓冲事件续看；会话切换改 `go()` 软导航；侧栏加状态徽章（进行中/待确认/已结束）与
    ⟨/⟩ 折叠按钮（`pageState('chat-ui')` 持久化折叠态）。
- **问题2 · 整页防闪烁**：`core.render()` 不再先清空成「加载中…」，保留旧内容到新页 html 就绪一次性替换；
  流程条同页步骤改复用 `[data-tab]` 处理器切 tab（不整页重渲染），跨页才导航；`memory.js` scope/分类
  改局部重绘（`applyScope/applyTag` + `history.replaceState` 同步 URL），并把 11 处 `location.reload()`
  改 `rerender()` 软刷新。
- **问题3 · 预算放宽**：`agent/loop.py` 与 `agent_mode._CONFIG` 双处一致 `MAX_TURNS 24→120`、
  `DEFAULT_BUDGET_SECONDS 240→1800`，长任务（如导弹全流程网格）不再中途「预算/轮次已用尽」自断。
- **问题4 · 沉淀落库服务端化**：审批落库原由前端弹卡 5s 后 POST /approvals 驱动（切走即丢、易重复）。
  现 `capture_judge.judge` 判定成立即服务端 `approvals.create_pending + mark_card_pending`；前端
  `capturePrompt` 改纯提示并按 `state.chatSid` 过滤（非当前会话不弹），文案「已自动转入待审批」。
  展示与落库解耦，切走不丢审批、不重复入库。

回归证据：
- **py_compile**：loop / agent_mode / chat / capture_judge / chat_runs 五文件 EXIT=0。
- **lint 门禁**：ruff 0 / pyright 0（基线对比无新增）。
- **既有回归**：backend_smoke **25/25**、repo_approval_check **30/30**、repo_memory_check **19/19** 全过。
- **断连不丢（实测）**：agent 与 RAG 各「读首帧即断连」，结论仍分别于 3s / 8s 后落库；活动会话
  status running→done 徽章实测正确。
- **沉淀服务端落库（实测）**：`/chat/capture/judge` 判定成立即 pending 审批 +1、`capture_card.action='pending'`（探针自清理）。
- **前端（agent-browser 真实浏览器）**：chat/memory/defect/mesh 四页控制台错误空；会话软导航切换、
  侧栏折叠/展开且折叠态跨会话保持、记忆 scope/分类局部重绘（URL replaceState 同步）、流程条同页切 tab
  与跨页导航均正常无闪烁。

## v3.48 架构优化（2026-12-11）· defect_catalog 分类 taxonomy 单一权威源 + method_count 同源

缺陷目录的分类 taxonomy 原先散落 4 处各自硬编码，改名易多处漏改；且 `/defect/methods` 存在
items 与 counts 双源发散 bug。本次收敛到 `defect_catalog` 单一权威源（同 v3.45 llm_config 单源模式）。

- **分类 taxonomy 单源**：`defect_catalog` 新增唯一一份 `GROUPS`（code/全名/kind/color/sort），
  `CATEGORY_NAMES` 由 GROUPS 派生短名（去括号后缀，A-C 同全名）。`defect_store` 删除本地
  `CATEGORY_NAMES` 与 `_DEFAULT_GROUPS` 硬编码，改 `from .defect_catalog import CATEGORY_NAMES, GROUPS`
  并派生；`defect_definitions.GROUPS` 改由 `defect_catalog.GROUPS` 投影（code/name/kind）。
  三处重复定义消除，改名只需动 `defect_catalog` 一处。
- **method_count 同源**：`defect_catalog.method_count()` 原读静态 `TYPES`，而 `catalog()` 读 DB（可编辑）
  → `/defect/methods` 的 `items`（DB）与 `counts`（静态）在用户编辑目录后发散。现 method_count() 改从
  `catalog()` 同源计算，items/counts 始终一致。默认态 DB==TYPES，计数不变。
- **范围说明**：`TYPES`/`BY_KEY` 仍为 DB 种子与 fallback（defect_ops 数十处直接索引静态 TYPES 构建
  「11 内置模型」识别宇宙，全量 DB 化属另一项更大行为变更，不在本次安全机械重构范围）。

回归证据（语义零变化）：
- **py_compile**：defect_catalog / defect_store / defect_definitions 三文件语法全过。
- **进程内单源断言**：`defect_store.CATEGORY_NAMES is defect_catalog.CATEGORY_NAMES`（同一对象）；`_DEFAULT_GROUPS` / `defect_definitions.GROUPS` 派生值与原硬编码逐项相等；method_count() DB 同源 == {11,36,13,33}。
- **API 逐项一致**：重启后端加载新代码，`/defect/methods` counts{11,36,13,33}/items 11、`/defect/definitions` summary{18,16,2,15,3,13}/groups 全名（D=保留型特征（物理重要））/items group_name 短名（D=保留型特征）/category_name 与基线**逐项相等 True**。
- **既有回归**：`defect_smoke.py` **29/29 PASS**（catalog/definitions/train/versions/corrections 全过）。
- **前端**：defect 页 reload 页面错误空，5 页签（ident/fix/review/train/catalog），catalog 页签渲染 11 类与计数正常，交互后累积错误空。

## v3.47 架构优化（2026-12-11）· mesh.js 抽分部件 part 簇（mesh-parts makeParts 工厂）

网格生成页 `mesh.js`（1678 行 / 120KB 单页 `{html, mount}`）抽出最大的「分部件 part 簇」。
v3.42 已抽模块级常量/助手到 `mesh-common.js`，但 mount 闭包因强连通未拆。本次测绘确认 part 簇
（26 函数 + reloadPart，~607 行）虽与共享助手交织，但依赖**单向**（part → renderLoopbar/renderBadges，
反向无调用）→ 可用 makeCatalog 同款工厂模式安全抽出。

- **新增 `mesh-parts.js`（634 行）**：`makeParts(ctx)` 工厂含 part 簇全部函数（模型/数模勾选、批量识别、
  人工判定、GridStar 标注回流、增量训练、训练轮询、版本管理、识别设置/详情/训练/目录弹窗）。
  **ctx 22 项属性名与原 mount/页面闭包变量同名 → 簇内函数体逐字搬移零改动**；`D` 为本体引用
  （part/train/trainTarget/verFocus/sandbox/corrections 原地写）；core/ui/mesh-common 直接 import。
  返回 9 个被尾部接线/SSE/初始渲染调用的方法（renderPart/reloadPart/runBatch/openDirPicker/
  openSettings/openIdentDetail/openTrain/runPartIncremental/startTrain）。
- **`mesh.js` 降为编排器（1085 行）**：保留共享助手（$/$$/setHTML/setText/switchTab/reloadTask/
  renderLoopbar/renderBadges）+ 派生助手 + 任务/进度/产物/模型/向导簇 + 尾部接线（11 处改 `parts.X`）。
  机械抽取（边界断言防行号漂移）保证逐字搬移。

回归证据（语义零变化，agent-browser 真实浏览器，硬重载 `location.reload` 排除 hash 导航残留态）：
- **node --check**：mesh.js / mesh-parts.js 语法全过；编排器 part 引用全为 `parts.X`，零裸残留。
- **模块加载**：重载 mesh 页页面错误空（无未解析引用）。
- **结构一致**：5 页签 / modelBlocks 4 / fileChecks 5 / run·train·settings·loopbar 按钮全在（==基线）。
- **快照逐字一致**：滤 agent-browser 内部 ref 编号后实质差异 **0 行**（基线 362 == 拆后 362）。
- **截图像素级一致**：diff screenshot **0% 差异**（0 / 709640 像素不同）。
- **功能烟测**：4 弹窗方法（openSettings/openTrain/openIdentDetail/openDirPicker）全 ✓；模型勾选触发跨簇 renderLoopbar 共享回调 ✓；页签 status↔part 切换 renderPart ✓；密集交互后累积错误空。

## v3.46 架构优化（2026-12-11）· tools.js 按域拆分（tools-common + 6 域工厂）

前端工具与服务页 `tools.js`（889 行 / 88KB 单页 `{html, mount}`）按业务域拆分，沿用既有
`<page>-common.js` + `makeX(ctx)` 工厂约定（同 defect-catalog / kb-* 模式）。测绘确认：卡片渲染器/
常量/助手全是零闭包纯函数；mount 内 handler 按域大致分组但交错，共享闭包态 + 跨域助手
（`newDialog`/`guardEntry`/`capProbe`/`cardClickHandler`）。

- **新增 `tools-common.js`（222 行）**：零闭包模块级常量/助手/卡片渲染器（`SVC_META`/`availHTML`/
  `tabs`/`groupHead`/`cardBox` + `clientCard`/`mcpCard`/`skillCard`/`agentCard`/`toolCard`/`providerCard`/
  `modelCard` + `ENTRY_IDS`/`EDIT_ATTR`），直接 export（同 defect-common.js）。
- **新增 6 域工厂**：`tools-clients.js`(70) / `tools-services.js`(52) / `tools-skills.js`(79) /
  `tools-llm.js`(99) / `tools-agents.js`(90) / `tools-platform.js`(68)，各 `makeX(ctx)` 接线本域 handler。
  **ctx 属性名与原 mount 闭包变量同名 → handler 体逐字搬移零改动**；各工厂自由变量全被 ctx 覆盖（已逐一核验）。
- **`tools.js` 降为编排器（265 行）**：取数 + 页面 HTML + 跨域助手（capProbe/guardEntry/newDialog/
  applyGates/cardClickHandler）+ 调用 6 工厂。机械抽取（边界断言防行号漂移）保证逐字搬移。

回归证据（语义零变化，agent-browser 真实浏览器）：
- **node --check**：8 文件语法全过。
- **模块加载**：重载 tools 页页面错误空（无导入/导出缺失）。
- **结构一致**：页签计数 MCP服务6/客户端8/Skill5/大模型8/智能体12 与基线完全一致；52 卡片 / 9 入口按钮 / 63 按钮（==基线）；快照文本逐字一致（仅 agent-browser 内部 ref 编号递增）。
- **功能烟测**：6 域 handler 弹框全 ✓（mc-edit/ms-new/sk-new/ag-new/lp-new/nt-new）+ 编排器 capProbe/页签切换/整卡可点 cardClickHandler 全 ✓；密集交互后累积错误空。

## v3.45 架构优化（2026-12-11）· 统一双 LLM 客户端共享权威（llm_config 单源）

消除「改鉴权/URL 要改两处」痛点。同步客户端 `llm.py`（高扇入 7 文件）与异步 function-calling
客户端 `agent/llm_stream.py`（仅 loop.py 调用）并存，配置/鉴权/URL/模型归一逻辑此前分散。
测绘确认 `llm_config` 已是 `resolve`+`auth_headers` 权威（llm/embed/rerank/discover 共用），
但 llm_stream 绕开 auth_headers 手搓 Bearer 头、自带 `_build_url`/`_clean_model`。两客户端
sync/async 与能力根本不同（前者无重试、支持 anthropic；后者带 function-calling+指数退避重试），
故**不合并函数**，而是把共享关注点收敛到 llm_config 单一权威。

- **`llm_config.py`** 新增 `build_chat_url`（智能拼接 openai-chat 端点，兼容完整端点/带 v1/裸主机）
  + `clean_model`（白名单剥离 provider/ 前缀，避免误切 vLLM 路径式模型名），自 llm_stream 逐字迁入。
- **`llm_stream.py`** 删本地 `_CHAT_PATH`/`_build_url`/`_clean_model`（34 行）与手搓鉴权头，改用
  `llm_config.auth_headers`（固定 openai-chat 保 Bearer 语义，Accept 先置保 extra_headers 覆盖顺序）
  + `build_chat_url` + `clean_model`。**签名/显式参 FakeLLM 路径/.env 兜底/重试/事件 schema 全保留**
  → 唯一调用方 `agent/loop.py` 零改动。
- **`llm.py`** 两处 openai-chat URL 改用 `build_chat_url`（对含 /v1 的现存 provider 产出完全一致）。

回归证据（语义零变化）：
- **纯函数等价**：build_chat_url/clean_model 与旧实现逐输入等价；llm.py 旧裸拼接对含 /v1 配置等价。
- **鉴权头等价**：新 auth_headers 构造与旧手搓头 12 组合逐一对齐（含 extra_headers 覆盖 Accept/Authorization）。
- **mock SSE 端到端**：stream_chat 显式参路径真实跑通，text/tool_call 按 index 聚合/usage/done 全对，请求路径 `/v1/chat/completions`、Bearer、Accept/Content-Type 正确。
- **重启后端 live 烟测**：`/llm/status` models=25、`/llm/status?test=true` 真实 `llm.chat` 返回「连通成功」。
- 门禁：py_compile 0、lint **ruff 0 / pyright 0**、health ok、助手零残留。

## v3.44 架构优化（2026-12-11）· mesh_ops.py 按业务域拆分（defect_ops + parts_ops + mesh_common）

后端最大上帝文件 `mesh_ops.py`（1719 行 / 48 端点）按业务域拆分。测绘确认耦合极干净：
defect 域（02A 脏几何缺陷，29 端点）与 parts 域（分部件识别，19 端点）**跨域零调用**，
唯一共享常量 `DEMO_DIR`；mesh_ops **零代码扇入**（仅 main.py 注册其 router，repo 注释为历史记述）。

- **新增 `mesh_common.py`（5 行）**：共享 `DEMO_DIR`（中性模块，避免 defect↔parts 循环 import）。
- **新增 `defect_ops.py`（924 行）**：defect 域 + `_session`/`_patch`/`_resolve_files` + `DEMO_PROFILE`，own router。
- **新增 `parts_ops.py`（808 行）**：parts 域 + 助手（`_seg_model`/`_parts_batch_session`/`_save_batch` 等）+ 常量，own router。
- 机械逐字搬移（边界断言防行号漂移）；完整 import 头先复制，再由 ruff F401 精确剔除各域未用 import（8 处）。
- `main.py` 同位（graph 与 geometry 之间）注册 `defect_ops.router` + `parts_ops.router`，路由顺序不变；删 `mesh_ops.py`。

回归证据：
- **路由快照比对**：新两 router 合并 48 路由与原始集合相等（defect 29 + parts 19，零丢失/重复）。
- **`app.openapi()` 强制解析**：全应用 230 路径含原始 48 路径全在（此 FastAPI 版本 `include_router` 用 `_IncludedRouter` 懒加载，故 `app.routes` 表观 28 属正常）。
- **重启后端加载新代码**：11 个 defect/parts GET 端点全 200 + 真实数据（state/methods/definitions/groups/models/routes/domains/batch/state/samples/corrections）。
- 门禁：py_compile 0、lint **ruff 0 / pyright 0**、health ok。

## v3.43 架构优化（2026-12-11）· defect.js catalog 簇拆分（makeCatalog 工厂）

为后续修改扩展方便，把 defect.js mount 闭包内的「缺陷分类页签」簇抽至独立模块。
测绘发现耦合比 v3.42 评估的更干净：唯一外部入口是 `renderAll → renderCatalog`；
`GROUPS`/`catGroup` 两个可变态仅 catalog 簇消费（L1332/1358 用的是 `DEFS_SUM.groups`，
非同一变量）；`DEFS`/`CAT` 是共享 const 数组，`refreshCatalog` 原地 mutate。

- **新增 `frontend/assets/js/pages/defect-catalog.js`（236 行）**：`makeCatalog({ DEFS, CAT, initialGroups, $ })`
  工厂，内部持有 `let GROUPS`/`let catGroup`，含 renderCatalog/refreshCatalog/openGroupEdit/
  openDefEdit/openTypeEdit（逐字搬移 + 4 空格脱缩进），core/ui 函数直接 import，
  返回 `{ renderCatalog, refreshCatalog }`。
- **`defect.js` 1776 → 1560 行**：删 L41 `let GROUPS`（移入工厂，初始值 `defsD.groups` 经 ctx 传入）、
  删 catalog 簇 L1488-1707（220 行），mount 内接线 `const catalog = makeCatalog({ DEFS, CAT, initialGroups: defsD.groups, $ }); const renderCatalog = catalog.renderCatalog;`，
  renderAll 仍逐字调 renderCatalog。机械抽取脚本带边界断言防行号漂移。

回归证据（agent-browser 真实 DOM，零控制台错误）：catalog 渲染 5 分类标签 / 6 卡片 /
执行层 5 行 / 四增改按钮齐全；三弹窗 edit 路径标题与表单正确（分类「水密性缺陷」、
定义「容差不贴合缝隙」映射 12 选项、类型「孔洞/缝隙」分类 3 选项），均无 `[object Object]`
（v3.41 修复保持）；类型弹窗「添加方法」5→6 行动态接线有效；新增分类 isNew 路径含编码字段、
「创建」标签；分类 tab 切换 A→B 重渲染（catGroup 可变态接线有效）+ 执行层按分类过滤 3 行；
切 ident 页签 renderAll 枢纽整体渲染（badge「99 处 / 11 类」）。
门禁终跑：node --check 2/2、import 校验 27 模块/74 import/436 符号 ✓、lint ruff 0 / pyright 0、health ok。

## v3.42 工程优化 + 缺陷修复（2026-12-11）· backlog 批量清偿（校验器误报 / upsert_parts 列错位 / mesh.js 拆分）

一次性清偿 backlog 中可安全自主完成的三项，并核实/评估其余两项。

### 1. check_frontend_imports 注释误报清零（工具修复）
`tools/check_frontend_imports.mjs` 用正则扫原始源码，把头部**块注释里的示例 import 文案**
误当真实 import：flow-pipeline.js 注释 L10「不 import 任何页面模块」+L11 `{feed, replay, …}`
被惰性正则一路匹配到真实 `from './core.js'`（L39），taxonomy.js 同理（注释 L10/L14 → 真实 L19），
共 9 个误报。修复：新增 `stripComments()` 状态机，解析前剥离块/行注释，**保留换行维持行号**，
尊重字符串/模板字面量（避免误删 `'http://x'` 内的 `//`）。在 `read()` 单点接入，exportsOf/
importsOf/重复检测全部受益。验证：`node --check` 通过；校验器 **✓ 全部通过**（26 模块/71 import/
423 符号，9 误报清零，真实 import 仍正常校验）。

### 2. upsert_parts 列错位修复（数据完整性 bug，v3.31 起留档「待拍板」）
`backend/app/repo/mesh_repo.py` `upsert_parts` 原 `VALUES(1,?,?,?,?,0,?,?,?,?)` 与列名错位：
judge←raw_count(int)、raw_count←degraded、degraded←note(文本)、note←时间戳。**真实功能损坏**：
`parts_confirm` 检查 `judge != 'ok'`，judge 收到 int 后恒真 → 分部件确认闸门永久阻塞。
修复：`VALUES(1,?,?,?,'',0,?,?,?,?)`，judge='' / confirmed=0 作字面量（与 ON CONFLICT 子句一致），
参数 7 个 `(model_path, domain, parts_json, raw_count, degraded, note, now())` 各归其位。
取证（内存 SQLite，不碰活数据）：用 ast 从源码提取**真实 SQL 与参数顺序**建表执行——INSERT 九列
全断言通过、ON CONFLICT 更新路径正确复位 judge/confirmed、`set_part_judge('ok')` 后闸门放行；
旧 bug 对照确证错位（judge='7'、degraded='测试备注'）。`py_compile` 通过、lint 0。

### 3. mesh.js 安全层机械拆分（1737 → 1679 行 + mesh-common.js 69 行）
沿用 v3.40 defect 三层搬移口径。mesh.js 同为巨型 mount 闭包（L86+ 约 1651 行强连通，本轮不动），
仅搬 mount 外**模块级常量/助手 L27-84**（STAGES/STAGE_KEYS/stageIdx/STRATEGY/FARFIELD/DOMAIN_COLOR/
dc/domStyle/DEMO_DIR/GEO_CHOICES/fmtSize/num/chip/nowHM/stChip，零闭包、仅依赖 core.esc）→
`mesh-common.js`（逐字块 + 末尾 export 列表）。机械脚本含逐字断言 + mount-only 泄漏检查
（块内外部调用仅 esc）+ 无再赋值核查。验证：`node --check` 2/2；import 校验全过；删备份前独立
逐字终验（common 含原块、mesh 含原 mount tail、头部==原 L1-25+import）；浏览器烟测——5 页签渲染、
71 个 status-chip（stChip 生效）、progress 时间轴含「CAD 导入/质量与 CGNS」（STAGES 生效）、
part 面板 12 个 --kc 色变量 + 4 个 pt-dom 领域块（DOMAIN_COLOR/dc/domStyle 生效）、
向导 GEO_CHOICES 三数模选项全渲染（临时解除门禁禁用验渲染，未提交）；全程零 console 错误。

### 4. taxonomy picker 口径——核实已 reconciled（无需改动）
v3.37 留档「taxonomy_smoke BASE 指 8000、picker 期望集 {domain,part,stage,aircraft,missile} 与库漂移」。
**核实当前代码已修复**：`tools/taxonomy_smoke.py` BASE=8010、picker 检查改为动态新建维度
（any facet_id==fid）+ entity_types≥9；`tests/recognition_smoke.py` B=8010；硬编码 stale 期望集
全库已不存在。只读查本地 8010 `/taxonomy/picker`：facets=[domain,discipline,nature,object,model,
f-8d439a349305(残留回归维)]、entity_types=9，动态检查可通过。结论：口径已对齐本地权威后端，无需改动。

### 5. 评估留档（非安全自主项，附 concrete 计划，未蛮干）
- **defect.js mount 闭包拆分**：取证确认为强连通——`renderAll`(L1704) 枢纽调 ~22 渲染函数（含
  renderCatalog L1709），`let GROUPS`(L41)/`let catGroup`(L1489) 均在 refreshCatalog(L1581-1582)
  **写回**，`$/$$`(L104-105) 为 mount 局部。catalog 簇（renderCatalog+refreshCatalog+三编辑弹窗
  约 210 行）抽取需 `makeCatalog(ctx)` 工厂 + **双 let 写回 setter** + renderCatalog **延迟绑定**进
  renderAll + $/$$/paginate 等经 ctx 或 import 接线——属语义重构（非机械逐字搬移），回归风险高，
  且三弹窗刚于 v3.41 修复，不宜再冒险重构。留待专轮谨慎实施 + 全量 catalog 交互验证。
- **WSL 8000 部署恢复**：8000 为 Windows portproxy→172.25.44.148:8000(WSL2)。WSL 发行版
  （Ubuntu2204 默认/docker-desktop/Ubuntu-22.04）均 Stopped。恢复需启 WSL 内后端服务 + 重配
  portproxy 目标 IP（WSL2 重启 IP 漂移，netsh interface portproxy 需管理员）——网络/服务环境手术，
  非安全自主代码任务，留待人工恢复（本地权威后端 8010 不受影响，前端/测试均已指 8010）。

门禁终跑：`node --check` mesh.js/mesh-common.js 2/2；`check_frontend_imports.mjs` ✓ 全部通过；
`mesh_repo.py` py_compile 通过；后端 health ok；mesh.js/mesh-common.js 静态 200；临时文件全清理。

## v3.41 缺陷修复（2026-12-11）· catalog 三个编辑弹窗复活（modal API 不匹配存量 bug）

清偿 v3.40 拆分时确证的存量 bug：缺陷分类页签的 `openGroupEdit`/`openDefEdit`/`openTypeEdit`
三个编辑弹窗**完全损坏**——打开即渲染 `[object Object]`，`openTypeEdit` 另抛
`Cannot set properties of null (setting 'onclick')`。v3.40 已用受控对照（还原原文触发同操作
报相同错误）确证非拆分回归，本轮修复。

根因（双重）：
1. 三弹窗用对象式 `modal({title,width,body,actions:[{label,onClick}]})` 调用，而 core 的
   `modal(html,{wide})` 只收 **HTML 字符串**、返回 `{el,close}`，不处理对象 → `innerHTML`
   塞进 `[object Object]`，`actions` 的 onClick 永不接线。
2. 弹窗内元素用 `$()`（= `root.querySelector`）查询，但弹窗挂在全局 `#modals`（页面 root 外）
   → 即便渲染出来也取不到，`$('#te-madd').onclick` 必 null 抛错。

修复（对齐 `openSettings`/`confirmBox` 既有范式）：三弹窗改字符串式
`modal(\`<h3>…</h3>…表单…<div class="pf-actions"><button data-x>取消</button><button primary id>保存/创建</button></div>\`)`，
`const el=m.el` 后用 `el.querySelector` 接线取消/保存按钮与「添加/删除方法」，末尾 `applyGates(el)`。
**表单字段、校验、post/patch 端点与 body 构造逻辑逐字保留**，仅 `$(`→`el.querySelector(`、
动态标题补 `esc()` 防注入。宽度用 core 默认 760px（原对象式 width 参数 core 不支持）。

验证闭环（全过）：
- `node --check`；`tools/check_frontend_imports.mjs` defect.js 零问题（9 个存量误报仍在
  flow-pipeline.js/taxonomy.js 注释）；lint 0；无残留 `modal({` 对象式调用。
- agent-browser 浏览器烟测（catalog 页签）：三弹窗编辑/新增两态全过——
  openTypeEdit 编辑「孔洞/缝隙」字段回显+5 方法行、添加方法 6→删除回 5、方法值正确（3 默认+2 非默认）、
  **原值保存一次**验完整 patch 链路（「已保存」toast+弹窗关闭+refreshCatalog）；
  openDefEdit 编辑「容差不贴合缝隙」9 字段齐全+分类 5 选项/映射 12 选项；
  openGroupEdit 编辑「水密性缺陷」（无 ge-code/保存）与新增（有 ge-code/创建）两态；
  新增类型（创建/0 方法行）、新增定义（创建）；全程 console 零错误。
  唯一写操作：类型原值保存一次（字段未改，仅验 patch 链路），其余均验证后取消。

遗留 backlog（未动）：defect.js mount 闭包拆分（强连通+GROUPS 写回，需延迟绑定/ctx 工厂）；
mesh.js 拆分；`upsert_parts` 列错位（待拍板）；WSL 部署恢复 + taxonomy picker 口径核对（见 v3.37）；
check_frontend_imports 注释误报（flow-pipeline.js/taxonomy.js）。

## v3.40 工程优化（2026-12-10）· 前端上帝文件拆分第二波：defect.js 三层安全搬移（2105 → 1771 行 + 3 子模块）

backlog「前端上帝文件拆分」第二项 defect.js。与 knowledge.js 不同，defect.js 是**单一巨型
mount 闭包**：`renderAll` 作枢纽调用全部 ~22 个渲染函数、动作函数又回叫 `renderAll`（强连通），
且 `let GROUPS` 在 mount 内被再赋值（refreshCatalog）——跨模块拆 mount 函数需延迟绑定/写回，
风险高。故本轮**只搬三层无写回风险的部分，mount 闭包逐字不动**：

| 模块 | 行数 | 内容 | 搬移方式 |
|---|---|---|---|
| defect-common.js | 46 | 模块级常量/助手（EXPORT_DIR/ANNO_DIR/THUMBS/thumb/KIND_COLOR/kc/kindStyle/fmtSize/cleanName） | 纯模块级，零闭包，加 export 原样搬出 |
| defect-derived.js | 52 | 派生计算助手（visible/judgeOf/defaultPlan/fileClean 等 24 个，含 normalizePlan IIFE） | `makeDerived(ctx)` 工厂包逐字块，闭包态全 const 经 ctx 传入 |
| defect-html.js | 263 | HTML 骨架模板（五页签面板） | `pageHTML(ctx)` 工厂包逐字模板，core/ui 直接 import |
| defect.js（壳+mount） | 1771 | 外层状态 + mount 闭包（渲染/动作/绑定/SSE） | 逐字保留 |

沿用 v3.39 机械搬移口径：临时脚本按行号搬移＋逐字断言＋自由变量检查（程序化生成
destructure/return 列表杜绝手误）。**模板字符串内空白逐字保留**。泄漏检查须按调用语法
`name(` 判定 mount-only 名字，避免 `class="chip"`/`id="df-*-chip"` 类名串误报。

验证闭环（全过）：
- `node --check` 4/4；`tools/check_frontend_imports.mjs` 本轮 4 文件零问题（9 个存量误报仍在
  flow-pipeline.js/taxonomy.js 注释）。删备份前只读终验：4/4 文件与机械搬移输出**逐字节一致**。
- agent-browser 浏览器烟测：五页签面板全渲染（ident/fix/review/train/catalog 内容充实）、
  徽标「99 处/11 类」「已选 47 方法」（派生助手生效）、catTotal「18 项」（pageHTML 工厂生效）、
  明细证据弹窗（11 类筛选+方法勾选+默认标记+分页+标注工具入口，翻页/筛选零错误）、
  catalog 动态分组（水密性6/干涉6/尺度3/保留2/简化1，GROUPS mount 闭包完整）+分组切换重绘
  （catGroup let）；全新会话可用链路零 console 错误。

**发现存量 bug（非本轮引入，留档 backlog，按零功能变更口径本轮不修）**：catalog 三个编辑弹窗
`openTypeEdit`/`openDefEdit`/`openGroupEdit` 用对象式 `modal({title,body,actions})` 调用，
而 core 的 `modal(html,{wide})` 收 HTML 字符串 → 渲染成 `[object Object]`；且 `$('#te-madd')`
用 `root.querySelector` 查弹窗元素，但弹窗挂在全局 `#modals`（root 外）→ null.onclick 抛错。
**受控对照确证**：临时还原原文 defect.js 触发同操作，在原文 L2028（=拆分后 L1693，同一代码）
报完全相同错误 → 行为等价、非回归。修复需统一 modal API + 改用 `m.el.querySelector`，另轮处理。

遗留 backlog（未动）：defect.js mount 闭包拆分（强连通+GROUPS 写回，需延迟绑定/ctx 工厂）；
mesh.js 拆分；catalog 编辑弹窗 modal API 修复；`upsert_parts` 列错位（待拍板）；
WSL 部署恢复 + taxonomy picker 口径核对（见 v3.37）；check_frontend_imports 注释误报。

## v3.39 工程优化（2026-12-10）· 前端上帝文件拆分第一波：knowledge.js（1067 → 291 行 + 5 子模块）

backlog「前端上帝文件拆分」首轮，选 knowledge.js 开刀（函数本就在模块级、已有
kb-facets/kb-graph 拆分先例）；defect.js/mesh.js 的巨型 mount 闭包留待后续轮。
**行为等价、零功能变更**：搬移块逐字来自原文，仅注入 import/export 与模块头注释。

| 模块 | 行数 | 内容 |
|---|---|---|
| knowledge.js（壳） | 291 | 页签/库卡片/筛选/分页/待审卡片与审批绑定/loadVec/事件接线 |
| kb-libdetail.js | 179 | 库详情弹窗（条目/上传/问答）、六步上传进度、条目表 |
| kb-graph-ops.js | 296 | 图谱加载/查询高亮/实体表/GraphRAG、新建实体/关系/上传/抽取四弹窗 |
| kb-schema.js | 177 | Schema 类型表/编辑弹窗/影响统计/实例表/JSON 源码弹窗 |
| kb-newlib.js | 162 | 新建知识库弹窗（向量化/大模型直读双模式） |
| kb-common.js | 12 | scopeChip/closeSame 共享小助手 |

子模块不反依赖页面；跨模块协同走 core 的 `pageState`/事件总线
（如上传完成派发 `kb-lib-stats-changed`，页面用自己的 paintLibs 重绘）。

**关键教训（自引入错误，留档防再犯）**：首轮尝试凭 read_file 记忆手工转录重写，
结果多处失真（loadVec 臆造参数、schema-json 弹窗内容错、schemaTypeDialog 参数序错、
tabs 误为 const、newLibDialog 误加参等）——read_file 结果被上下文压缩清除后，
凭记忆转录严重不可靠。**修复**：弃手工转录，改临时脚本按原文行号机械搬移
（备份原文件为唯一可信源）＋逐字断言（每个搬移块必须原样出现在目标文件）
＋自由变量静态检查（原模块级名字被引用必须已声明/导入，3 个注释/类名串误报加白名单）。
模板字符串内空白是 DOM 的一部分，**不可重排缩进**（openSchemaJSON 函数体保留原 6 空格缩进）。

验证闭环（全过）：
- `node --check` 6/6；`tools/check_frontend_imports.mjs` 本轮 6 文件零问题
  （存量 9 个误报全在 flow-pipeline.js/taxonomy.js 的文档注释，正则把注释里的
  `{feed,...}`/`{selected,...}` 当 import，非本轮引入、不在本轮范围）。
- 删备份前只读终验：临时目录重放搬移逻辑，6/6 文件与机械搬移输出**逐字节一致**。
- agent-browser 浏览器烟测（u-admin）：五页签全过——分类体系（mountFacets 全工作台）、
  知识库（14 库分页/筛选 f_domain=missile→6/14/深链 `?lib=` 直开详情）、
  知识图谱（20 节点 6 关系、查询高亮+节点详情、GraphRAG 双路+合并上下文、四弹窗全开）、
  Schema（20 类型行、编辑保存→版本+1→影响统计「1 份资料需增量重抽」、JSON 源码弹窗完整）、
  待审（6 卡×35 页、规则/编辑弹窗）；库详情三页签+仅检索 RRF 5 命中、
  新建库双模式切换、分类打标回显、删除确认框（取消）；全程 console 零错误。
  烟测唯一写操作：Schema 原值保存一次（v2→v3，仅元数据，为验 schemaImpact 链路），
  其余写路径均开弹窗验证后取消。临时脚本/备份跑完即删。

遗留 backlog（未动）：defect.js/mesh.js 拆分（巨型 mount 闭包，需 ctx 工厂）；
`upsert_parts` 列错位修复（待拍板）；WSL 侧部署恢复 + taxonomy picker 期望口径核对（见 v3.37）；
check_frontend_imports 注释误报（flow-pipeline.js/taxonomy.js，可考虑让校验器跳过块注释）。

## v3.38 工程优化（2026-12-10）· pyright 存量清偿第二波：backend 清零（47 → 0，全库 pyright 0）

本轮清偿 backend 全部 47 个 pyright 指纹（原始诊断 119 条），**行为等价、零功能变更**。
盘点后确认 47 指纹全属 Optional/边界类型问题，原计划的「dict 接口 Pydantic 重构」不需要。

1. **Optional 收窄**（主力手法，运行时行为不变）：
   - `assert x is not None`（守卫后逻辑必非空处：mesh_ops 会话、flow_repo id=1 行、
     knowledge_repo lastrowid、vector_store `_client`、milvus_proxy stdout/stdin、
     train/services_mgr、agent loop planner/leaf 等）；defect_store 新增 `_must()` 助手包裹 6 处 getter。
   - COUNT/COALESCE 查询统一项目既有约定 `(one(...) or {"c": 0})["c"]`
     （monitor/tasks/events/seed/knowledge_repo/model_repo/graph）。
   - walrus 单次求值使三元/isinstance 收窄生效（knowledge chunk_overlap、graph payload）；
     `or ""`/`or 0` 兜底（knowledge domain、users cookie、vector_store hit id、mesh_engine farfield）。
   - 闭包收窄限制：循环变量在嵌套函数内不被 pyright 收窄 → assert 移入闭包首行
     （loop `_runner`，配 `# noqa: B023` 留档，ruff 误报口径同 v3.36）。
2. **诚实放宽签名**：`model_repo.label_sample(sid: str | None)`、
   `tool_repo.get_mcp_service(sid: str | None)`（调用方本就传 None）。
3. **边界 cast**（保持运行时完全不变）：graph `cast(str, doc_id)`、
   mesh_engine `cast(dict, _safe_json(payload))`、main `cast(ExceptionHandler, api_error_handler)`。
4. **9 个端点改 keyword-only `*, request: Request`**（approvals 列表、kb auto-tag、
   knowledge entries/demote、memory params/promote、tasks retry/rerun、tools enable）：
   原写法 `request: Request = None` 是类型谎言，清偿时踩了两个坑，留档防再犯：
   - 坑 1：直接去掉 `= None` → 无默认参数跟在默认参数后，**语法错误**模块导入失败；
     一度误改为 `Request | None = None` 并放宽 `current_user` 接受 Optional。
   - 坑 2：**FastAPI 只识别精确 `Request` 注解**，`Request | None` 被当 Pydantic 字段 →
     `FastAPIError: Invalid args for response field` 启动失败。
   - 最终解：keyword-only `*, request: Request`（既保精确注解又规避参数顺序约束），
     `current_user` 还原精确 `Request` 签名。重启 0.5s 就绪。

门禁基线收紧至 **ruff 0 / pyright 0**（全库清零，此后任何新增违规即拦）。
回归证据（串行，全过）：7 个 repo_*_check（30+23+19+41+21+46+28）、
event_schema 15/15、agent_smoke 111/111、recognition 76/76、v327_probe 31/31；
本地 8010：backend_smoke 26/26、capability 39/39、kb_facet 34/34、
mesh_smoke 38/38（含 retry/rerun 端点）、defect_smoke 29/29——合计 607 断言 0 失败。
冒烟未覆盖的 6 个改签名端点另以临时探针验证 21/21（approvals 列表、memory params、
各库 entries、auto-tag 空/无 body、demote/promote NOT_FOUND 形状；happy path 由
repo_approval_check 服务层覆盖），探针跑完即删。门禁终跑 exit 0。

遗留 backlog（未动）：前端上帝文件拆分（defect.js/mesh.js/knowledge.js）；
`upsert_parts` 列错位修复（待拍板）；WSL 侧部署恢复 + taxonomy picker 期望口径核对（见 v3.37）。

## v3.37 工程优化（2026-12-10）· pyright 存量清偿第一波：tests/tools 区清零（92 → 47）

本轮**只改测试/工具脚本，生产代码零改动**。pyright 92 指纹中 45 个集中在
tests/tools（回归脚本对 `db.one()`/repo getter 的 `dict|None` 返回值直接下标、
`check(detail=str)` 收 dict/int、推导式 union 推断连锁误报等），属脚本口径噪声，
先行清偿；backend 47 指纹（Optional 守卫 + dict 接口 Pydantic）留待后续批次。

1. **统一 `must()` 断言助手**（7 个 repo_*_check + agent_smoke）：行/对象必须存在，
   缺失即 `assert` 显式失败——与原 `TypeError/AttributeError` 崩溃等价（回归脚本
   缺行即失败），但信息可读且 pyright 可见收窄。变量用 `assert x is not None`，
   内联表达式用 `must(...)` 包裹。
2. **recognition_smoke**：`req(...) -> dict[str, Any]` 返回标注消除 union 推断
   连锁误报；`check(detail: object)` 放宽（本就 `str()` 化输出）。17 指纹一次清。
3. **agent_smoke**：`main() -> int`（实际返回退出码）；`FakeReq` 测试替身
   `cast(Request, ...)`；planner/checkpoint 的 Optional 经 must/assert 收窄。
4. **taxonomy_smoke**：`tag_a/tag_b` 创建后 assert；清理段 `str|None` 拼接改 f-string
   （if 守卫保证非 None，行为等价）。
5. **event_schema_check**：`turn` 是 `ToolCallEvent` 声明字段（非 extra），改用
   `isinstance(tc_ev, ToolCallEvent)` 收窄——顺带锁定分派类型，比原 `.turn` 更强。
6. **v327/v328 探针**：cleanup 过滤 None 会话；walrus 复用过滤值（少一次重复求值）。

门禁基线收紧至 **ruff 0 / pyright 47**（本轮零新增）。
回归证据（串行）：7 个 repo_*_check 全过、event_schema_check 全过、
recognition_smoke 76/76、agent_smoke 111/111、v327_probe 31/31；
本地后端（8010）backend_smoke 26/26、capability 39/39、kb_facet 34/34、
mesh_smoke 38/38、defect_smoke 29/29；门禁终跑 exit 0。

**环境发现（非本轮改动引入）**：
- 端口 8000 实为 Windows portproxy（svchost/iphlpsvc）→ 172.25.44.148:8000（WSL2）。
  本轮 WSL 发行版全部 Stopped，8000 链路 TCP 超时。recognition/taxonomy_smoke 的
  BASE 指向 8000（WSL 侧部署），本地权威后端在 8010（见「启动」节）。
- taxonomy_smoke「picker 一次返回全部 5 维度」FAIL：期望集 {domain,part,stage,
  aircraft,missile} 与目标库实际维度集漂移（本地 8010 库为 discipline/domain/
  model/nature/object + 残留回归维度），属存量测试期望与库状态不一致，待 WSL
  恢复后核对口径，非本轮编辑引入。
- v328_subpipe_probe 默认指向 8013 专用实例（未启动），非标准回归项。

## v3.36 工程优化（2026-12-10）· ruff 存量清零（43 → 0，全库 All checks passed）

1. **B904 ×29 全部清偿**（raise 补异常链，HTTP 响应与错误码一行不变）：
   - 服务/LLM/MCP 失败路保留根因 `from exc`（llm×4、llm_config、mcp_bridge、
     services_mgr、ingest、milvus_proxy 管道断裂、tools AI 帮写×2、
     mesh_ops ValueError×9、graph ValueError×4）——排障时 traceback 可见原始异常。
   - 纯输入校验/防护路 `from None`（agent_mode 类型强转、knowledge 整数解析、
     tools 路径越界防护、llm 响应格式、milvus 就绪/调用超时×2）——原始异常
     为噪声，用户面消息已自含诊断。
2. **活跃编辑区 ×9 清偿**（mesh_ops/tools/taxonomy/graph，编辑已稳定）：
   mesh_ops identify/parts_identify 保留 `current_user(request)` 鉴权调用仅去
   未用赋值、未用循环序号 j、尾 newline；tools 未用 time；taxonomy 未用 can；
   graph 未用 uid；services/taxonomy 死赋值 dom（codes 纯读）。
3. **tool_exec 上轮漏删的 `current_write = False` 初始化残留**补删。
4. **B023 ×5（loop.py）以 noqa + 核实注释结案**：父循环收到 res 才 break、
   finally 收掉子 task 后才进下一轮，闭包当轮创建当轮消费，无晚绑定——
   误报不改运行代码，注释留档防止后人误"修"。

门禁基线收紧至 **ruff 0 / pyright 92**（pyright 存量指纹不变，本轮零新增）。
回归证据（串行）：重启 0.5s 后 backend_smoke 25/25、event_schema 15/15、
capability 39/39、kb_facet 34/34、agent_smoke 111/111、mesh_smoke 38/38、
defect_smoke 29/29、recognition_smoke 76/76、vector_store_check 全过；
门禁终跑 exit 0；lint 0 错误。

## v3.35 工程优化（2026-12-10）· ruff 存量分批清偿（142 → 43，指纹 120 → 23）

1. **清偿范围（119 处，全部机械等价变换）**：
   - 批次1 tests/tools 脚本区：W292 尾 newline、F401 未用导入、F541 空 f 串、
     F841（vector_store_check 未用上下文别名）、E741 测试内 `l`→`st`/`ln`。
   - 批次2 后端稳定模块（**排除活跃编辑区** mesh_ops / tools / taxonomy / graph）：
     W292×34、F401×48（先经 re-export 精确审计：全库零命中，且 mcp_bridge /
     agent_registry 等副作用导入确认由 main/其他模块在启动期加载后才移除）；
     F841 手工 7 处——tasks retry/cancel 保留 `current_user(request)` 鉴权调用
     仅去赋值（与 rerun 口径一致）、flow handover 死赋值、tool_exec 遗留标志位、
     mesh_engine 从未落库的 sha 死代码（连带 hashlib 导入）、loop 未用 exc；
     B007 未用循环变量 4 处；E741 seed/context 局部改名 2 处。
2. **B023（loop.py 子智能体闭包捕获循环变量 ×5）经核实为运行时安全**：
   父循环 `await sub_q.get()` 收到 res 才 break、finally 收掉子 task 后才进下一轮，
   闭包当轮创建当轮消费，无晚绑定问题——记入基线不动代码。
3. **剩余基线（43 处 / 23 指纹）**：B904 raise-from ×29（错误路径，另轮处理）、
   B023 ×5（已核实安全）、活跃编辑区 F841/F401/W292/B007 ×9（待稳定后跟进）。
   pyright 基线 92 指纹不变（本轮零新增类型问题）。

回归证据（串行）：重启 0.5s 后 backend_smoke 26/26（条件用例本轮触发）、
event_schema_check 15/15、capability_smoke 39/39、kb_facet_smoke 34/34、
vector_store_check 全过、agent_smoke 111/111、mesh_smoke 38/38、defect_smoke 29/29；
门禁终跑 exit 0；lint 0 错误。

## v3.34 工程优化（2026-12-10）· ruff + pyright 接入与基线门禁

1. **工具链**：ruff 0.17.6 / pyright 1.1.414 装入项目运行时（node v24 环境已有）。
   `ruff.toml`：E4/E7/E9/F/W/B 抓真问题；排除纯风格规则（E501 行宽、
   E401/E701/E702 项目刻意紧凑写法、B008 FastAPI 惯用法、B905）。
   `pyrightconfig.json`：basic 起步，动态 dict 重灾区（Optional 下标/成员访问等）
   降为 warning，真错误保持 error。**注意**：pyright-python 不读配置内 pythonPath，
   须 CLI 传 `--pythonpath`（否则 fastapi/pydantic 等已装包误报 52 处无法解析导入）。
2. **基线门禁 `tests/lint_gate.py` + `lint_baseline.json`**：指纹 = 文件+规则+消息
   （行号漂移不误报），只拦新增违规、不纠存量（存量分布在活跃编辑区，批量自动修复
   会破坏 re-export 与并行编辑）。存量基线：ruff 142 处（120 指纹）/ pyright 23 错误
   +400 警告（92 指纹）。探针验证：注入未用导入 → 门禁 exit 1；清除后 exit 0。
   修复存量后 `--update-baseline` 收紧。
3. **消除 v3.33 自引入类型噪声**：9 个端点的 dump 重赋值 `body = body.model_dump(...)`
   改为独立变量 `data`（pyright 不再报模型类型重赋值/属性访问，指纹 110→92）。
4. **修复 v3.33 真实回归**：`KnowledgeQARequest` 漏 `model_id` 字段，extra=ignore
   静默丢弃致知识库测试页签模型选择失效——已补字段并改漏网的 `body.get`。
   全量审计 10 端点的前端/测试载荷键：无其他漏字段（source_uri/verify_only
   原端点本就不读，丢弃无影响）。顺带修正 schemas 文档笔误（训练路由实为
   `/training/runs`）。
5. **存量发现（记入基线，未动业务代码）**：recognition_smoke 21 处 `.get` 迭代
   类型推断问题、security.py `{**u}` 的 one() 可空、mesh_ops.py:496 None 加法、
   flow handover 死赋值 ctx、models.py 未用 random 导入。

回归证据（串行）：定向探针 10/10（错误包络口径、越界 400 vs 非法类型 422、
model_id 透传、from 别名、bool 补丁）；重启 0.5s 后 backend_smoke 25/25、
event_schema_check 15/15、kb_facet_smoke 34/34；门禁终跑 exit 0；lint 0 错误。

## v3.33 工程优化（2026-12-10）· 新接口 Pydantic 化 + SSE 事件共享 schema

1. **`api/schemas.py`（新增）**：10 个新接口的 Pydantic 请求模型，接入
   models.py（训练/推理/纠正/标注/演示数据集/目录选择）、flow.py（上下文补丁/交接）、
   knowledge.py（向量检索/知识问答）。接入模式为零语义变化：
   `body = body.model_dump(exclude_unset=True, by_alias=True)` 后原有 `.get` 逻辑一行不动——
   `exclude_unset` 保留「键缺失 vs 键为 None」区别（correct 的 corrected_part 回退 cls 口径），
   `by_alias` 还原 `from` 关键字别名。**业务校验仍归服务层**（训练参数越界仍抛
   TRAINING_PARAM_INVALID 带字段明细）；类型非法从静默强转变为边界 422。
   mesh_ops / tools / taxonomy 等活跃编辑区的 dict 接口本轮不动，待稳定后跟进。
2. **`services/agent/event_schema.py`（新增）**：智能体流式事件单一事实源——
   `AgentEventType` 18 类枚举（16 类管道契约 + usage 内部计量 + reasoning_chunk 思维链）、
   `PIPELINE_CONTRACT` 16 类前端必处理集合、逐类载荷模型（extra=allow 容忍 turn/message
   等附加字段）、`parse_event` 类型化分派。**发射器零改动**。
3. **契约双向锁定**：`tests/event_schema_check.py`（15 项）静态扫描——后端发射名 ⊆ 枚举、
   前端 flow-pipeline.js case ⊇ 16 类契约、README 契约段 == 枚举，漂移即失败。
   顺带修正 README 契约段漏列 `sub_event`（原文 16 类只列了 15 名）。

回归证据（串行）：契约检查 15/15；重启后端（0.5s 就绪）后 backend_smoke 25/25（零跳过；
与上轮 26 之差为条件用例 approval-transfer-force 本轮未触发，非回归）、
capability_smoke 39/39、kb_facet_smoke 34/34、agent_smoke 111/111；lint 0 错误。

## v3.32 工程优化（2026-12-10）· 服务层六模块 SQL 收口（不改任何业务语义）

1. **train.py → model_repo**：训练运行 queued/running/completed/failed 全生命周期、
   推理任务写路径（登记/启动/结果/进度/收尾）下沉；**样本回流 scope 隔离规则**
   （MODEL_DOMAIN / _sample_scope：DF-* 按缺陷类型、M-SEG-* 按归属标记、M-SEG 仅 mesh 域）
   整体搬入 repo，通用训练绝不跨域消费缺陷/部件待回流样本。
   口径差异以参数保留：`insert_training_run(status="queued")`、
   `upsert_active_version(status="completed")`、`update_base_after_train(f1=None)` 不写
   baseline_score、`archive_other_active` 保留式归档（区别于 mesh_ops 的全归档）。
2. **capability.py / services_mgr.py / mcp_bridge.py → tool_repo**：能力发现
   （工具/Skill 动态过滤、MCP 客户端清单）、service 表写路径（注意 service 与
   mcp_service 是两张表，service 无 updated_at 列、更新不打时间戳）、
   MCP 客户端注册与日志。JSON 解析/origin 装饰/打分等业务整形仍留服务层。
3. **knowledge/ingest.py / retrieve.py → knowledge_repo**：入库文件登记/进度/分块
   （返回自增 chunk_id）/FTS 逐行插入/上传条目登记/库计数回写/降级标注；
   检索 FTS MATCH、LIKE 兜底候选、库模型映射、向量回表、库策略读取。
   MATCH 表达式构造与 RRF 打分留服务层。

新增离线回归：`tests/repo_service_check.py`（46 项，重点锁定 scope 隔离、
queued/completed 口径、f1=None 不写 baseline_score、service 表无时间戳列）。

回归证据（串行）：服务层离线 46/46；既有四域离线复跑全过（models 21、tools 28、
knowledge 23、mesh/flow 41）；重启后端（0.5s 就绪）后 **backend_smoke 26/26（零跳过）**、
capability_smoke 39/39、kb_facet_smoke 34/34、agent_smoke 111/111；lint 0 错误。

剩余服务层 SQL 属并行新增模块（defect_store / facets / taxonomy / llm_config /
graph / agent_* / chat_memory / lib_seed / mesh_engine 等），待后续轮次收敛。

## v3.31 工程优化（2026-12-10）· repo 收官：mesh_ops + flow（不改任何业务语义）

1. **全部 API 模块 SQL 下沉完成**：新增 `mesh_repo.py`（defect_session /
   defect_round / defect_manual_fix / part_session 四表）与 `flow_repo.py`
   （flow_context 单行状态机全部写路径），`api/mesh_ops.py` 约 68 处、
   `api/flow.py` 5 处 SQL 全部下沉；`model_repo.py` 同期扩充 16 个缺陷/部件
   增量训练共用函数（训练运行登记/epoch 推进/版本归档登记/样本回流消费等），
   服务状态读取复用 `tool_repo.get_service`。至此 memory / approvals / models /
   tools / knowledge / mesh_ops / flow **七个 API 模块零直写 SQL**，
   剩余仅服务层私有 SQL（train / capability / ingest / retrieve / services_mgr）。
2. **发现并原样保留一处历史 SQL 列错位**（待确认后修复，不在本轮擅动）：
   `_save_parts` 的 `INSERT INTO part_session ... VALUES(1,?,?,?,?,0,?,?,?,?)`
   占位符与列错位——judge 位收到 raw_count、raw_count 位收到 degraded、
   degraded 位收到 note、note 位收到时间戳。因后续 judge/confirm 端点会覆盖
   judge 字段，主流程未暴露。已原样搬入 `mesh_repo.upsert_parts` 并加注释，
   离线回归显式锁定该口径。
3. **兼容并行重构**：本轮期间 mesh_ops/flow 正被并行扩充（事件发布、缺陷类型
   CRUD、require 权限门控、services 扁平化）。迁移以文件最新状态为准逐段核对；
   修正一处 `require` 误从 `..repo` 导入（定义在 core.security，重启会 ImportError）。

新增离线回归：`tests/repo_mesh_check.py`（41 项，含原口径锁定：upsert 列错位、
set_part_files 不写 updated_at、cleanFiles 双重序列化保留）。

回归证据（串行）：mesh/flow 离线 41/41、models 离线复跑 21/21；重启后端
（0.5s 就绪）后 **backend_smoke 25/25（零跳过）**、capability_smoke 39/39、
kb_facet_smoke 34/34、agent_smoke 111/111；lint 0 错误。

## v3.30 工程优化（2026-12-10）· repo 第三批 + 配置治理（不改任何业务语义）

1. **repo 推广第三批**：`tool_repo.py`（api/tools.py 约 44 处，覆盖
   tool/service/mcp_client/mcp_service/mcp_log/skill 六表）；`knowledge_repo.py`
   （api/knowledge.py 约 33 处，覆盖分类/库/条目/分块/FTS/入库文件/孤儿标签清理）。
   两个 API 模块不再 import query/one/execute。至此 **memory/approvals/models/
   tools/knowledge 五个 API 模块全部完成 SQL 下沉**，仅剩 mesh_ops（72 处，
   建议单独一轮拆分）与各服务层私有 SQL。
2. **配置治理（修两个潜在 bug + 去明文密码）**：
   - `.env` 读取改 `utf-8-sig`：原 `utf-8` 读法把带 BOM 文件的首行键读成
     `﻿LLM_BASE_URL`，**首行配置静默失效**（现值恰与默认值相同才未暴露）。
   - `NEO4J_*` 移到 `_load_env_file()` **之后**读取：原顺序在加载 .env 之前，
     .env 里的 NEO4J 配置会被忽略。
   - Neo4j 密码从源码默认值迁入 `.env`（已 gitignore），源码不再留明文；
     运行值保持不变。
3. **lifespan 替换废弃 `@app.on_event("startup")`**：启动装配逻辑原样保留，
   消除 FastAPI 弃用告警。

新增离线回归：`tests/repo_tool_check.py`（28 项）、`tests/repo_knowledge_check.py`
（23 项，含 FTS5 UNINDEXED 列类型亲和口径验证）。

回归证据（串行）：新离线检查 28/28 + 23/23；既有离线检查复跑
migrations 31/31、memory 19/19、approvals 30/30、models 21/21、vector 16/16、
milvus 隔离 20/20；重启后端（lifespan 0.5s 就绪）后 **backend_smoke 25/25
（零跳过）**、capability_smoke 39/39、kb_facet_smoke 34/34、agent_smoke 111/111；
配置验证 NEO4J_PASSWORD/LLM_* 全部按 .env 生效；lint 0 错误。

## v3.29 工程优化（2026-12-10）· Milvus 崩溃隔离 + repo 推广（不改任何业务语义）

1. **Milvus 子进程隔离（消除最大可靠性隐患）**：新增 `knowledge/milvus_worker.py`
   （独立子进程托管 MilvusClient，stdin/stdout 行式 JSON 协议，stdout 专属协议通道）
   + `knowledge/milvus_proxy.py`（WorkerClient 代理，接口与 MilvusClient 用法对齐）。
   `vector_store._ensure` 改为经代理访问：**gRPC keepalive 硬退出只杀 worker，
   后端进程不受影响**；检测到死亡后 5s 退避自动重拉，启动失败 30s 退避；
   调用超时杀进程走降级。`BS_VECTOR_INPROC=1` 可回退进程内直连（仅调试）。
   **实证：`backend_smoke` 首次不设 `BS_SKIP_VECTOR` 全量跑通 25/25**——
   历史三次硬退出落点（知识上传/向量检索/RAG 问答）全部通过，后端全程存活。
2. **repo 推广第二批**：`approval_repo.py`（api/approvals.py 4 处 + services/approvals.py
   约 25 处 saga SQL 全部收敛，含 knowledge_entry/memory_experience 的历史列值映射
   原样保留）；`model_repo.py`（api/models.py 31 处，覆盖基模型/版本/推理/标注/训练 6 表）。
   两个 API 模块不再 import query/one/execute。services/train.py 私有 SQL 待后续收敛。

新增离线回归：`tests/repo_approval_check.py`（30 项，审批 saga 全流程+历史口径）、
`tests/repo_model_check.py`（21 项）、`tests/milvus_proxy_check.py`（20 项，
假 worker `tests/_fake_milvus_worker.py` 验证协议/崩溃隔离/超时/自动重拉，零 pymilvus 依赖）。

回归证据（串行）：新离线检查 30/30 + 21/21 + 20/20；重启后端后
**`backend_smoke` 25/25（零跳过，含 4 条历史崩溃向量用例）**、`agent_smoke` 111/111、
`capability_smoke` 39/39、`kb_facet_smoke` 34/34；真实 worker 1.4s 就绪，
老 collection `gridstar_kb_chunk` 零迁移加载；lint 0 错误。

## v3.28 工程优化（2026-12-10）· 降低改动放大效应（不改任何业务语义）

本轮只做工程结构优化，业务行为零变化，四项改动全部有离线/HTTP 回归兜底：

1. **前端移除冗余 `?v=3.27` 缓存版本号**（18 个文件、45 处）。后端 `NoCacheStatic`
   已强制 `no-cache, must-revalidate`，版本号是冗余双保险，反而造成每次发版要全局替换、
   漏一处就新旧模块混跑。现在改 JS 刷新即生效，发版零维护。
2. **Schema 版本化迁移**：新增 `backend/app/migrations/`（`PRAGMA user_version` 记版本）。
   原 `init_db()` 里十几段手工 ALTER 补丁归位为 m001 基线 / m002 历史数据修复 /
   m003 增量补列，全部幂等——存量老库重放只补盖版本戳（生产库已落 `user_version=3`，
   `quick_check=ok`）。**`core/db.py` 的 SCHEMA 从此冻结：新表/新列一律新增编号迁移文件。**
3. **repo 数据访问层试点**：新增 `backend/app/repo/`，`api/memory.py` 的 8 处直写 SQL
   全部下沉到 `memory_repo.py`（列白名单一并收敛）。分层约定写在 `repo/__init__.py`：
   api 只做 HTTP 语义，不再 import core.db；推广顺序 memory → approvals → models →
   tools → knowledge → mesh_ops，每搬一个模块跑对应回归兜底。
4. **向量存储可注入**：`vector_store.set_backend()` 注入点 + `fake_vector_store.py`
   内存后端（词元重叠确定性打分，零 pymilvus/onnx 依赖）。离线回归从此与 Milvus
   gRPC keepalive 崩溃彻底隔离；`search_multi` 构建在 `search` 之上自动生效。

新增三个离线回归（临时库隔离，不碰生产数据、不发 HTTP、不依赖 Milvus）：
`tests/migrations_check.py`（31 项）、`tests/repo_memory_check.py`（19 项）、
`tests/vector_store_check.py`（16 项）。

回归证据（串行）：三个新离线检查 31/31 + 19/19 + 16/16；`v327_persist_diag` 三场景符合预期；
`agent_smoke` **111/111**（注入假向量后端运行）；重启后端后 `capability_smoke` **39/39**、
`kb_facet_smoke` **34/34**；memory 三端点 HTTP 200 且 `facet_tags` 口径不变；
`app.main` 全量导入正常（20 个路由模块齐全）。

## v3.27 变更（2026-12-10）· 执行管道可视化 P1

本轮把「调用 MCP 工具的过程」在前端**看得见**：智能问答页里，对话气泡旁实时长出一条执行管道，
工具卡片按执行顺序连成线、连线流动表示正在跑。全部改动同步落到 `架构设计/06-交互原型/03-智能问答.html`。
设计与实施记录见 `架构设计/07-开发文档/12-执行管道可视化与拖拽编排画布设计.md` §8。

### 两条对话路线，按问题自动判断

用户裁定「**按问题自动判断**」（否决了「默认纯问答 + 手动下拉」）。输入时 300ms 防抖给出提示条，
写明走哪条路线**以及命中的依据词**，可一键改路线，也可用下拉钉死。

| 路线 | 端点 | 协议 | 行为 |
|---|---|---|---|
| `rag` 纯问答 | `POST /chat/sessions/{sid}/messages/stream` | NDJSON | 知识检索 + LLM 回答，**不跑循环、不调工具**（原逻辑一行未改） |
| `agent` 智能体 | `POST /agent/run` | SSE | 跑 `run_agent_loop`，实时能力发现 + 工具调用 + 反思，**管道在此路线出现** |

判定优先级（`chat.js::pickRoute`，原型同一份）：
**疑问词 → rag**（纯问答优先）> **命中真实工具名 → agent** > **动作词/祈使句式 → agent** >
**句末问号 → rag** > 兜底 rag。动作词表含口头习惯词：弄一下 / 弄个 / 走一遍 / 过一下 / 跑一遍 /
搞一下 / 建个 / 改一下 / 算一下 等 21 个。

### 沙箱开关（可见）

对话配置区新增 `#sandbox-toggle`（与模型、智能体下拉并列）。勾选后工具走沙箱返回，
**GridStar(:1313) / FastMCP(:5656) 不启动也能跑通整条管道** —— 内网离线演示与验收靠它。
气泡与管道头都会挂「沙箱」角标，落进 `meta.sandbox`，刷新后仍在。

### 管道渲染器：独立模块，P3 画布可原样复用

**新增** `frontend/assets/js/flow-pipeline.js`（~460 行，独立 ES Module）：

```js
import { mountPipeline } from '../flow-pipeline.js?v=3.27';
const pipe = mountPipeline(hostEl, { title: '本轮执行管道', onAsk: (opt) => {...} });
pipe.feed(ev);      // 喂一条后端事件，管道自己长
pipe.replay(calls, meta);  // 刷新后按落库流水重建
// 另有 collapse / expand / destroy / stats / redraw
```

只 import `core.js` 的 `esc/modal/toast`，**不 import 任何页面模块** → 与问答页零耦合。
节点卡与连线动画**复用 `app.css` 早已存在但 JS 零引用的** `.agent-node` 四态 /
`.agent-stage svg.links path.flow` / `@keyframes dashflow`，只新增 `.pipe-*` 布局类（72 行）。
布局器为 flex 横向流 + SVG overlay，连线按 `getBoundingClientRect()` 真实位置重算并挂 `ResizeObserver`。

事件 → 管道动作契约（16 类，后端零改造即可驱动）：
`session` 建容器 / `capabilities` 工具数徽标 / `knowledge` 虚线知识节点 / `plan_update` 计划条 /
`tool_call` 新增运行中节点 + 流动连线 / `tool_result` 落终态与耗时 / `reflection` 失败归因 /
`agent_call`·`agent_result` 子智能体节点 / `sub_event` 子智能体内部事件透传 / `skill` 虚线节点 / `ask_user` 暂停 + 选项卡 /
`warning` 黄条 / `error` 红条 / `text_chunk` 正文气泡 / `done` 撤流动 + 折叠摘要。

### 后端五个补丁（B1–B5，均为「加字段/加过滤」，不改既有语义）

| 补丁 | 位置 | 内容 |
|---|---|---|
| B1 | `api/chat.py::messages` | 默认只返「人看的对话」：`role IN ('user','assistant')` + 正文非空 + 排除 `meta.internal`（LLM 内部上下文）+ 排除 `meta.superseded`（阶段发言）。`?include_tools=1` 走原全量口径 |
| B2 | `api/agent_mode.py::run` | 显式落 user 消息；`done` 帧带与 chat 同构的 `message`（含 `meta.pipeline` 工具流水），刷新可重建管道 |
| B3 | `services/agent/loop.py` | `tool_call` / `tool_result` 补 `turn`，供管道按轮次分列（同轮并行调用共列） |
| B4 | 两侧 | `meta.route` 标明本轮路线，前端角标与回放都读它 |
| B5 | `api/agent_mode.py::_persist_agent_reply` | 落完整结论后给本轮阶段性发言打 `meta.superseded`（限定 `seq>=user_seq`），**不删行**，让刷新后观感与实时流式逐字一致 |
| B6 | `api/agent_mode.py::gen` / `_pipeline_snapshot` | done 帧**暂存到 loop 完全结束、persist 之后**再落结论并补发（否则漏最后一轮工具）；快照以 SSE 观测的 `seen_calls` 为准合并审计表，补齐**不写审计表的内部工具**（`ask_user`/`update_plan`/`call_agent`），保证刷新后节点与实时逐一对应 |

### 本轮修复的真实缺陷

| 缺陷 | 症状 | 根因与修复 |
|---|---|---|
| 内部上下文被当成用户发言 | 对话里多出一条「用户气泡」 | `loop.py` L476 自动续跑提示、L648 内部工具回执按 OpenAI 协议以 `role=user` 注入，被原样落库。加 `internal:True` → `meta.internal` → 默认口径排除（**仍留库供还原 LLM 上下文**） |
| 刷新后同一段话出现两遍 | 默认口径 4 条 assistant，末条是前三条全文拼接 | 实时是一个累积气泡，落库却是每轮独立行。B5 打 `superseded` 标记，默认只留完整结论 |
| 刷新后管道节点比实时少 | 实时 7 节点/4 工具，刷新只剩 3/2 | 三层根因：① 结论落库早于 loop 的 persist → 快照漏最后一轮（B6 改时序）；② 内部工具不写 `agent_tool_call` 审计表 → 快照天然缺 `ask_user`（B6 以 SSE 事件流为准合并）；③ 前端 `replay()` 把 `ask_user` 当普通工具（应出暂停卡且不计工具数）、耗时用工具耗时之和而非整轮墙钟 → 统一口径 |
| `_dirty_from` 末尾一次性赋值 | 中途 INSERT 异常时已写成功的消息下次重复落库 | 改逐条推进游标 |
| `capabilities` 徽标每轮累积 | 徽标排成一排重复 | 原地更新同一个 `.pipe-badge.cap` |
| 刷新后节点数少 1 | 知识节点不在 `agent_tool_call` 审计表 | `meta.pipeline.knowledge` 单独带回，`replay()` 补建 |
| `kb_facet_smoke` 假失败 | 「清理后回到 5 个内置维度」实际 6 个 | 断言写死 `==5`，与同脚本开头 `>=5` 矛盾。用户自建的「111」维度是**合法数据不能删** → 改为「与开跑前基线一致」 |

**排错教训**：「同一种 role 出现两条」≠「同一条写了两遍」。本轮在错误假设上改了四次都无效，
最后靠新增 `tests/v327_persist_diag.py`（内存假 DB，**不走 LLM / 不发 HTTP / 不写库**）
把 persist 单独跑通、排除它，才找到「另一条其实是内部上下文」。

### 回归证据

`v327_probe` **28/28**、`agent_smoke` **111/111**、`capability_smoke` **39/39**、
`kb_facet_smoke` **34/34**、`backend_smoke` **22/22**（跳过 4 条向量用例，见下）。
浏览器数值化断言：平台 13 项、原型 8 项全通过（含失败剧本、四态、折叠摘要、刷新重建、路线钉死）。

**实时与刷新一致性终验**（干净会话同一轮，逐项比对）：
节点数 7=7、节点集合完全相同、工具数 4=4、总耗时 13.5s=13.5s、2 轮/等待你的决定、气泡 1 问 1 答。

`backend_smoke` 新增 `BS_SKIP_VECTOR=1` 开关：跳过知识库上传、向量检索、RAG 问答、
沉淀转审批这 4 条**都会触发 Milvus 崩溃**的用例，让其余 22 条完整跑完证明无回归。
`rec()` 支持 `'SKIP'` 三态，跳过项单独计数，不误报成失败。

### 环境注意

- 探针默认设 `V327_SKIP_RAG=1` 跳过 RAG 段：Milvus 内嵌 gRPC keepalive 触发 `too_many_pings` GOAWAY
  会让**后端进程硬退出**（`netstat` 无 LISTENING、`curl` 000，重试无效必须重启）。
  这是**既有环境缺陷，与本次改动无关**，RAG 路线由浏览器断言兜底。
- 回归脚本必须**串行**跑，并发会加剧上述崩溃。
- 自动化点击前必须 `scrollIntoView({block:'center'})`，视口外元素点击会静默失败。

## v3.23 变更（2026-12-02）

本轮主题是**「平台向交互原型对齐」**，全部改动同步落到 `架构设计/06-交互原型/`，两侧口径一致。

### 智能问答回复排版（#64）
- `frontend/assets/js/ui.js::mdToHtml` 与原型 `assets/core.js::CFD.mdToHtml` 为**同一份实现**：先整体转义再受控放行（无 XSS），支持标题/列表/表格/围栏代码/引用/`[n]` 引用徽标，流式未闭合可容错。
- 原型新增 `CFD.mdMaybe(s)`：含块级标签视为已渲染 HTML 原样返回，否则走 Markdown 渲染，避免把写死的 HTML 片段二次转义。

### 知识库四页签对齐原型（#65）
- **分类体系**：左栏改原型同款 `.kb-tree` 紧凑面板 + `.kb-cat` 扁平行（圆点/名称/mono 计数/hover 显形操作），条目由表格改 `.entry-v3` 卡片流 + 五色维度 chip；**保留**平台增量的分页、分类内搜索、层级子章节与编辑弹窗。
- **新建知识库**：两张模式大卡（向量化 / 大模型直读）+ 双面板；后端 `knowledge_library` 补 `chunk_strategy / chunk_size / chunk_overlap / vector_store / storage_type` 五列，`ingest.chunk_text` 按库级配置**真实切块**（语义/段落/固定三种策略 + 重叠）。
- **知识图谱**：新增独立模块 `frontend/assets/js/pages/kb-graph.js`（Canvas 力导向，参数与原型 `gSimulate` 一致），含图例/布局切换/仅看新增/定位/版本提示/常驻节点详情/关系跳转，下方 GraphRAG 混合检索区（图谱路径 + 全文条目 + 合并上下文）。
- **Schema 管理**：结构化类型行 + 类型编辑弹窗，JSON 源码降级为弹窗；新增 `POST /graph/schema/reload`；实体自定义 `keywords` 经 `services/graph.py::_schema_words()` **真实参与规则抽取**。

### 待审记忆示意数据（#66）
- `backend/app/core/seed.py::_seed_pending_demo()` 播种 9 条真实 CFD 语义待审项（4 参数 + 5 经验，覆盖四种可见范围），每条带判定理由与统一分类；幂等（`ap-demo-*` + `INSERT OR IGNORE`）。
- 清掉历史自动化测试残留（`reg_xxxxxx = 1` / `probe_param` / `API验收` 等 20 条）。
- 原型 `assets/core.js` 同步补 `AP-310`–`AP-318`，待审记忆 3 → 12 条。

### 本轮修复的缺陷
| 位置 | 问题 | 修复 |
|---|---|---|
| `api/knowledge.py::create_library` | INSERT 占位符比列少 1，建库必失败 | 补齐占位符 |
| `api/graph.py::reload_schema` | 重载后版本回落到 1，旧节点反被判「最新」 | 版本单调 +1（原型同步） |
| `frontend/assets/js/ui.js::applyGates` | 有权限时直接 return，**只加锁不解锁** | 认 `.pf-gated` 撤销自加锁 |
| `core/seed.py` 示意数据 | 字面量插在 VALUES 中间导致列整体错位（scope 写进 status） | 改全占位符写法 |

### 回归证据
`backend_smoke` 26/26、`kb_facet_smoke` 33/33、`agent_smoke` 111/111、`capability_smoke` 39/39，合计 **209/209**。
证据文件：`data/logs/tests/backend_20261202_201212.json`。

## v3.24 变更（2026-12-03）

### 缺陷定义目录导入 02A（#69）
- 新增 `backend/app/services/defect_definitions.py`：用户提供的《几何缺陷与特征定义分类（航空航天流体）.xlsx》工作表 `01_航空流体_缺陷特征` 共 **18 条**（A 水密性 6 / B 干涉 6 / C 尺度 3 / D 保留型特征 2 / E 简化型特征 1）。
- 按用户「其他多余的不要」口径**只取三项**：名称、处理技术族、代表工具/命令；表里定义、详细描述、参数等级、产生原因、影响机理等 10 列一律不搬。
- 新增 `GET /defect/definitions`：`covered` 表示平台是否已能识别（16 可识别 / 2 待接入），`methods` 直接从 `defect_catalog` 取，**不另立方法表**。D 组前缘/后缘、进气道唇口是必须保留的物理特征，如实标「待接入」，不伪报能力。
- 落点：02A 已有的「方法参考」弹窗改为双页签（平台可识别缺陷 11 / 航空航天流体缺陷定义 18），带分组与覆盖状态筛选。原型 02A 同源同步（`AERO_DEFS` 常量由后端目录生成）。

### 工具与服务新增入口回归修复 + 卡片化（#70）
**根因（不是被删）**：① 7 个新增按钮分散在 5 个页签，默认只开「MCP 服务」页签，其余不切页签看不到；② 全部 `data-gate="config"`，而 `config` 只给 admin，工程师身份下 `disabled + opacity:.55`，视觉上等于消失。

- **常驻「＋ 新增」菜单**：页签行右侧，任何页签都在，一次列全 7 类入口（MCP 客户端 / MCP 服务 / 工具 / Skill / 智能体 / 服务商 / 模型）。菜单项 `data-newgo` 指向各分组真按钮 id 直接 `.click()`，**复用同一弹窗实现，不重写新增逻辑**。
- **权限口径纠正**：菜单按钮与菜单项**故意不标 `data-gate`** —— `disabled` 的按钮连 click 都不触发，菜单根本打不开。改为「入口永远可点，权限判定放在动作里」，无权限时弹「切换为管理员并新增」并挂 🔒 标记。原型 07 同步同款。
- **列表全面卡片化**：MCP 客户端 `.client-card` / MCP 服务 `.mcp-row` / Skill `.skill-card` / 智能体与平台工具与服务商与模型 `.tool-row`，全部替换原 `pf-tbl` 表格（实测旧表格 0 个）。这些类 `v3.css` 早已存在，只换 DOM 不新增卡片 CSS。
- **分页兼容**：`core.js::mountListPagers` 多认一种 holder `.tl-cards`（单列纵向流），分页逻辑一行未改。
- **补齐原型有而平台缺的功能**：客户端描述/启用开关/逐工具启停与查看参数、客户端编辑、MCP 服务编辑、「从该 MCP 新建工具」、服务商与模型启停。
- **后端真实生效**：`mcp_client` 补 `description / enabled / updated_at / disabled_tools_json` 四列；新增 `POST /mcp/clients/{cid}/tools/toggle`；`capability.list_remote_tools` 按客户端启用态与停用名单剔除。实测停用 `OpenSpdFile` 后 `remote_total` 144 → 143。

### 本轮修复的缺陷
| 位置 | 问题 | 修复 |
|---|---|---|
| `services/capability.py::list_remote_tools` | 显式停用的工具被去重逻辑从另一个客户端补回来，表现为「停了却还在」 | 停用工具也占位 `seen`，显式停用优先于「保留最新一份」 |
| `api/tools.py::mcp_services` | 卡片要显示挂几个工具，前端两套 id 不同名会算错 | 后端按 `tool.mcp_service_id` 真实统计 `tools_count` |

### 已知数据问题（v3.25 已按用户裁定处理）
`mcp_client` 表曾有 **56 条记录全部指向同一端点** `http://127.0.0.1:5656/sse`，其中 49 条名字含「自测 / ·测试 / 验收MCP客户端 / FixRound」，为历史自动化测试残留。用户裁定「只删测试残留 49 条」，已于 v3.25 清理，详见下节。

### 回归证据
`backend_smoke` 26/26、`kb_facet_smoke` 33/33、`agent_smoke` 111/111、`capability_smoke` 39/39，合计 **209/209**。
证据文件：`data/logs/tests/backend_20261203_091007.json`。

## v3.25 变更（2026-12-03）

### 新增入口布局回归原型（#71，用户裁定）
用户原话：「**就保留在当前页签内可见新增入口吧，这一条不用改了**」。

- v3.24 临时加的常驻「＋ 新增」下拉菜单**已撤除**：平台 `tools.js` 删 `NEW_ITEMS` / `newMenu()` / 挂载点 / 菜单绑定；原型 07 删 `.tl-newmenu` DOM 与 `initNewMenu()`；两侧 CSS 删 `.tl-newmenu` / `.tl-newpop` / `.tl-newitem` 全部规则，**不留死代码**。
- 新增入口回归各分组标题右侧（与原型 07 完全一致），分组内 9 个按钮一个未动。
- 空态文案由「点右上角＋新增」改为「点本组标题右侧＋XXX」，与新布局一致。
- **卡片化与分页保留**：`.tl-cards` / `.tl-details` 及 `mountListPagers` 的 holder 识别不变。

### 入口权限可达性修复（#72，必须保住的部分）
「看不到新增功能」的**真正主因是权限灰显，不是布局**：入口按钮标 `data-gate="config"`，而 `config` 只给 admin（`core/security.py`），工程师身份下被 `disabled + opacity:.55`；更致命的是 **`disabled` 的按钮连 click 事件都不派发**，看得见也点不动。

- 9 个入口（`mc-new` / `mc-json` / `ms-new` / `nt-new` / `sk-new` / `sk-import-open` / `ag-new` / `lp-new` / `lm-new`）**去掉 `data-gate`**，改由 `guardEntry()` 在**捕获阶段**判权限：有权限放行原新增逻辑；无权限 `stopImmediatePropagation()` 拦下并弹「切换为管理员并新增」。
- 一处代码覆盖全部入口，9 段新增弹窗实现**一行未改**（解耦）。原型 07 `initEntryGuard()` 同口径。
- 行内操作（启停 / 发布 / 编辑 / 删除）仍走 `data-gate` 灰显，口径不变。
- 弹窗幂等清理紧邻 `modal()`，连点 3 次实测只留 1 个弹窗。

### 清理测试残留 MCP 客户端（#74，用户裁定「只删测试残留 49 条」）
- 删前用 `sqlite3.Connection.backup()` 做整库热备份（WAL 下直接拷 .db 不安全）：`data/_archive/db-backup/platform_20261203_111410_before_client_cleanup.db`，22 MB，`PRAGMA integrity_check = ok`。
- 走后端 `DELETE /mcp/clients/{cid}`（会连带 `taxonomy.clear_entity` 清分类标签），**不直接 SQL 删表**，避免孤儿标签。
- 结果：56 → **7** 条（全部为正常 `GridStarAgent`），删除 49 成功 / 0 失败；**远程工具总数删前删后均为 144**，能力清单无副作用；`taxonomy_link` 孤儿标签 **0**；身份已复原王工。

**根因根治（重要）**：清理后重跑回归发现客户端又变成 8 条 —— `tests/backend_smoke.py` 的 `mcp-client-register` 用例每跑一次就 INSERT 一条「GridStarAgent 自测」，而原自清理**只删知识条目、不删客户端**，跑 N 次攒 N 条。这正是 49 条残留的来源。
已在该用例后补 `CLEANUP selftest-client`（走 `DELETE /mcp/clients/{id}`），实测重跑输出 `CLEANUP selftest-client mc-6268481078 200`，跑完客户端数不再增长。**以后回归不会再污染客户端列表。**

### 验收证据（数值化断言，平台 + 原型双侧）
| 断言 | 平台（8010） | 原型（8020） |
|---|---|---|
| 常驻菜单已撤（`.tl-newmenu` / `#tl-new-toggle` / `[data-newgo]`） | 0 | 0 |
| 入口按钮 `disabled` / `data-gate` / 灰显类 | 9 个全 false | 8 个全 false |
| 无权限点入口 → 弹「需要平台管理员权限」 | 王工 engineer ✅ | 领域专家 ✅ |
| 连点 3 次弹窗数 | 1（幂等） | — |
| 管理员点入口 → 真实新增弹窗 | 新建 Skill（分类选择器 3 子节点 / 39 字段）、新建智能体（挂载区 + 类别 2 项）、新增 MCP 客户端（「注册并发现工具」） | 新建 Skill（38 字段） |
| 卡片保留 | `.client-card` 7 / `.mcp-row` 8 / `.skill-card` 5 / `.tl-cards` 8 | 1 / 2 / 5 |
| 旧 `[data-pane] table.pf-tbl` | **0**（确认替换非叠加） | — |

### 回归证据
`backend_smoke` **26/26**、`capability_smoke` 39/39、`agent_smoke` 111/111、`kb_facet_smoke` 33/33，合计 **209/209，0 失败**。
证据文件：`data/logs/tests/backend_20261203_112801.json`（含客户端自清理）。
说明：`capture-to-approval` 是**条件用例**，仅当本轮 LLM 回复触发新沉淀（`capture.type` 非空）才执行。11:21 那轮 `capture: null` 自然跳过记 25/25，11:28 重跑触发沉淀记 26/26，**两轮均 0 失败**，用例数波动非回归。
