# -*- coding: utf-8 -*-
"""单目录自包含交付包完整性核验（只读，不修改任何文件）。

用法：
  runtime\\python\\python.exe tests\\pack_verify.py --pkg ..\\cfd-platform-release [--expect-root D:\\cfd-platform]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ok_n = fail_n = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global ok_n, fail_n
    if cond:
        ok_n += 1
        print(f"  [OK]   {name}" + (f"  {extra}" if extra else ""))
    else:
        fail_n += 1
        print(f"  [FAIL] {name}" + (f"  {extra}" if extra else ""))


def counts(db: Path) -> dict:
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--expect-root", default="")
    a = ap.parse_args()
    pkg = Path(a.pkg).resolve()
    if not pkg.exists():
        print("交付包不存在：", pkg)
        return 1

    print("=" * 68)
    print("单目录自包含包核验：", pkg)
    print("=" * 68)

    bi_path = pkg / "BUILD_INFO.json"
    bi = json.loads(bi_path.read_text(encoding="utf-8")) if bi_path.exists() else {}
    mode = bi.get("mode", "full")

    print("\nA 关键内容齐全")
    must = [
        "启动平台.bat",
        "停止平台.bat",
        "backend/app/main.py",
        "backend/app/core/config.py",
        "backend/app/core/relocate.py",
        "backend/gridstar_mcp/server.py",
        "backend/app/services/skill_pkg.py",
        "backend/app/api/mcp_gateway.py",
        "frontend/index.html",
        "builtin_skills",
        "scripts/start_all.bat",
        "scripts/stop_all.bat",
        ".env",
        "runtime/python/python.exe",
        "runtime/models/bge-small-zh-v1.5/model.onnx",
        "data/milvus/milvus_lite.db",
        "data/platform.db",
        "data/knowledge",
        "data/skills",
        "data/demo",
        "data/docs",
        "BUILD_INFO.json",
        "落地说明.md",
    ]
    if mode == "full":
        must.extend(["runtime/wheels", "runtime/neo4j/启动Neo4j.bat"])
    for m in must:
        chk(m, (pkg / m).exists())

    print("\nB 交付库安全与完整性")
    db = pkg / "data/platform.db"
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    cur = con.cursor()
    chk("integrity_check", cur.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    keys = [r[0] or "" for r in cur.execute("SELECT api_key FROM llm_provider")]
    chk("云端 api_key 已全部清空", all(not k.strip() for k in keys), f"{len(keys)} 个服务商")
    d = cur.execute("SELECT api_model FROM llm_model WHERE kind='chat' AND enabled=1 AND is_default=1").fetchall()
    chk("有启用的默认 chat 模型", len(d) == 1, d[0][0] if d else "")
    con.close()

    if (ROOT / "data/platform.db").exists():
        src_c, pkg_c = counts(ROOT / "data/platform.db"), counts(db)
        for t, v in src_c.items():
            if t in ("chat_session", "chat_message"):
                chk(f"{t} 非空", (pkg_c[t] or 0) > 0, f"源 {v} / 包 {pkg_c[t]}")
            else:
                chk(f"{t} 与源库一致", v == pkg_c[t], f"源 {v} / 包 {pkg_c[t]}")

    print("\nC .env 脱敏")
    env = (pkg / ".env").read_text(encoding="utf-8-sig")
    kv = dict(ln.split("=", 1) for ln in env.splitlines()
              if ln.strip() and not ln.strip().startswith("#") and "=" in ln)
    chk("LLM_API_KEY 为空", not kv.get("LLM_API_KEY", "").strip())
    chk("LLM_BASE_URL 为占位", "REPLACE-WITH-INTRANET" in kv.get("LLM_BASE_URL", ""))
    chk("NEO4J_PASSWORD 非空", bool(kv.get("NEO4J_PASSWORD", "").strip()))

    print("\nD 特性与排除项确认")
    chk("BUILD_INFO 特性自检通过", bi.get("feature_check_ok") is True)
    for b in ("data/logs", "data/_archive", "backend/__pycache__", ".ruff_cache", ".git"):
        chk(f"未带 {b}", not (pkg / b).exists())
    wal = list((pkg / "data").glob("*.db-wal")) + list((pkg / "data").glob("*.db-shm"))
    chk("未带 WAL/SHM 散文件", not wal)

    if a.expect_root:
        print("\nF 路径重定位生效")
        path_cols = [
            ("mesh_artifact_version", "dir"), ("mesh_task", "model_path"),
            ("ingest_file", "raw_path"), ("skill", "source_path"),
        ]
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        cur = con.cursor()
        old = str(ROOT)
        residue = []
        for t, c in path_cols:
            try:
                n_old = cur.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" LIKE ?', (old + "%",)).fetchone()[0]
                if n_old:
                    residue.append(f"{t}.{c}:{n_old}")
            except sqlite3.OperationalError:
                continue
        con.close()
        chk("白名单路径列无旧根残留", not residue, str(residue))

    print("\n" + "=" * 68)
    print(f"结果：{ok_n} 通过 / {fail_n} 失败")
    print("=" * 68)
    return 0 if fail_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
