"""Schema 版本化迁移离线回归（不碰生产库、不走 LLM、不发 HTTP、不依赖 Milvus）。

用临时 SQLite 文件验证三件事：
  T1 全新库：全部已登记迁移按序应用，user_version=登记表最大编号，基线表与增量列齐全。
  T2 幂等重放：再跑一遍不报错、版本与 schema 不变。
  T3 存量老库：基线 + 部分手工补丁 + 遗留脏数据 → 重放后数据修复生效、
     列补齐、版本戳补盖（模拟线上 platform.db 首次接入迁移机制的场景）。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\migrations_check.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import SCHEMA                      # noqa: E402
from app.migrations import run_migrations, _registry  # noqa: E402

# 期望版本从迁移登记表推导，**不要写死数字**：每加一个迁移就改断言必然漏改
# （m004 落地时这里还写着 3，导致 4 项长期误报失败）。
LATEST = max(m.VERSION for m in _registry())

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def cols(c, table):
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def tables(c):
    return {r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def version(c):
    return c.execute("PRAGMA user_version").fetchone()[0]


def check_schema_complete(c, tag):
    need_tables = {"role", "user", "mesh_task", "mesh_stage", "knowledge_library",
                   "kb_chunk", "skill", "tool", "mcp_client", "agent_def",
                   "chat_session", "session_memory", "defect_round", "defect_manual_fix"}
    missing = need_tables - tables(c)
    rec(f"{tag}: 基线表齐全", not missing, f"缺 {missing}")
    expect_cols = {
        "part_session": {"dir", "selected_json", "checked_json", "files_json",
                         "round", "batch_json", "log_json"},
        "flow_context": {"loopback", "loop_reason", "review"},
        "knowledge_entry": {"nature", "discipline", "stage", "defect",
                            "method_code", "outcome"},
        "skill": {"content", "steps_json", "source", "source_path", "enabled",
                  "version", "tags", "updated_at"},
        "mcp_client": {"description", "enabled", "updated_at", "disabled_tools_json"},
        "tool": {"category", "tags", "source", "updated_at", "remote_name"},
        "knowledge_library": {"domain", "embed_model", "chunk_strategy", "chunk_size",
                              "chunk_overlap", "vector_store", "storage_type",
                              "rerank_model", "retrieve_strategy"},
        "agent_def": {"rag_mode", "knowledge_libs_json", "memory_enabled", "domain"},
        "chat_session": {"context_summary"},
        "kb_chunk": {"embed_model"},
    }
    for t, need in expect_cols.items():
        missing = need - cols(c, t)
        rec(f"{tag}: {t} 增量列齐全", not missing, f"缺 {missing}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="mig_check_"))

    # ---- T1 全新库 ----
    c1 = sqlite3.connect(str(tmp / "fresh.db"))
    c1.row_factory = sqlite3.Row
    v = run_migrations(c1)
    rec(f"T1: user_version={LATEST}", v == LATEST, f"实际 {v}")
    check_schema_complete(c1, "T1")
    idx = {r[0] for r in c1.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    rec("T1: session_memory 索引", "idx_sess_mem" in idx)

    # ---- T2 幂等重放 ----
    before = {r[0] for r in c1.execute("SELECT name FROM sqlite_master")}
    v2 = run_migrations(c1)
    after = {r[0] for r in c1.execute("SELECT name FROM sqlite_master")}
    rec("T2: 重放版本不变", v2 == LATEST, f"实际 {v2}")
    rec("T2: 重放 schema 不变", before == after)
    c1.close()

    # ---- T3 存量老库（基线 + 部分手工补丁 + 脏数据）----
    c3 = sqlite3.connect(str(tmp / "legacy.db"))
    c3.row_factory = sqlite3.Row
    c3.executescript(SCHEMA)
    # 模拟历史手工补丁只打了一部分（基线可能已含部分列，动态探测后补，避免重复列报错）
    for t, col, ddl in (("knowledge_library", "chunk_strategy", "TEXT DEFAULT 'semantic'"),
                        ("mcp_client", "description", "TEXT"),
                        ("kb_chunk", "embed_model", "TEXT DEFAULT 'local-bge'")):
        if col not in cols(c3, t):
            c3.execute(f"ALTER TABLE {t} ADD COLUMN {col} {ddl}")
    # 遗留脏数据：MF-* 误写轮次 / 随机主键轮次 / 带前缀版本号
    c3.execute("INSERT INTO defect_round(round_id,round,note,created_at) "
               "VALUES('MF-1',1,'人工修复 a.stp · 孔洞/缝隙 · 补孔/缝合；测试备注','2026-01-01')")
    c3.execute("INSERT INTO defect_round(round_id,round,note,created_at) "
               "VALUES('dr-abc',2,'x','2026-01-01')")
    c3.execute("INSERT INTO defect_round(round_id,round,note,created_at) "
               "VALUES('dr-r2',2,'y','2026-01-01')")
    c3.execute("INSERT INTO base_model(model_id,name,version) VALUES('DF-hole','孔洞','DF-hole:v1.4')")
    c3.commit()
    v3 = run_migrations(c3)
    rec(f"T3: 老库补盖版本戳={LATEST}", v3 == LATEST, f"实际 {v3}")
    check_schema_complete(c3, "T3")
    rounds = [r[0] for r in c3.execute("SELECT round_id FROM defect_round")]
    rec("T3: 遗留轮次清理只留 dr-r%", rounds == ["dr-r2"], f"实际 {rounds}")
    mf = c3.execute("SELECT file,type,methods_json FROM defect_manual_fix "
                    "WHERE fix_id='MF-1'").fetchone()
    rec("T3: MF-* 搬移保留人工修复",
        mf is not None and mf[0] == "a.stp" and mf[1] == "hole",
        f"实际 {tuple(mf) if mf else None}")
    ver = c3.execute("SELECT version FROM base_model WHERE model_id='DF-hole'").fetchone()[0]
    rec("T3: base_model 版本归一", ver == "v1.4", f"实际 {ver}")
    # 老库重放幂等
    v3b = run_migrations(c3)
    rec("T3: 老库重放幂等", v3b == LATEST, f"实际 {v3b}")
    c3.close()

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("迁移机制回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
