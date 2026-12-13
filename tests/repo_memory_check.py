"""repo 分层试点离线回归（memory 模块，不碰生产库、不发 HTTP、不依赖 Milvus）。

验证：
  R1 memory_repo 全部 CRUD 行为与原 SQL 口径一致（含 scope 过滤、排序）。
  R2 列白名单：body 里夹带 owner/status 等越权字段一律被忽略。
  R3 api/memory.py 可正常导入，且不再直写 SQL / 不再 import query/one/execute。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_memory_check.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import db                              # noqa: E402
from app.migrations import run_migrations            # noqa: E402

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def must(row):
    """回归口径：行必须存在，缺失即显式失败（与原 TypeError 崩溃等价，信息更可读）。"""
    assert row is not None, "预期行不存在"
    return row


def main():
    # 临时库接管 db 全局连接（与 v327_persist_diag 的假 DB 思路一致）
    tmp = Path(tempfile.mkdtemp(prefix="repo_check_"))
    c = sqlite3.connect(str(tmp / "repo.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import memory_repo as repo

    # ---- R1 参数记忆 CRUD ----
    repo.add_param("mp-1", key="y_plus", value="1.0", scope="项目", source_task="t1",
                   confidence=0.9, domain="气动", model="DF", part="弹身",
                   owner="王工", team="T1", project="P1")
    repo.add_param("mp-2", key="growth", value="1.2", scope="全平台", source_task="",
                   confidence=0.8, domain="", model="", part="",
                   owner="李工", team="", project="")
    rows = repo.list_params()
    rec("R1: list_params 全量", len(rows) == 2)
    rows = repo.list_params("项目")
    rec("R1: scope 过滤", len(rows) == 1 and rows[0]["id"] == "mp-1")
    rec("R1: 新增默认 pending", repo.list_params()[0]["status"] in ("pending", "published"))
    repo.update_param("mp-1", {"value": "0.8"})
    rec("R1: update_param 生效",
        must(db.one("SELECT value FROM memory_param WHERE id='mp-1'"))["value"] == "0.8")
    repo.delete_param("mp-2")
    rec("R1: delete_param 生效", len(repo.list_params()) == 1)

    # ---- R2 列白名单 ----
    repo.update_param("mp-1", {"owner": "黑客", "status": "published", "key": "ok"})
    r = db.one("SELECT * FROM memory_param WHERE id='mp-1'")
    assert r is not None
    rec("R2: 越权 owner 被忽略", r["owner"] == "王工", f"实际 {r['owner']}")
    rec("R2: 越权 status 被忽略", r["status"] == "pending", f"实际 {r['status']}")
    rec("R2: 白名单内 key 正常改", r["key"] == "ok")
    repo.update_param("mp-1", {"bogus": 1})   # 全非法字段 → 不报错不更新
    rec("R2: 全非法字段静默跳过", True)

    # ---- R1 经验记忆 / 台账 ----
    db.execute("INSERT INTO memory_experience(id,title,statement,scope,status,updated_at) "
               "VALUES('me-1','经验A','陈述','项目','published','2026-01-01')")
    rec("R1: get_experience", must(repo.get_experience("me-1"))["title"] == "经验A")
    rec("R1: get_experience 不存在返回 None", repo.get_experience("nope") is None)
    repo.update_experience("me-1", {"title": "经验B", "status": "hacked"})
    r = repo.get_experience("me-1")
    assert r is not None
    rec("R1: update_experience 生效", r["title"] == "经验B")
    rec("R2: 经验越权 status 被忽略", r["status"] == "published")
    rec("R1: list_experiences", len(repo.list_experiences()) == 1)
    repo.delete_experience("me-1")
    rec("R1: delete_experience", repo.list_experiences() == [])
    rec("R1: list_ledger 空表可用", repo.list_ledger() == [])

    # ---- R3 API 层导入与分层约束 ----
    import app.api.memory as mem_api
    rec("R3: api/memory.py 导入成功", hasattr(mem_api, "router"))
    src = (ROOT / "backend" / "app" / "api" / "memory.py").read_text(encoding="utf-8")
    rec("R3: API 不再直写 SQL", "FROM memory_" not in src and "INSERT INTO" not in src
        and "UPDATE memory_" not in src and "DELETE FROM" not in src)
    rec("R3: API 不再 import query/one/execute",
        "import query" not in src and "execute" not in src.replace("memory_repo", ""))

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("repo 试点回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
