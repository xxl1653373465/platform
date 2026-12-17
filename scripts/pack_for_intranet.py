# -*- coding: utf-8 -*-
"""内网迁移一键打包 v3（只读源目录，产出到指定输出目录）。

═══════════════════════════════════════════════════════════════════════════
v3 修订（2026-12-14，代码已从 v3.28 迭代到 v3.56 后的适配）
═══════════════════════════════════════════════════════════════════════════
 1. **白名单补 data/skills/**：v3.54 起 Skill 多文件包目录（skill_pkg.py 的
    SKILLS_DATA_DIR），v2 漏带 → Skill 文件浏览器/在线编辑全空。
 2. **交付库路径重定位**（--target-root / --gs-root）：库内 20+ 个路径列存的是
    本机绝对路径（mesh_artifact_version.dir、ingest_file.raw_path、
    inference_result.sample_uri 等 4 万余行），换盘/换目录后 tasks.py 直接
    Path(...) 落空 → 产物 404。v3 按**显式列白名单**做前缀替换，
    正文列（chat_message.content / kb_chunk.text / knowledge_entry.summary）
    一律不碰。不指定 --target-root 则保持原路径并给出醒目提示。
 3. **特性自检升级到 v3.56**：新增 gridstar_mcp/server.py、skill_pkg.py、
    mcp_gateway.py、m011 迁移、tool_exec.py(http-rpc)、tools-skills.js 标记，
    打出旧代码不再误报 OK。
 4. **排除开发期产物**：.ruff_cache/.mypy_cache 进排除名单；runtime 内
    pyright/ruff/nodeenv（约 30MB，纯开发工具，后端零 import）默认剔除
    （--keep-devtools 可保留）。filelock/platformdirs 是 huggingface_hub
    的运行时依赖，**不能剔**。
 5. **依赖体检**：对照 platform/requirements.txt 检查离线 wheel 缺失与
    版本漂移，结果写进 BUILD_INFO.json 与落地说明.md。
    （psutil wheel 已于 12-14 补入 04-离线依赖包。）

═══════════════════════════════════════════════════════════════════════════
v2 重写缘由（v1 的 7 个真实缺口，全部实地核查过，设计沿用）

═══════════════════════════════════════════════════════════════════════════
为什么重写（v1 的 7 个真实缺口，全部实地核查过）
═══════════════════════════════════════════════════════════════════════════
 1. **漏打 data/projects/**  → 138 个工程的网格产物、mesh-report.md、quality.json
    全没带。内网打开「任务状态 / 结果质量」页会一片空白（tasks.py 直接读这个目录）。
 2. **漏打 data/jobs/**      → 作业目录缺失。
 3. **漏打 资料/**           → 缺陷定义原始 xlsx（业务口径来源）没带。
 4. **漏打 环境/04-离线依赖包** → 112 个 wheel。目标机若想用自己的 Python 就没法装。
 5. **不带 .env 导致 Neo4j 密码丢失** → v3.30 起密码**只存 .env**，源码已无默认值。
    v1 整个跳过 .env，结果交付包里 NEO4J_PASSWORD='' → 图谱必然连不上、静默降级。
    v2 改为**生成脱敏 .env**：LLM 密钥清空 + 地址占位，Neo4j 密码保留（本地库口令，
    不是云端密钥，且必须与 01-Neo4j 环境包内的口令一致）。
 6. **WAL 未合并**           → platform.db-wal 有 4MB 未落盘事务，v1 把 -wal/-shm
    列入排除名单直接丢掉 → **交付库可能少最近一批写入**。v2 用 SQLite backup API
    做一致性快照（自动含 WAL 内容），再 VACUUM 压缩。
 7. **没有版本戳**           → 打完不知道是不是最新代码。v2 写 BUILD_INFO.json，
    记录构建时间、关键文件指纹、v3.28 特性标记自检结果。

设计原则（沿用 v1，不变）
  * **白名单**拷贝，不是「全拷再删」；
  * 源目录**只读**，绝不修改/删除任何原始文件（数据库也是只读方式打开）；
  * 目标已存在同名文件默认跳过（可 --force 覆盖），不做任何删除操作。

═══════════════════════════════════════════════════════════════════════════
用法（用平台自带 runtime 跑，无需装任何依赖）
═══════════════════════════════════════════════════════════════════════════
  环境\\03-Python运行时\\runtime\\python.exe platform\\scripts\\pack_for_intranet.py ^
      --out E:\\内网交付\\智能平台 --mode full

  --mode full     完整功能（含 Neo4j）                    ← 默认
  --mode mini     最小演示（不含 Neo4j / 离线 wheel / 验收截图）
  --gridstar      额外带上 GridStar 引擎（约 3 GB，真实算网格才需要）
  --lean          精简：跳过单个 >50MB 的大网格产物（默认全带）
  --no-screenshots 不带原型验收截图（164 张 PNG，51MB，纯留档用）
  --target-root   内网落地后的平台根目录（如 D:\\智能平台）。指定后交付库内
                  所有本项目绝对路径自动改写为该前缀；不指定则保持原路径
  --gs-root       内网 GridStar 根目录（如 D:\\GS_Full-20261118174101），
                  改写库内 GS 路径并写入 .env 的 GS_ROOT
  --keep-devtools 保留 runtime 内 pyright/ruff/nodeenv 开发工具（默认剔除）
  --out           输出目录（必填）
  --force         覆盖已存在文件（默认跳过）
  --dry-run       只列清单和体积，不实际拷贝
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]        # E:\气动\智能平台

# ── 白名单 ────────────────────────────────────────────────────────────────
# (相对源路径, 相对目标路径, mini 模式是否也要, 说明)
ITEMS = [
    # 第 1 优先：不拷就跑不起来
    ("platform",                 "platform",                 True,  "平台代码：后端+前端+脚本+探针"),
    ("环境/03-Python运行时",      "环境/03-Python运行时",      True,  "便携 CPython，依赖已装好"),
    ("环境/02-Milvus向量库",      "环境/02-Milvus向量库",      True,  "向量库 + bge-small-zh ONNX"),
    ("data/knowledge",           "data/knowledge",           True,  "知识库上传原件"),
    # 第 2 优先：功能完整性（v1 漏掉的项目已标注 NEW）
    ("data/projects",            "data/projects",            True,  "NEW 工程网格产物/报告/质量"),
    ("data/jobs",                "data/jobs",                True,  "NEW 作业目录"),
    ("data/annotations",         "data/annotations",         True,  "缺陷/部件/网格标注"),
    ("data/datasets",            "data/datasets",            True,  "导弹分部件数据集"),
    ("data/models",              "data/models",              True,  "识别模型登记产物"),
    ("data/geometry",            "data/geometry",            True,  "几何导出"),
    ("data/skills",              "data/skills",              True,  "NEW v3.54 Skill 多文件包（SKILL.md+references）"),
    ("资料",                      "资料",                      True,  "NEW 缺陷定义原始 xlsx"),
    ("环境/04-离线依赖包",         "环境/04-离线依赖包",         False, "离线 wheel（含锁定版本），自备 Python 时用"),
    ("环境/01-Neo4j知识图谱",     "环境/01-Neo4j知识图谱",     False, "Neo4j + JDK（不启则降级 SQLite）"),
    ("环境/README.md",           "环境/README.md",           True,  "环境包总说明"),
    # 文档
    ("架构设计",                  "架构设计",                  True,  "设计文档 + 交互原型"),
    ("任务记录",                  "任务记录",                  True,  "过程记录报告"),
    ("内网迁移打包清单.md",        "内网迁移打包清单.md",        True,  "迁移说明"),
]

# 数据库单独走 backup API，不在 ITEMS 里（见 snapshot_db）
DB_REL = "data/platform.db"

# ── 排除规则 ──────────────────────────────────────────────────────────────
EXCLUDE_DIRS = {
    "__pycache__", ".pytest_cache", "node_modules", ".git",
    "logs", "_archive", ".venv", "venv", ".domtmp",
    ".ruff_cache", ".mypy_cache",          # v3：开发期缓存，纯垃圾
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".log", ".tmp", ".db-shm", ".db-wal"}
# .env 刻意不带原件（含云端密钥），改由 write_env() 生成脱敏版
EXCLUDE_NAMES = {".env", ".DS_Store", "Thumbs.db"}

# 只在 --no-screenshots / mini 时排除
SCREENSHOT_REL = "架构设计/06-交互原型-验收"

# --lean 模式下跳过的大文件阈值
LEAN_THRESHOLD = 50 * 1024 * 1024

# --lean 的**豁免路径前缀**：这些地方再大也必须带，否则平台直接跑不起来。
# 踩过的坑：bge 的 model.onnx 有 94MB，第一版 --lean 把它剔掉了 →
# 核验报「缺失 model.onnx」，知识库检索会全挂。运行时/引擎/模型一律豁免，
# --lean 只该作用于「可再生的业务产物」（如 data/projects 里的大网格）。
LEAN_EXEMPT_PREFIX = (
    "环境/",            # Python 运行时、ONNX 嵌入模型、Neo4j、JDK、wheel
    "platform/",        # 代码本体
)

GS_ROOT_DEFAULT = Path(r"E:\气动\GS_Full-20261118174101")

# ── v3：runtime 内开发期工具剔除名单（后端零 import，纯开发用，约 30MB）──
# 注意：filelock / platformdirs 是 huggingface_hub 的运行时依赖，**绝不能剔**。
RUNTIME_DEVTOOLS_DIRS = {
    "pyright", "pyright-1.1.414.dist-info",
    "ruff", "ruff-0.17.6.dist-info",
    "nodeenv-1.12.0.dist-info",
}
RUNTIME_DEVTOOLS_FILES = {"nodeenv.py"}
RUNTIME_DEVTOOLS_SCRIPTS = {
    "pyright.exe", "pyright-python.exe", "pyright-langserver.exe",
    "pyright-python-langserver.exe", "ruff.exe", "nodeenv.exe",
}

# ── v3：交付库路径重定位的**显式列白名单**（2026-12-14 逐表扫描定案）──
# 只列「值本身就是文件系统路径」的列；正文列（chat_message.content、
# kb_chunk.text、kb_fts、knowledge_entry.summary）即使内嵌路径也一律不碰，
# 否则等于篡改知识内容/聊天记录。inference_job.dataset_id 名字像 id
# 但实际存的是数据集目录绝对路径（65 行），必须带上。
PATH_COLS_PROJ = [
    ("mesh_artifact_version", "dir"),
    ("mesh_artifact_version", "mesh_file"),
    ("mesh_task", "mesh_file"),
    ("ingest_file", "raw_path"),
    ("inference_result", "sample_uri"),
    ("inference_job", "dataset_id"),
    ("inference_job", "model_dir"),
    ("training_run", "dataset_dir"),
    ("annotation_sample", "source_uri"),
    ("geometry_export", "out_path"),
    ("skill", "source_path"),
    ("knowledge_library", "folder"),
    ("memory_ledger", "artifacts"),
]
PATH_COLS_GS = [
    ("mesh_task", "model_path"),
    ("annotation_sample", "source_uri"),
    ("geometry_export", "source_path"),
    ("skill", "source_path"),
    ("flow_context", "dir"),
    ("defect_session", "dir"),
]

# 打完必须存在的关键文件
MUST_HAVE = [
    "platform/backend/app/main.py",
    "platform/backend/app/core/config.py",
    "platform/backend/app/services/agent/loop.py",
    "platform/frontend/index.html",
    "platform/frontend/assets/js/flow-pipeline.js",
    "platform/scripts/start_all.bat",
    "platform/.env",
    "环境/03-Python运行时/runtime/python.exe",
    "环境/02-Milvus向量库/models/bge-small-zh-v1.5/model.onnx",
    "环境/02-Milvus向量库/models/bge-small-zh-v1.5/tokenizer.json",
    "data/platform.db",
    "data/skills",                                   # v3.54 Skill 多文件包
    "platform/backend/gridstar_mcp/server.py",       # v3.5x 自有 MCP 封装
    "platform/backend/app/services/skill_pkg.py",
]

# 版本特性自检：文件 → 必须出现的标记（确认打进去的是最新代码）
# v3：从只认 v3.28 扩到 v3.56（多端口 HTTP-RPC / 动态 MCP 网关 / Skill 多文件包）
FEATURE_MARKS = {
    # v3.27/v3.28 管道（勿删，回归基线）
    "platform/frontend/assets/js/flow-pipeline.js": ["sub_event", "KIND_COLOR", "addSubReplay"],
    "platform/frontend/assets/platform.css": ["kind-agent", "pipe-sub-head"],
    "platform/backend/app/services/agent/loop.py": ["on_event", "sub_event"],
    "platform/backend/app/api/agent_mode.py": ["sub_agents", "_sub_call_row"],
    # v3.5x 新特性
    "platform/backend/gridstar_mcp/server.py": ["GRIDSTAR_TOOL_MODE", "CallGridStarFunction"],
    "platform/backend/app/services/skill_pkg.py": ["SKILLS_DATA_DIR", "resolve_skill_dir"],
    "platform/backend/app/api/mcp_gateway.py": ["tools/list", "tools/call", "jsonrpc"],
    "platform/backend/app/migrations/m011_mcp_service_protocol.py": ["http-rpc", "protocol"],
    "platform/backend/app/services/agent/tool_exec.py": ["http_rpc_tools", "acall_http_rpc"],
    "platform/backend/app/services/services_mgr.py": ["GRIDSTAR_MCP_DIR"],
    "platform/frontend/assets/js/pages/tools-skills.js": ["files/content", "skills/upload"],
}


def human(n: float) -> str:
    """字节数转人类可读。"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def make_ignored(lean: bool, no_shots: bool, rel_root: str = "",
                 strip_devtools: bool = False):
    """构造 shutil.copytree 的 ignore 回调（按本次开关动态生成）。

    rel_root 是本次拷贝项相对源根的路径（如 "data/projects"），
    用于判断 --lean 豁免：环境/ 与 platform/ 下的大文件必须带。
    strip_devtools=True 时剔除 runtime 内 pyright/ruff/nodeenv（v3 新增，
    只在拷贝 03-Python运行时 时传 True；后端零 import，纯开发工具）。
    """
    exempt = rel_root.replace("\\", "/").startswith(LEAN_EXEMPT_PREFIX)

    def ignored(dir_path: str, names: list[str]):
        out = []
        d = Path(dir_path)
        dp = d.as_posix()
        for n in names:
            p = d / n
            if p.is_dir():
                if n in EXCLUDE_DIRS:
                    out.append(n)
                elif no_shots and str(p).replace("\\", "/").endswith(SCREENSHOT_REL):
                    out.append(n)
                elif strip_devtools and dp.endswith("site-packages") \
                        and n in RUNTIME_DEVTOOLS_DIRS:
                    out.append(n)
            elif p.is_file():
                if p.suffix.lower() in EXCLUDE_SUFFIX or n in EXCLUDE_NAMES:
                    out.append(n)
                elif strip_devtools and (
                        (dp.endswith("site-packages") and n in RUNTIME_DEVTOOLS_FILES)
                        or (dp.endswith("Scripts") and n in RUNTIME_DEVTOOLS_SCRIPTS)):
                    out.append(n)
                elif lean and not exempt:
                    try:
                        if p.stat().st_size > LEAN_THRESHOLD:
                            out.append(n)
                    except OSError:
                        pass
        return out
    return ignored


def dir_size(p: Path) -> int:
    """统计目录实际体积（跳过排除目录，与拷贝口径一致）。"""
    total = 0
    for dp, dn, fn in os.walk(p):
        dn[:] = [x for x in dn if x not in EXCLUDE_DIRS]
        for f in fn:
            try:
                total += (Path(dp) / f).stat().st_size
            except OSError:
                pass
    return total


def relocate_paths(d: sqlite3.Connection, target_root: str, gs_root: str) -> dict:
    """v3：把交付库内的本机绝对路径前缀改写为内网落地路径。

    只处理 PATH_COLS_PROJ / PATH_COLS_GS 显式白名单里的列（值本身是路径），
    正文列（chat_message.content / kb_chunk.text / knowledge_entry.summary 等）
    一律不碰。源库只读打开，本函数只写交付库副本。

    替换规则：值以旧根开头（含大小写盘符变体与正/反斜杠变体）才替换前缀，
    其余内容原样保留；不匹配的行一个字节不动。
    """
    stats = {"proj_rows": 0, "gs_rows": 0, "cols": []}
    pairs = []
    if target_root:
        pairs.append((str(ROOT), target_root.rstrip("\\/"), PATH_COLS_PROJ, "proj_rows"))
    if gs_root:
        pairs.append((str(GS_ROOT_DEFAULT), gs_root.rstrip("\\/"), PATH_COLS_GS, "gs_rows"))
    cur = d.cursor()

    def variants_of(root: str):
        """(匹配前缀, 是否正斜杠风格) 列表：盘符大小写 × 斜杠方向。"""
        out = []
        for r in {root, root[0].lower() + root[1:], root[0].upper() + root[1:]}:
            out.append((r, False))
            out.append((r.replace("\\", "/"), True))
        return out

    for old_root, new_root, cols, key in pairs:
        if old_root == new_root:
            continue
        variants = variants_of(old_root)
        for tab, col in cols:
            try:
                # 表可能没有 rowid（WITHOUT ROWID），用主键第一列兜底
                pk = [r[1] for r in cur.execute(f'PRAGMA table_info("{tab}")') if r[5]]
                rid_col = pk[0] if pk else "rowid"
                rows = cur.execute(
                    f'SELECT "{rid_col}", "{col}" FROM "{tab}" WHERE "{col}" IS NOT NULL'
                ).fetchall()
            except sqlite3.OperationalError:
                continue                     # 表/列不存在（旧库兼容）
            n = 0
            for rid, val in rows:
                if not isinstance(val, str):
                    continue
                for v, fwd in variants:
                    if val.startswith(v):
                        # 保持原值的斜杠风格
                        nv = (new_root.replace("\\", "/") if fwd else new_root) \
                             + val[len(v):]
                        cur.execute(
                            f'UPDATE "{tab}" SET "{col}"=? WHERE "{rid_col}"=?',
                            (nv, rid))
                        n += 1
                        break
            if n:
                stats[key] += n
                stats["cols"].append({"table": tab, "column": col, "rows": n})
    d.commit()
    return stats


def snapshot_db(src: Path, dst: Path, target_root: str = "", gs_root: str = "") -> dict:
    """用 SQLite backup API 做一致性快照，再清密钥、预置内网模型、重定位路径。

    为什么不直接 shutil.copy2：
      库处于 WAL 模式，最近的写入还在 -wal 里。直接拷 .db 会**丢掉这批事务**，
      而 v1 又把 -wal 列进排除名单，等于确定性地少数据。
      backup API 会自动把 WAL 内容一并纳入快照，且对源库只读、不加写锁。

    只动 llm_provider / llm_model 与路径白名单列，业务数据行数一行不增减。
    """
    info = {"ok": False, "size": 0, "integrity": "", "tables": 0}
    if not src.exists():
        print("[缺失] 源数据库 %s" % src)
        return info
    dst.parent.mkdir(parents=True, exist_ok=True)

    # 只读打开源库（uri mode=ro），确保绝不写源
    s = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)                      # 一致性快照，含 WAL 中已提交事务
    finally:
        s.close()

    cur = d.cursor()
    try:
        info["integrity"] = cur.execute("PRAGMA integrity_check").fetchone()[0]
        info["tables"] = cur.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]

        row = cur.execute("SELECT provider_id FROM llm_provider LIMIT 1").fetchone()
        if row:
            pid = row[0]
            now = datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()
            # 1) 服务商地址占位 + 清空 api_key（防云端密钥外带）
            cur.execute("UPDATE llm_provider SET base_url=?, api_key='', name=?",
                        ("http://REPLACE-WITH-INTRANET-LLM:8000/v1", "内网大模型（待填地址）"))
            # 2) 原 chat 模型全停用（都指向云端模型名）
            cur.execute("UPDATE llm_model SET enabled=0, is_default=0 WHERE kind='chat'")
            # 3) 预置一个启用的默认 chat 模型，落地只改地址即可用
            cur.execute("DELETE FROM llm_model WHERE model_id='lm-intranet-default'")
            cur.execute(
                "INSERT INTO llm_model(model_id,provider_id,api_model,label,kind,"
                "dimension,context_window,enabled,is_default,created_at,updated_at) "
                "VALUES(?,?,?,?,?,0,0,1,1,?,?)",
                ("lm-intranet-default", pid, "Qwen2.5-32B-Instruct",
                 "内网大模型（默认）", "chat", now, now))
            d.commit()
            print("[安全] 已清云端 api_key，地址置占位，预置 Qwen2.5-32B-Instruct 默认模型")

        # ── v3：路径重定位（只改白名单路径列，正文不碰）──
        if target_root or gs_root:
            rel = relocate_paths(d, target_root, gs_root)
            info["relocate"] = rel
            print("[路径] 已重定位：本项目 %d 行 → %s；GS %d 行 → %s"
                  % (rel["proj_rows"], target_root or "(未指定)",
                     rel["gs_rows"], gs_root or "(未指定)"))
        else:
            info["relocate"] = None
            print("[提示] 未指定 --target-root：库内绝对路径保持本机原样，"
                  "内网若换盘/换目录，产物下载与知识库原件会失效")

        # VACUUM 压缩（22MB → 通常小几 MB），必须在 commit 之后、无事务时执行
        d.execute("VACUUM")
        # 切回 DELETE 日志模式：交付库是静态文件，不需要 WAL。
        # 不切的话 close() 会在交付目录留下 platform.db-wal / -shm 两个散文件
        # （wal 长 0 字节），既难看又会被完整性核验判为残留。
        d.execute("PRAGMA journal_mode=DELETE")
        info["ok"] = True
    except Exception as exc:
        d.rollback()
        print("[警告] 交付库处理失败：%s（请落地后手工在界面改服务商）" % exc)
    finally:
        d.close()

    info["size"] = dst.stat().st_size if dst.exists() else 0
    print("[数据] platform.db 快照 %s，%d 张表，integrity=%s"
          % (human(info["size"]), info["tables"], info["integrity"]))
    return info


def read_neo4j_password() -> str:
    """从源 .env 读 Neo4j 口令。

    这是**本地 Neo4j 库的口令**，不是云端密钥；且必须与 01-Neo4j 环境包内
    gridstar_neo4j.ps1 里的口令一致，否则图谱连不上。所以必须带进交付包。
    读不到时回落到环境包脚本里的默认值。
    """
    env = ROOT / "platform" / ".env"
    if env.exists():
        for raw in env.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line.startswith("NEO4J_PASSWORD="):
                return line.split("=", 1)[1].strip()
    ps1 = ROOT / "环境/01-Neo4j知识图谱/gridstar_neo4j.ps1"
    if ps1.exists():
        for raw in ps1.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            if "$Password" in raw and "=" in raw:
                return raw.split("=", 1)[1].strip().strip("'\"")
    return ""


def write_env(out: Path, mode: str, gs_root: str = "") -> None:
    """生成脱敏 .env（v1 完全不带，导致 Neo4j 密码丢失）。"""
    pwd = read_neo4j_password()
    gs_line = (f"GS_ROOT={gs_root}" if gs_root else
               "# GS_ROOT=E:\\内网交付\\GS_Full-20261118174101")
    lines = [
        "# 内网交付版 .env —— 由 pack_for_intranet.py 自动生成",
        "# 云端密钥已刻意清空，落地后按下面说明填写。",
        "",
        "# ① 内网大模型（OpenAI 兼容网关 / vLLM）",
        "#    ⚠️ 库里已有 provider 记录，程序**读库不读这里**，",
        "#    所以还必须进「工具与服务 → 大模型」把服务商地址改成内网地址。",
        "LLM_BASE_URL=http://REPLACE-WITH-INTRANET-LLM:8000/v1",
        "LLM_API_KEY=",
        "LLM_MODEL=Qwen2.5-32B-Instruct",
        "",
        "# ② Neo4j（本地库口令，须与 环境/01-Neo4j知识图谱 内一致）",
        "NEO4J_URI=bolt://127.0.0.1:7687",
        "NEO4J_USER=neo4j",
        f"NEO4J_PASSWORD={pwd}",
        "",
        "# ③ GridStar 引擎位置（config.py 默认写死本机路径，换路径必须设这里）",
        gs_line,
        "",
    ]
    if mode == "mini":
        lines.insert(-1, "# mini 模式未含 Neo4j，图谱会自动降级到 SQLite 投影层\n")
    p = out / "platform" / ".env"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines), encoding="utf-8")
    print("[配置] 已生成脱敏 platform/.env（Neo4j 口令%s）"
          % ("已带上" if pwd else "**为空，请手工填**"))


def audit_wheels() -> dict:
    """v3：离线 wheel 体检 —— 对照 requirements.txt 查缺失与版本漂移。

    只影响「目标机自备 Python」的场景；用随包 03-Python运行时 则无关。
    结果写进 BUILD_INFO.json 与落地说明，缺失/漂移**不阻断打包**（warning）。
    """
    req_p = ROOT / "platform/requirements.txt"
    whl_dir = ROOT / "环境/04-离线依赖包/wheels"
    report = {"required": [], "missing": [], "drift": [], "wheel_count": 0}
    if not req_p.exists() or not whl_dir.exists():
        return report
    names = [p.name for p in whl_dir.glob("*.whl")]
    report["wheel_count"] = len(names)
    # wheel 文件名规范：{name}-{version}-{...}.whl，name 里 - 换成 _
    # 同名可能存多版本（旧漂移版 + 新精确版并存），**优先精确命中**
    def find_wheel(pkg: str, ver: str):
        norm = pkg.lower().replace("-", "_")
        vers = [n.split("-")[1] for n in names
                if len(n.split("-")) >= 2 and n.split("-")[0].lower() == norm]
        if ver in vers:
            return ver
        return vers[0] if vers else None
    for raw in req_p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        pkg, ver = line.split("==", 1)
        pkg, ver = pkg.strip(), ver.strip()
        report["required"].append(f"{pkg}=={ver}")
        got = find_wheel(pkg, ver)
        if got is None:
            report["missing"].append(f"{pkg}=={ver}")
        elif got != ver:
            report["drift"].append({"pkg": pkg, "required": ver, "wheel": got})
    return report


def write_build_info(out: Path, mode: str, args, copied: list, db_info: dict,
                     wheels: dict) -> dict:
    """写 BUILD_INFO.json：版本戳 + 特性自检，解决「不知道包里是不是最新代码」。"""
    marks = {}
    for rel, keys in FEATURE_MARKS.items():
        p = out / rel
        if not p.exists():
            marks[rel] = {"exists": False, "missing": keys}
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        miss = [k for k in keys if k not in txt]
        marks[rel] = {"exists": True, "missing": miss,
                      "sha256_12": hashlib.sha256(p.read_bytes()).hexdigest()[:12]}

    feat_ok = all(v.get("exists") and not v.get("missing") for v in marks.values())
    info = {
        "built_at": datetime.datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "source_root": str(ROOT),
        "mode": mode,
        "with_gridstar": bool(args.gridstar),
        "lean": bool(args.lean),
        "with_screenshots": not args.no_screenshots and mode != "mini",
        "target_root": args.target_root or "",
        "gs_root": args.gs_root or "",
        "strip_devtools": not args.keep_devtools,
        "items": [{"path": r, "bytes": s} for r, s in copied],
        "total_bytes": sum(s for _, s in copied),
        "database": db_info,
        "feature_check": marks,
        "feature_check_ok": feat_ok,
        "wheels_audit": wheels,
    }
    (out / "BUILD_INFO.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return info


def write_readme(out: Path, mode: str, args, wheels: dict) -> None:
    """在交付包根目录写一份「落地三步走」，避免用户还要回来翻文档。"""
    neo = ("已含 Neo4j，双击 `环境\\01-Neo4j知识图谱\\启动Neo4j.bat` 启用图谱；"
           "不启则自动降级 SQLite 投影，其余功能照常。") if mode == "full" else \
          "mini 模式未含 Neo4j，图谱走 SQLite 投影降级。"
    gs = ("已含 GridStar（与本平台同级目录），真实算网格可用；路径不同时设环境变量 GS_ROOT。"
          if args.gridstar else
          "**未含 GridStar**，网格生成走沙箱演示；要真算需另拷 GS_Full-* 并设 GS_ROOT。")
    txt = f"""# 智能平台 · 内网交付包

构建时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}　模式：{mode}
版本自检与文件指纹见 `BUILD_INFO.json`。

## 落地三步走

### 第 1 步：启动
双击 `platform\\scripts\\start_all.bat`
脚本会自动搜 Python 运行时、建 `C:\\CfdMilvusEnv` 目录联接（绕中文路径）、
起后端（127.0.0.1:8010）、健康检查通过后开浏览器。
**不需要装 Python，不需要联网，不需要 pip install。**

> 已经在跑时脚本只开浏览器不重复起。要重启：先结束占用 8010 的进程，再双击本脚本。

### 第 2 步：改大模型地址（唯一必改项）
进「工具与服务 → 大模型」，把默认服务商的 `base_url` 改成内网地址，
模型名改成内网实际模型名；内网无鉴权时 api_key 留空。

⚠️ **只改 `platform\\.env` 无效** —— 库里已有 provider 记录，程序读库不读 .env。
交付库已预置启用的默认模型 `Qwen2.5-32B-Instruct`，改完地址即可用。

### 第 3 步：验证
在智能问答问一句：
> 请把弹身面网格生成这件事委派给导弹网格智能体去做，让它自己查参数、生成面网格并做最小角检查，最后把结论汇总给我。

应看到执行管道里橙色的子智能体节点展开一条子泳道，内部工具（蓝）、
知识检索（青）、Skill（紫）逐个实时亮起；刷新页面后顺序与状态完全一致。

## 本次打包范围
- 图谱：{neo}
- 引擎：{gs}
- 依赖：{f"已含 04-离线依赖包（{wheels.get('wheel_count', 0)} 个 wheel），目标机若想用自己的 Python 可离线安装"
        if mode == 'full' else 'mini 模式未含离线 wheel，请用随包 03-Python运行时'}
- 工程数据：{'已含全部网格产物' if not args.lean else '精简模式，已跳过单个 >50MB 的大网格文件'}
- Skill 多文件包：已含 data/skills（v3.54+，SKILL.md + references）
- 原型验收截图：{'已含' if (not args.no_screenshots and mode != 'mini') else '未含（纯留档，不影响运行）'}
- 库内路径：{f"已重定位到 {args.target_root}" if args.target_root else
        "**保持打包机原路径**（换盘/换目录后产物下载会失效，重打时加 --target-root）"}
- GridStar 路径：{f"库内 GS 路径已改写为 {args.gs_root}，.env 已设 GS_ROOT" if args.gs_root else
        "库内 GS 路径保持原样；内网若有 GridStar 需设 .env 的 GS_ROOT"}

## 离线 wheel 体检（只影响自备 Python 的场景）
- requirements 锁定 {len(wheels.get('required', []))} 项，wheel 缺失 {len(wheels.get('missing', []))} 项、版本漂移 {len(wheels.get('drift', []))} 项
{chr(10).join('- ⚠️ 缺失：' + m for m in wheels.get('missing', [])) or '- 无缺失'}
{chr(10).join(f"- ⚠️ 漂移：{d['pkg']} 要求 {d['required']}，wheel 是 {d['wheel']}" for d in wheels.get('drift', []))}
> 用随包 `环境\\03-Python运行时` 不受以上影响（运行时内已是锁定版本）。

## 刻意没带的东西
- 云端 LLM api_key（安全，已清空）
- `data/logs/`、`data/_archive/`、各种 `backup-*.db`、`__pycache__`、旧 zip
- `.workbuddy/`（开发过程记忆，与运行无关）
"""
    (out / "落地说明.md").write_text(txt, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="内网迁移一键打包 v3")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--mode", choices=["full", "mini"], default="full")
    ap.add_argument("--gridstar", action="store_true", help="额外带 GridStar 引擎（约 3GB）")
    ap.add_argument("--lean", action="store_true", help="跳过单个 >50MB 的大网格产物")
    ap.add_argument("--no-screenshots", action="store_true", help="不带原型验收截图（51MB）")
    ap.add_argument("--target-root", default="",
                    help="内网落地后的平台根目录，指定后交付库内路径自动重定位")
    ap.add_argument("--gs-root", default="",
                    help="内网 GridStar 根目录，改写库内 GS 路径并写入 .env")
    ap.add_argument("--keep-devtools", action="store_true",
                    help="保留 runtime 内 pyright/ruff/nodeenv（默认剔除，约 30MB）")
    ap.add_argument("--force", action="store_true", help="覆盖已存在文件")
    ap.add_argument("--dry-run", action="store_true", help="只列清单和体积，不拷贝")
    a = ap.parse_args()

    out = Path(a.out).resolve()
    if out == ROOT or ROOT in out.parents:
        print("[错误] 输出目录不能在源项目内部，请指定别处（如 E:\\内网交付\\智能平台）")
        return 1

    no_shots = a.no_screenshots or a.mode == "mini"

    print("=" * 72)
    print("智能平台 · 内网打包 v3")
    print("源目录：", ROOT, "（只读）")
    print("输出到：", out)
    print("模式  ：", a.mode,
          "| GridStar" if a.gridstar else "",
          "| 精简大文件" if a.lean else "",
          "| 不含验收截图" if no_shots else "",
          "| 保留开发工具" if a.keep_devtools else "| 剔除 pyright/ruff/nodeenv")
    if a.target_root:
        print("路径重定位：本项目 →", a.target_root)
    if a.gs_root:
        print("路径重定位：GridStar →", a.gs_root)
    if a.dry_run:
        print("*** DRY-RUN：只算体积，不写任何文件 ***")
    print("=" * 72)

    if not a.dry_run:
        out.mkdir(parents=True, exist_ok=True)

    copied, skipped, missing = [], [], []

    for rel_src, rel_dst, in_mini, desc in ITEMS:
        if a.mode == "mini" and not in_mini:
            skipped.append((rel_src, "mini 不含"))
            continue
        src, dst = ROOT / rel_src, out / rel_dst
        if not src.exists():
            missing.append(rel_src)
            print("[缺失] %s" % rel_src)
            continue
        if a.dry_run:
            sz = src.stat().st_size if src.is_file() else dir_size(src)
            copied.append((rel_src, sz))
            print("[预估] %-26s %10s  %s" % (rel_src, human(sz), desc))
            continue
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists() and not a.force:
                skipped.append((rel_src, "已存在"))
            else:
                shutil.copy2(src, dst)
                copied.append((rel_src, dst.stat().st_size))
                print("[拷贝] %-26s %10s  %s" % (rel_src, human(dst.stat().st_size), desc))
        else:
            if dst.exists() and not a.force:
                skipped.append((rel_src, "已存在，用 --force 覆盖"))
                print("[跳过] %s（已存在）" % rel_src)
                continue
            strip_dev = (not a.keep_devtools) and rel_src == "环境/03-Python运行时"
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=make_ignored(a.lean, no_shots, rel_src, strip_dev))
            sz = dir_size(dst)
            copied.append((rel_src, sz))
            print("[拷贝] %-26s %10s  %s" % (rel_src, human(sz), desc))

    # ── 数据库：一致性快照（含 WAL）+ 清密钥 ──
    if a.dry_run:
        dbsz = (ROOT / DB_REL).stat().st_size if (ROOT / DB_REL).exists() else 0
        wal = ROOT / (DB_REL + "-wal")
        walsz = wal.stat().st_size if wal.exists() else 0
        copied.append((DB_REL, dbsz))
        print("[预估] %-26s %10s  业务库（另有 %s WAL 待合并）"
              % (DB_REL, human(dbsz), human(walsz)))
        db_info = {"ok": True, "size": dbsz, "integrity": "(dry-run)", "tables": 0}
    else:
        db_info = snapshot_db(ROOT / DB_REL, out / DB_REL, a.target_root, a.gs_root)
        copied.append((DB_REL, db_info["size"]))

    # ── GridStar（体积大，且不在项目内）──
    if a.gridstar:
        gs = Path(os.environ.get("GS_ROOT", str(GS_ROOT_DEFAULT)))
        if gs.exists():
            dst = out.parent / gs.name        # 与智能平台同级，符合 GS_ROOT 默认布局
            if a.dry_run:
                print("[预估] GridStar 引擎           %10s" % human(dir_size(gs)))
            elif dst.exists() and not a.force:
                print("[跳过] GridStar 已存在")
            else:
                print("[拷贝] GridStar 引擎（约 3 GB，请耐心等待）…")
                # GridStar 是引擎本体，--lean 一律豁免（否则 exe/dll 被剔掉就没法算）
                shutil.copytree(gs, dst, dirs_exist_ok=True,
                                ignore=make_ignored(False, no_shots, "环境/"))
                print("[完成] GridStar → %s" % dst)
                print("       内网若路径不同，记得设环境变量 GS_ROOT")
        else:
            print("[警告] 未找到 GridStar：%s" % gs)

    if a.dry_run:
        print("\n合计预估 %s（不含 GridStar）" % human(sum(s for _, s in copied)))
        return 0

    # ── 脱敏 .env（v1 完全不带 → Neo4j 密码丢失）──
    write_env(out, a.mode, a.gs_root)

    # ── 离线 wheel 体检（v3，warning 不阻断）──
    wheels = audit_wheels()
    if wheels["missing"]:
        print("[警告] 离线 wheel 缺失：%s（自备 Python 会装不上，随包 runtime 不受影响）"
              % ", ".join(wheels["missing"]))
    if wheels["drift"]:
        print("[警告] wheel 版本漂移 %d 项：%s"
              % (len(wheels["drift"]),
                 ", ".join(f"{d['pkg']} {d['required']}→{d['wheel']}" for d in wheels["drift"])))
    if not wheels["missing"] and not wheels["drift"]:
        print("[依赖] 离线 wheel 与 requirements 完全一致（%d 个 wheel）"
              % wheels["wheel_count"])

    # ── 版本戳 + 落地说明 ──
    info = write_build_info(out, a.mode, a, copied, db_info, wheels)
    write_readme(out, a.mode, a, wheels)

    # ── 核验 ──
    print("\n" + "=" * 72)
    print("关键文件核验")
    print("=" * 72)
    ok = True
    for m in MUST_HAVE:
        p = out / m
        if not p.exists():
            ok = False
        print("  [%s] %s" % ("OK  " if p.exists() else "缺失", m))

    print("\n版本特性自检（确认打进去的是最新代码）")
    for rel, v in info["feature_check"].items():
        if not v.get("exists"):
            ok = False
            print("  [缺失] %s" % rel)
        elif v.get("missing"):
            ok = False
            print("  [旧版] %s 缺 %s" % (rel, v["missing"]))
        else:
            print("  [OK  ] %s  %s" % (rel, v["sha256_12"]))

    total = sum(s for _, s in copied)
    print("\n本次打包 %d 项，合计 %s" % (len(copied), human(total)))
    if skipped:
        print("跳过 %d 项：%s" % (len(skipped), ", ".join(r for r, _ in skipped)))
    if missing:
        print("源缺失 %d 项：%s" % (len(missing), ", ".join(missing)))

    print("\n" + "=" * 72)
    print("落地怎么做（详版见交付包根目录「落地说明.md」）")
    print("=" * 72)
    print("  1) 双击 platform\\scripts\\start_all.bat")
    print("  2) 进「工具与服务 → 大模型」改 base_url 与模型名（只改 .env 无效）")
    print("  3) 问一句委派类问题，验证子智能体子泳道与节点配色")
    print("\n结论：%s" % ("打包完整，可直接搬" if ok else "**有缺失项，请先处理上面的 [缺失]/[旧版]**"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
