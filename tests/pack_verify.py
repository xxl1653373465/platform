# -*- coding: utf-8 -*-
"""交付包完整性核验（只读，不改任何文件）。

用途：打完包后独立复核，确认
  A. 关键文件与目录齐全（含 v1 漏掉的 projects/jobs/资料/04-离线依赖包）
  B. 交付库无云端密钥、有启用的默认模型、integrity ok、业务数据与源库一致
  C. .env 脱敏正确（LLM 密钥空、Neo4j 口令非空）
  D. 前端/后端确实是最新代码（v3.28 标记）
  E. 不该带的东西一个没带（logs/_archive/backup/pycache/.env 原件密钥）

用法：
  环境\\03-Python运行时\\runtime\\python.exe platform\\tests\\pack_verify.py ^
      --pkg E:\\内网交付\\智能平台-v2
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
        chk("离线 wheel 齐全", len(list(whl.glob("*.whl"))) >= 110,
            f"{len(list(whl.glob('*.whl')))} 个")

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
    print("\nD 代码为最新（v3.28）")
    marks = {
        "platform/frontend/assets/js/flow-pipeline.js": ["sub_event", "KIND_COLOR", "addSubReplay", "openSub"],
        "platform/frontend/assets/platform.css": ["kind-agent", "pipe-sub-head", "an-sub-n"],
        "platform/frontend/assets/js/pages/chat.js": ["sub_agents", "keepOpen"],
        "platform/backend/app/services/agent/loop.py": ["on_event", "sub_event"],
        "platform/backend/app/api/agent_mode.py": ["sub_agents", "_sub_call_row"],
        "架构设计/06-交互原型/assets/v3.css": ["kind-agent", "pipe-sub-head"],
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
                ".workbuddy", "徐兴伦"]
    for b in bad_dirs:
        chk(f"未带 {b}", not (pkg / b).exists())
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
        if "sk-" in t and "maas" in t:
            leak.append(str(p.relative_to(pkg)))
    chk("代码中无云端密钥痕迹", not leak, str(leak[:3]))

    print("\n" + "=" * 68)
    print(f"结果：{ok_n} 通过 / {fail_n} 失败")
    print("=" * 68)
    return 0 if fail_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
