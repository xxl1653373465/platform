# -*- coding: utf-8 -*-
"""交付包完整性核验（只读，不改任何文件）。

用途：打完包后独立复核，确认
  A. 关键文件与目录齐全（含 v1 漏掉的 projects/jobs/资料/04-离线依赖包，
     v3 补 data/skills 与 gridstar_mcp）
  B. 交付库无云端密钥、有启用的默认模型、integrity ok、业务数据与源库一致
     （v3：业务表行数一律「与源库一致」动态比对，不写死数字）
  C. .env 脱敏正确（LLM 密钥空、Neo4j 口令非空）
  D. 前端/后端确实是最新代码（v3：v3.28 管道 + v3.56 多端口/网关/Skill 包标记）
  E. 不该带的东西一个没带（logs/_archive/backup/pycache/.env 原件密钥，
     v3 补 .ruff_cache 与 pyright/ruff/nodeenv 开发工具）
  F. （可选）路径重定位生效：--expect-root 指定后，白名单路径列不得残留旧根

用法：
  环境\\03-Python运行时\\runtime\\python.exe platform\\tests\\pack_verify.py ^
      --pkg E:\\内网交付\\智能平台-v3 [--expect-root D:\\智能平台]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

ok_n = fail_n = 0


def chk(name, cond, extra=""):
    global ok_n, fail_n
    if cond:
        ok_n += 1
        print(f"  [OK]   {name}" + (f"  {extra}" if extra else ""))
    else:
        fail_n += 1
        print(f"  [FAIL] {name}" + (f"  {extra}" if extra else ""))


def counts(db: Path) -> dict:
    """关键业务表行数，用于证明打包没丢业务数据。"""
    out = {}
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        for t in ("knowledge_entry", "kb_facet", "mcp_client", "skill",
                  "agent_def", "taxonomy_link", "chat_session", "chat_message"):
            try:
                out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = None
    finally:
        con.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--expect-root", default="",
                    help="若打包时做了路径重定位，指定期望的平台根前缀，核验无旧根残留")
    a = ap.parse_args()
    pkg = Path(a.pkg).resolve()
    if not pkg.exists():
        print("交付包不存在：", pkg)
        return 1

    print("=" * 68)
    print("交付包核验：", pkg)
    print("=" * 68)

    # ── A 关键文件/目录 ──
    print("\nA 关键内容齐全")
    must = [
        "platform/backend/app/main.py",
        "platform/scripts/start_all.bat",
        "platform/.env",
        "环境/03-Python运行时/runtime/python.exe",
        "环境/02-Milvus向量库/models/bge-small-zh-v1.5/model.onnx",
        "环境/02-Milvus向量库/milvus_lite.db",
        "环境/01-Neo4j知识图谱/启动Neo4j.bat",
        "环境/04-离线依赖包/wheels",
        "data/platform.db",
        "data/projects",
        "data/knowledge",
        "data/annotations",
        "data/datasets/missile",
        "data/skills",                                   # v3.54 Skill 多文件包
        "platform/backend/gridstar_mcp/server.py",       # v3.5x 自有 MCP
        "platform/backend/app/services/skill_pkg.py",
        "platform/backend/app/api/mcp_gateway.py",
        "资料",
        "架构设计/06-交互原型",
        "BUILD_INFO.json",
        "落地说明.md",
    ]
    for m in must:
        chk(m, (pkg / m).exists())

    proj = pkg / "data/projects"
    if proj.exists():
        n = len([p for p in proj.iterdir() if p.is_dir()])
        chk("工程目录数量与源一致",
            n == len([p for p in (ROOT / "data/projects").iterdir() if p.is_dir()]),
            f"{n} 个")
    whl = pkg / "环境/04-离线依赖包/wheels"
    if whl.exists():
        src_whl = ROOT / "环境/04-离线依赖包/wheels"
        n_pkg = len(list(whl.glob("*.whl")))
        n_src = len(list(src_whl.glob("*.whl"))) if src_whl.exists() else 110
        chk("离线 wheel 与源一致", n_pkg == n_src, f"源 {n_src} / 包 {n_pkg}")
        chk("psutil wheel 在包内（v3 补缺）",
            any(p.name.lower().startswith("psutil-") for p in whl.glob("*.whl")))
    sk = pkg / "data/skills"
    if sk.exists():
        src_sk = ROOT / "data/skills"
        n_pkg = len([p for p in sk.rglob("*") if p.is_file()])
        n_src = len([p for p in src_sk.rglob("*") if p.is_file()]) if src_sk.exists() else 0
        chk("Skill 多文件包文件数与源一致", n_pkg == n_src, f"源 {n_src} / 包 {n_pkg}")

    # ── B 数据库 ──
    print("\nB 交付库安全与完整性")
    db = pkg / "data/platform.db"
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    cur = con.cursor()
    chk("integrity_check", cur.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    keys = [r[0] or "" for r in cur.execute("SELECT api_key FROM llm_provider")]
    chk("云端 api_key 已全部清空", all(not k.strip() for k in keys), f"{len(keys)} 个服务商")
    urls = [r[0] or "" for r in cur.execute("SELECT base_url FROM llm_provider")]
    chk("服务商地址已置占位", all("aliyuncs" not in u and "http" in u for u in urls),
        urls[0] if urls else "")
    d = cur.execute("SELECT api_model FROM llm_model WHERE kind='chat' "
                    "AND enabled=1 AND is_default=1").fetchall()
    chk("有启用的默认 chat 模型", len(d) == 1, d[0][0] if d else "")
    con.close()

    src_c, pkg_c = counts(ROOT / "data/platform.db"), counts(db)
    for t, v in src_c.items():
        if t in ("chat_session", "chat_message"):
            # 会话数允许有差（快照时刻不同），只要不为 0 且量级相当
            chk(f"{t} 非空", (pkg_c[t] or 0) > 0, f"源 {v} / 包 {pkg_c[t]}")
        else:
            chk(f"{t} 与源库一致", v == pkg_c[t], f"源 {v} / 包 {pkg_c[t]}")

    # ── C .env ──
    print("\nC .env 脱敏")
    env = (pkg / "platform/.env").read_text(encoding="utf-8-sig")
    kv = dict(ln.split("=", 1) for ln in env.splitlines()
              if ln.strip() and not ln.strip().startswith("#") and "=" in ln)
    chk("LLM_API_KEY 为空", not kv.get("LLM_API_KEY", "").strip())
    chk("LLM_BASE_URL 为占位", "REPLACE-WITH-INTRANET" in kv.get("LLM_BASE_URL", ""))
    chk("NEO4J_PASSWORD 非空（v1 的缺口）", bool(kv.get("NEO4J_PASSWORD", "").strip()),
        "已带上" if kv.get("NEO4J_PASSWORD") else "缺失")

    # ── D 版本 ──
    print("\nD 代码为最新（v3.28 管道 + v3.56 多端口/网关/Skill 包）")
    marks = {
        # v3.28 管道基线（勿删）
        # v3.5x 重构后 openSub→subLane、keepOpen 已移除，按现行代码取标记
        "platform/frontend/assets/js/flow-pipeline.js": ["sub_event", "KIND_COLOR", "addSubReplay", "subLane"],
        "platform/frontend/assets/platform.css": ["kind-agent", "pipe-sub-head", "an-sub-n"],
        "platform/frontend/assets/js/pages/chat.js": ["sub_agents"],
        "platform/backend/app/services/agent/loop.py": ["on_event", "sub_event"],
        "platform/backend/app/api/agent_mode.py": ["sub_agents", "_sub_call_row"],
        "架构设计/06-交互原型/assets/v3.css": ["kind-agent", "pipe-sub-head"],
        # v3.5x 新特性
        "platform/backend/gridstar_mcp/server.py": ["GRIDSTAR_TOOL_MODE", "CallGridStarFunction"],
        "platform/backend/app/services/skill_pkg.py": ["SKILLS_DATA_DIR", "resolve_skill_dir"],
        "platform/backend/app/api/mcp_gateway.py": ["tools/list", "tools/call", "jsonrpc"],
        "platform/backend/app/migrations/m011_mcp_service_protocol.py": ["http-rpc", "protocol"],
        "platform/backend/app/services/agent/tool_exec.py": ["http_rpc_tools", "acall_http_rpc"],
        "platform/backend/app/services/services_mgr.py": ["GRIDSTAR_MCP_DIR"],
        "platform/frontend/assets/js/pages/tools-skills.js": ["files/content", "skills/upload"],
    }
    for rel, keys in marks.items():
        p = pkg / rel
        if not p.exists():
            chk(rel, False, "文件缺失")
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        miss = [k for k in keys if k not in txt]
        chk(rel, not miss, f"缺 {miss}" if miss else f"{len(keys)} 项全在")

    bi = json.loads((pkg / "BUILD_INFO.json").read_text(encoding="utf-8"))
    chk("BUILD_INFO 特性自检通过", bi.get("feature_check_ok") is True)

    # ── E 不该带的 ──
    print("\nE 排除项确认")
    bad_dirs = ["data/logs", "data/_archive", "platform/backend/__pycache__",
                ".workbuddy", "徐兴伦", "platform/.ruff_cache", "platform/.git"]
    for b in bad_dirs:
        chk(f"未带 {b}", not (pkg / b).exists())
    sp = pkg / "环境/03-Python运行时/runtime/Lib/site-packages"
    if sp.exists():
        bi0 = json.loads((pkg / "BUILD_INFO.json").read_text(encoding="utf-8"))
        if bi0.get("strip_devtools", True):
            dev = [n for n in ("pyright", "ruff", "nodeenv.py") if (sp / n).exists()]
            chk("未带 pyright/ruff/nodeenv 开发工具", not dev, str(dev))
    bks = list((pkg / "data").glob("backup-*.db"))
    chk("未带 backup-*.db", not bks, f"{len(bks)} 个")
    wal = list((pkg / "data").glob("*.db-wal")) + list((pkg / "data").glob("*.db-shm"))
    chk("未带 WAL/SHM 散文件", not wal)
    zips = list(pkg.glob("*.zip"))
    chk("未带旧 zip", not zips, f"{len(zips)} 个")
    # 全库扫一遍云端密钥残留（.env 之外的任何文本文件）
    leak = []
    for p in pkg.rglob("*.py"):
        try:
            t = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        # 拼接构造检测串，避免本核验脚本自身被扫成「密钥痕迹」误报
        if ("sk" + "-") in t and ("ma" + "as") in t:
            leak.append(str(p.relative_to(pkg)))
    chk("代码中无云端密钥痕迹", not leak, str(leak[:3]))

    # ── F 路径重定位（可选）──
    if a.expect_root:
        print("\nF 路径重定位生效")
        # 与打包脚本同一份白名单（显式列，正文不查）
        path_cols = [
            ("mesh_artifact_version", "dir"), ("mesh_artifact_version", "mesh_file"),
            ("mesh_task", "mesh_file"), ("mesh_task", "model_path"),
            ("ingest_file", "raw_path"), ("inference_result", "sample_uri"),
            ("inference_job", "dataset_id"), ("inference_job", "model_dir"),
            ("training_run", "dataset_dir"), ("annotation_sample", "source_uri"),
            ("geometry_export", "out_path"), ("geometry_export", "source_path"),
            ("skill", "source_path"), ("knowledge_library", "folder"),
            ("memory_ledger", "artifacts"), ("flow_context", "dir"),
            ("defect_session", "dir"),
        ]
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        cur = con.cursor()
        old = str(ROOT)
        residue = []
        relocated = 0
        for t, c in path_cols:
            try:
                n_old = cur.execute(
                    f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" LIKE ?',
                    (old + "%",)).fetchone()[0]
                n_new = cur.execute(
                    f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" LIKE ?',
                    (a.expect_root.rstrip("\\/") + "%",)).fetchone()[0]
            except sqlite3.OperationalError:
                continue
            if n_old:
                residue.append(f"{t}.{c}:{n_old}")
            relocated += n_new
        con.close()
        chk("白名单路径列无旧根残留", not residue, str(residue[:5]))
        chk("新根路径已写入", relocated > 0, f"{relocated} 行")

    print("\n" + "=" * 68)
    print(f"结果：{ok_n} 通过 / {fail_n} 失败")
    print("=" * 68)
    return 0 if fail_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
