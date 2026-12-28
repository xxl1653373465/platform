# -*- coding: utf-8 -*-
"""单目录自包含版 · 内网迁移与分发一键打包工具（只读源项目目录，产出可直接运行的独立包或 .zip）。

架构说明：
  项目已收敛为**单一项目目录自包含架构**：代码（backend/frontend/builtin_skills/pointcloud_server）、
  运行环境（runtime/python、runtime/models、runtime/wheels、runtime/neo4j）与业务数据
  （data/platform.db、data/milvus、data/knowledge、data/skills、data/demo、data/docs 等）
  全部位于同一项目根目录下，且后端启动时内置 `core/relocate.py` 自动完成跨盘符/跨目录路径自愈
  与中文路径 ASCII 目录联接维护——解压到任意路径双击 `启动平台.bat` 即可直接启动。

本工具的额外价值（相比直接右键压缩项目文件夹）：
  1. 使用 SQLite `backup` API 对运行中的 WAL 数据库做原子快照并 VACUUM 压缩；
  2. 自动清除 `llm_provider` 与 `.env` 中的云端 API Key，避免密钥随包外泄；
  3. 自动过滤 `.git`、`__pycache__`、`.ruff_cache`、历史日志、`backup-*.db` 及可选大网格/开发工具；
  4. 支持 `--zip` 一键生成单文件 `.zip` 压缩包，并写出 `BUILD_INFO.json` 与 `落地说明.md`。

用法：
  runtime\\python\\python.exe scripts\\pack_for_intranet.py --out ..\\cfd-platform-release --mode full
  runtime\\python\\python.exe scripts\\pack_for_intranet.py --out ..\\cfd-platform-release --zip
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
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]        # 单一项目根目录（platform/）

# (相对源路径, 相对目标路径, mini 模式是否包含, 说明)
ITEMS = [
    # 核心代码与入口脚本
    ("启动平台.bat",               "启动平台.bat",               True,  "根目录一键启动入口"),
    ("停止平台.bat",               "停止平台.bat",               True,  "根目录一键停止入口"),
    ("requirements.txt",          "requirements.txt",          True,  "依赖版本锁定清单"),
    ("README.md",                 "README.md",                 True,  "项目架构与运维说明"),
    (".env.example",              ".env.example",              True,  "环境变量配置模板"),
    ("backend",                   "backend",                   True,  "FastAPI 后端 + 智能体 + MCP 封装"),
    ("frontend",                  "frontend",                  True,  "零外部依赖原生 ES Module 前端"),
    ("builtin_skills",            "builtin_skills",            True,  "内置 CFD 流程多文件 Skill 规范"),
    ("pointcloud_server",         "pointcloud_server",         True,  "点云数据集管理与推理/训练服务端"),
    ("scripts",                   "scripts",                   True,  "启动/停止/打包/重定位运维脚本"),
    ("tools",                     "tools",                     True,  "能力与冒烟自检工具"),
    ("tests",                     "tests",                     True,  "离线回归与交付核验脚本"),
    # 统一运行环境（runtime/）
    ("runtime/python",            "runtime/python",            True,  "便携 Python 运行时（已预装全部依赖）"),
    ("runtime/models",            "runtime/models",            True,  "本地 bge-small-zh-v1.5 ONNX 模型"),
    ("runtime/wheels",            "runtime/wheels",            False, "离线 .whl 依赖包（扩展/重装备用）"),
    ("runtime/neo4j",             "runtime/neo4j",             False, "本地 Neo4j 5.26 + JDK 21 图谱环境"),
    # 统一业务与向量数据（data/）
    ("data/milvus",               "data/milvus",               True,  "Milvus Lite 向量数据库"),
    ("data/knowledge",            "data/knowledge",            True,  "知识库上传原件与多模态样本图片"),
    ("data/skills",               "data/skills",               True,  "托管的多文件 Skill 包"),
    ("data/demo",                 "data/demo",                 True,  "自包含演示 CAD 数模"),
    ("data/docs",                 "data/docs",                 True,  "几何缺陷分类等业务参考文档"),
    ("data/projects",             "data/projects",             True,  "网格任务工程产物与质量报告"),
    ("data/jobs",                 "data/jobs",                 True,  "异步作业工作目录"),
    ("data/annotations",          "data/annotations",          True,  "缺陷与部件识别标注数据"),
    ("data/datasets",             "data/datasets",             True,  "内置评测与训练数据集"),
    ("data/models",               "data/models",               True,  "平台登记小模型元数据"),
    ("data/geometry",             "data/geometry",             True,  "几何修复导出记录"),
    ("data/part_datasets",        "data/part_datasets",        True,  "分部件本地数据集目录"),
    ("data/part_models",          "data/part_models",          True,  "分部件本地模型目录"),
]

DB_REL = "data/platform.db"

EXCLUDE_DIRS = {
    "__pycache__", ".pytest_cache", "node_modules", ".git",
    "logs", "_archive", ".venv", "venv", ".domtmp",
    ".ruff_cache", ".mypy_cache",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".log", ".tmp", ".db-shm", ".db-wal"}
EXCLUDE_NAMES = {".env", ".DS_Store", "Thumbs.db"}

LEAN_THRESHOLD = 50 * 1024 * 1024
LEAN_EXEMPT_PREFIX = ("runtime/", "backend/", "frontend/", "builtin_skills/", "data/milvus")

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

PATH_COLS_PROJ = [
    ("mesh_artifact_version", "dir"),
    ("mesh_artifact_version", "mesh_file"),
    ("mesh_task", "mesh_file"),
    ("mesh_task", "model_path"),
    ("ingest_file", "raw_path"),
    ("inference_result", "sample_uri"),
    ("inference_job", "dataset_id"),
    ("inference_job", "model_dir"),
    ("training_run", "dataset_dir"),
    ("annotation_sample", "source_uri"),
    ("geometry_export", "out_path"),
    ("geometry_export", "source_path"),
    ("skill", "source_path"),
    ("knowledge_library", "folder"),
    ("memory_ledger", "artifacts"),
    ("flow_context", "dir"),
    ("defect_session", "dir"),
    ("kb_multimodal_item", "image_path"),
]

MUST_HAVE = [
    "启动平台.bat",
    "停止平台.bat",
    "backend/app/main.py",
    "backend/app/core/config.py",
    "backend/app/core/relocate.py",
    "backend/app/services/agent/loop.py",
    "backend/gridstar_mcp/server.py",
    "frontend/index.html",
    "frontend/assets/js/flow-pipeline.js",
    "scripts/launcher.py",
    "scripts/start_all.bat",
    ".env",
    "runtime/python/python.exe",
    "runtime/models/bge-small-zh-v1.5/model.onnx",
    "runtime/models/bge-small-zh-v1.5/tokenizer.json",
    "data/milvus/milvus_lite.db",
    "data/platform.db",
    "data/skills",
    "data/demo",
]

FEATURE_MARKS = {
    "frontend/assets/js/flow-pipeline.js": ["sub_event", "KIND_COLOR", "addSubReplay", "formatSubHandoffDetail"],
    "frontend/assets/platform.css": ["kind-agent", "pipe-sub-head"],
    "backend/app/core/config.py": ["ensure_ascii_dir", "RUNTIME_DIR", "DEMO_DIR"],
    "backend/app/core/relocate.py": ["auto_relocate_if_needed", "PATH_COLS"],
    "backend/app/services/agent/loop.py": ["_build_sub_handoff_context", "sub_event"],
    "backend/app/api/agent_mode.py": ["sub_agents", "_sub_call_row", "memory_sources"],
    "backend/gridstar_mcp/server.py": ["GRIDSTAR_TOOL_MODE", "CallGridStarFunction"],
    "backend/app/services/skill_pkg.py": ["SKILLS_DATA_DIR", "resolve_skill_dir"],
    "backend/app/api/mcp_gateway.py": ["tools/list", "tools/call", "jsonrpc"],
}


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def make_ignored(lean: bool, rel_root: str = "", strip_devtools: bool = False):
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
                elif strip_devtools and dp.endswith("site-packages") and n in RUNTIME_DEVTOOLS_DIRS:
                    out.append(n)
            elif p.is_file():
                if p.suffix.lower() in EXCLUDE_SUFFIX or n in EXCLUDE_NAMES:
                    out.append(n)
                elif n.startswith("backup-before-") and p.suffix.lower() == ".db":
                    out.append(n)
                elif strip_devtools and (
                    (dp.endswith("site-packages") and n in RUNTIME_DEVTOOLS_FILES)
                    or (dp.endswith("Scripts") and n in RUNTIME_DEVTOOLS_SCRIPTS)
                ):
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
    total = 0
    for dp, dn, fn in os.walk(p):
        dn[:] = [x for x in dn if x not in EXCLUDE_DIRS]
        for f in fn:
            try:
                total += (Path(dp) / f).stat().st_size
            except OSError:
                pass
    return total


def relocate_paths(d: sqlite3.Connection, target_root: str) -> dict:
    stats: dict = {"proj_rows": 0, "cols": []}
    if not target_root:
        return stats
    old_root = str(ROOT).rstrip("\\/")
    new_root = target_root.rstrip("\\/")
    if old_root.lower() == new_root.lower():
        return stats

    variants = []
    for r in {old_root, old_root[0].lower() + old_root[1:], old_root[0].upper() + old_root[1:]}:
        variants.append((r.replace("/", "\\"), False))
        variants.append((r.replace("\\", "/"), True))

    cur = d.cursor()
    for tab, col in PATH_COLS_PROJ:
        try:
            pks = [r[1] for r in cur.execute(f'PRAGMA table_info("{tab}")') if r[5]]
            pk_cols = pks if pks else ["rowid"]
            sel_pk = ", ".join(f'"{c}"' for c in pk_cols)
            where_pk = " AND ".join(f'"{c}"=?' for c in pk_cols)
            rows = cur.execute(f'SELECT {sel_pk}, "{col}" FROM "{tab}" WHERE "{col}" IS NOT NULL').fetchall()
        except sqlite3.OperationalError:
            continue
        n = 0
        for r in rows:
            val = r[-1]
            pk_vals = tuple(r[:-1])
            if not isinstance(val, str):
                continue
            for v, fwd in variants:
                if val.startswith(v):
                    tail = val[len(v):]
                    if not tail or tail[0] in ("\\", "/"):
                        nv = (new_root.replace("\\", "/") if fwd else new_root) + tail
                        cur.execute(f'UPDATE "{tab}" SET "{col}"=? WHERE {where_pk}', (nv, *pk_vals))
                        n += 1
                        break
        if n:
            stats["proj_rows"] += n
            stats["cols"].append({"table": tab, "column": col, "rows": n})
    cur.execute(
        "UPDATE app_setting SET v=? WHERE k='last_project_root'",
        (new_root,),
    )
    cur.execute(
        "UPDATE app_setting SET v=? WHERE k='last_data_dir'",
        (str(Path(new_root) / "data"),),
    )
    d.commit()
    return stats


def snapshot_db(src: Path, dst: Path, target_root: str = "") -> dict:
    info: dict = {"ok": False, "size": 0, "integrity": "", "tables": 0}
    if not src.exists():
        print("[缺失] 源数据库 %s" % src)
        return info
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
    finally:
        s.close()

    cur = d.cursor()
    try:
        info["integrity"] = cur.execute("PRAGMA integrity_check").fetchone()[0]
        info["tables"] = cur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]

        row = cur.execute("SELECT provider_id FROM llm_provider LIMIT 1").fetchone()
        if row:
            pid = row[0]
            ts = datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()
            cur.execute(
                "UPDATE llm_provider SET base_url=?, api_key='', name=?",
                ("http://REPLACE-WITH-INTRANET-LLM:8000/v1", "内网大模型（待填地址）"),
            )
            cur.execute("UPDATE llm_model SET enabled=0, is_default=0 WHERE kind='chat'")
            cur.execute("DELETE FROM llm_model WHERE model_id='lm-intranet-default'")
            cur.execute(
                "INSERT INTO llm_model(model_id,provider_id,api_model,label,kind,"
                "dimension,context_window,enabled,is_default,created_at,updated_at) "
                "VALUES(?,?,?,?,?,0,0,1,1,?,?)",
                ("lm-intranet-default", pid, "Qwen2.5-32B-Instruct", "内网大模型（默认）", "chat", ts, ts),
            )
            d.commit()
            print("[安全] 已清空云端 api_key，预置内网默认模型 Qwen2.5-32B-Instruct")

        if target_root:
            rel = relocate_paths(d, target_root)
            info["relocate"] = rel
            print("[路径] 已预重定位 %d 行 → %s" % (rel["proj_rows"], target_root))
        else:
            info["relocate"] = "auto_on_first_boot"
            print("[路径] 启动内置自动重定位（解压到任意目录首次启动自动更新路径列）")

        d.execute("VACUUM")
        d.execute("PRAGMA journal_mode=DELETE")
        info["ok"] = True
    except Exception as exc:
        d.rollback()
        print("[警告] 交付库处理失败：%s" % exc)
    finally:
        d.close()

    info["size"] = dst.stat().st_size if dst.exists() else 0
    print("[数据] platform.db 快照 %s，%d 张表，integrity=%s" % (human(info["size"]), info["tables"], info["integrity"]))
    return info


def read_neo4j_password() -> str:
    env = ROOT / ".env"
    if env.exists():
        for raw in env.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line.startswith("NEO4J_PASSWORD="):
                return line.split("=", 1)[1].strip()
    ps1 = ROOT / "runtime/neo4j/gridstar_neo4j.ps1"
    if ps1.exists():
        for raw in ps1.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            if "$Password" in raw and "=" in raw:
                return raw.split("=", 1)[1].strip().strip("'\"")
    return "GridStar2026"


def write_env(out: Path, mode: str, gs_root: str = "") -> None:
    pwd = read_neo4j_password()
    gs_line = f"GS_ROOT={gs_root}" if gs_root else "# GS_ROOT=D:\\GridStar\\GS_Full"
    lines = [
        "# 平台运行配置（脱敏交付版，所有项目内目录均自动按相对路径解析，无需手填）",
        "",
        "# 1. 大模型网关（首次启动后也可直接在界面「07 工具与服务 → 大模型配置」中修改）",
        "LLM_BASE_URL=http://REPLACE-WITH-INTRANET-LLM:8000/v1",
        "LLM_API_KEY=",
        "LLM_MODEL=Qwen2.5-32B-Instruct",
        "",
        "# 2. 本地 Neo4j 图谱（未启动 Neo4j 时自动无感降级到 SQLite 图谱投影）",
        "NEO4J_URI=bolt://127.0.0.1:7687",
        "NEO4J_USER=neo4j",
        f"NEO4J_PASSWORD={pwd}",
        "",
        "# 3. 可选外部 GridStar 桌面引擎根目录（也可以直接放入 runtime/gridstar 自动识别）",
        gs_line,
        "",
    ]
    if mode == "mini":
        lines.append("# mini 模式未含 Neo4j，图谱自动使用 SQLite 投影层\n")
    (out / ".env").write_text("\n".join(lines), encoding="utf-8")
    print("[配置] 已生成脱敏 .env")


def audit_wheels() -> dict:
    req_p = ROOT / "requirements.txt"
    whl_dir = ROOT / "runtime/wheels"
    report: dict = {"required": [], "missing": [], "drift": [], "wheel_count": 0}
    if not req_p.exists() or not whl_dir.exists():
        return report
    names = [p.name for p in whl_dir.glob("*.whl")]
    report["wheel_count"] = len(names)

    def find_wheel(pkg: str, ver: str):
        norm = pkg.lower().replace("-", "_")
        vers = [n.split("-")[1] for n in names if len(n.split("-")) >= 2 and n.split("-")[0].lower() == norm]
        if ver in vers:
            return ver
        return vers[0] if vers else None

    for raw in req_p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        pkg, ver = [x.strip() for x in line.split("==", 1)]
        report["required"].append(f"{pkg}=={ver}")
        got = find_wheel(pkg, ver)
        if got is None:
            report["missing"].append(f"{pkg}=={ver}")
        elif got != ver:
            report["drift"].append({"pkg": pkg, "required": ver, "wheel": got})
    return report


def write_build_info(out: Path, mode: str, args, copied: list, db_info: dict, wheels: dict) -> dict:
    marks = {}
    for rel, keys in FEATURE_MARKS.items():
        p = out / rel
        if not p.exists():
            marks[rel] = {"exists": False, "missing": keys}
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        miss = [k for k in keys if k not in txt]
        marks[rel] = {
            "exists": True,
            "missing": miss,
            "sha256_12": hashlib.sha256(p.read_bytes()).hexdigest()[:12],
        }
    feat_ok = all(v.get("exists") and not v.get("missing") for v in marks.values())
    info = {
        "architecture": "single-directory-self-contained-v4",
        "built_at": datetime.datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "source_root": str(ROOT),
        "mode": mode,
        "lean": bool(args.lean),
        "target_root": args.target_root or "auto_on_boot",
        "gs_root": args.gs_root or "",
        "strip_devtools": not args.keep_devtools,
        "items": [{"path": r, "bytes": s} for r, s in copied],
        "total_bytes": sum(s for _, s in copied),
        "database": db_info,
        "feature_check": marks,
        "feature_check_ok": feat_ok,
        "wheels_audit": wheels,
    }
    (out / "BUILD_INFO.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return info


def write_readme(out: Path, mode: str, args, wheels: dict) -> None:
    txt = f"""# CFD 网格生成智能平台 · 单目录自包含交付包

构建时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}　｜　模式：{mode}

本目录已包含**完整平台代码 + Python 便携运行时 + 全部预装依赖 + 本地 ONNX 向量模型 + Milvus Lite 向量库 + SQLite 业务库 + 演示 CAD 数模**。
解压到任意 Windows 机器、任意盘符或中文路径下均可直接运行，无需安装 Python、无需联网、无需手工重定位路径。

## 一、开箱两步启用

1. **双击根目录 `启动平台.bat`**（自动自检路径、启动后端并打开 `http://127.0.0.1:8010`）；如需同时启动本地 Neo4j 图谱引擎，可执行 `启动平台.bat --neo4j` 或双击 `runtime\\neo4j\\启动Neo4j.bat`。
2. **配置内网大模型地址**：进入页面「`07 工具与服务 → 大模型配置`」，将默认服务商的 `Base URL` 与模型名称改为内网网关地址即可开始对话与多智能体编排。
3. **停止服务**：双击根目录 `停止平台.bat`。

## 二、本次打包摘要
- 运行时：`runtime/python`（便携 Python 3.12）+ `runtime/models/bge-small-zh-v1.5`
- 离线依赖包：{'已含 `runtime/wheels`（' + str(wheels.get('wheel_count', 0)) + ' 个 wheel）' if mode == 'full' else 'mini 模式未含离线 wheel'}
- 知识图谱：{'已含 `runtime/neo4j`（Neo4j 5.26 + JDK 21）' if mode == 'full' else 'mini 模式使用 SQLite 图谱投影'}
- 路径重定位：启动内置 `auto_relocate_if_needed` 自动重定位（换盘符/改目录名自动修复）
"""
    (out / "落地说明.md").write_text(txt, encoding="utf-8")


def build_zip(folder: Path, zip_path: Path) -> int:
    print(f"[压缩] 正在打包单文件压缩包 → {zip_path} ...")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        root_name = folder.name
        for dp, _, fn in os.walk(folder):
            for f in fn:
                fp = Path(dp) / f
                arc = f"{root_name}/{fp.relative_to(folder).as_posix()}"
                zf.write(fp, arcname=arc)
    sz = zip_path.stat().st_size
    print(f"[完成] 压缩包已生成：{zip_path}（{human(sz)}）")
    return sz


def main() -> int:
    ap = argparse.ArgumentParser(description="单目录自包含交付打包工具")
    ap.add_argument("--out", required=True, help="输出目录路径")
    ap.add_argument("--mode", choices=["full", "mini"], default="full")
    ap.add_argument("--gridstar", action="store_true", help="将外部 GridStar 一并打入 runtime/gridstar")
    ap.add_argument("--lean", action="store_true", help="跳过单个 >50MB 的大型工程网格产物")
    ap.add_argument("--no-screenshots", action="store_true", help="兼容旧参数（单目录架构已无冗余截图）")
    ap.add_argument("--target-root", default="", help="可选：预重定位目标路径（不填则首次启动自动重定位）")
    ap.add_argument("--gs-root", default="", help="可选：目标机外部 GridStar 路径")
    ap.add_argument("--keep-devtools", action="store_true", help="保留 pyright/ruff 开发工具")
    ap.add_argument("--zip", action="store_true", help="打包完成后同时生成 <out>.zip 单文件压缩包")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的输出目录文件")
    ap.add_argument("--dry-run", action="store_true", help="仅预估清单与体积，不写文件")
    a = ap.parse_args()

    out = Path(a.out).resolve()
    if out == ROOT or ROOT in out.parents:
        print("[错误] 输出目录不能位于当前项目目录内部，请输出到上级或其它目录")
        return 1

    print("=" * 72)
    print("CFD 智能平台 · 单目录自包含打包")
    print("源项目：", ROOT, "（只读）")
    print("输出到：", out)
    print("模式  ：", a.mode, "| 精简大产物" if a.lean else "", "| 生成 ZIP" if a.zip else "")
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
                skipped.append((rel_src, "已存在"))
                print("[跳过] %s（已存在，加 --force 覆盖）" % rel_src)
                continue
            strip_dev = (not a.keep_devtools) and rel_src == "runtime/python"
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=make_ignored(a.lean, rel_src, strip_dev))
            sz = dir_size(dst)
            copied.append((rel_src, sz))
            print("[拷贝] %-26s %10s  %s" % (rel_src, human(sz), desc))

    if a.dry_run:
        dbsz = (ROOT / DB_REL).stat().st_size if (ROOT / DB_REL).exists() else 0
        copied.append((DB_REL, dbsz))
        print("\n合计预估：%s" % human(sum(s for _, s in copied)))
        return 0

    db_info = snapshot_db(ROOT / DB_REL, out / DB_REL, a.target_root)
    copied.append((DB_REL, db_info["size"]))

    if a.gridstar:
        gs_env = os.environ.get("GS_ROOT", "")
        gs_cand = Path(gs_env) if gs_env else next(ROOT.parent.parent.glob("GS_Full*"), Path(""))
        if gs_cand and gs_cand.is_dir():
            dst_gs = out / "runtime" / "gridstar"
            print("[拷贝] GridStar 引擎 → %s ..." % dst_gs)
            shutil.copytree(gs_cand, dst_gs, dirs_exist_ok=True, ignore=make_ignored(False, "runtime/"))
            copied.append(("runtime/gridstar", dir_size(dst_gs)))

    write_env(out, a.mode, a.gs_root)
    wheels = audit_wheels()
    info = write_build_info(out, a.mode, a, copied, db_info, wheels)
    write_readme(out, a.mode, a, wheels)

    ok = True
    for m in MUST_HAVE:
        if not (out / m).exists():
            ok = False
            print("[缺失关键项] %s" % m)
    if not info["feature_check_ok"]:
        ok = False
        print("[特性自检未全过] 请检查 BUILD_INFO.json")

    if ok and a.zip:
        build_zip(out, out.with_suffix(".zip"))

    print("\n结论：%s（总大小 %s）" % ("打包完成，单目录可直接拷贝/压缩启动" if ok else "存在缺失项，请检查上方输出", human(sum(s for _, s in copied))))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
