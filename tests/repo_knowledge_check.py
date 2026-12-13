"""knowledge 域 repo 下沉离线回归（临时库隔离，不发 HTTP、不依赖 Milvus/onnx/LLM）。

覆盖：分类、建库全字段、条目检索过滤、分块/FTS 级联删除、入库文件、
孤儿标签清理、事件游标、分层约束。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_knowledge_check.py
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
    tmp = Path(tempfile.mkdtemp(prefix="kb_check_"))
    c = sqlite3.connect(str(tmp / "kb.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import knowledge_repo as repo

    # ---- K1 分类 ----
    repo.insert_category("cat-1", "气动", None)
    rec("K1: 分类", repo.list_categories()[0]["name"] == "气动")

    # ---- K2 库 ----
    repo.insert_library("lib-1", "测试库", "描述", "全平台", "#1f5fbf", "vector",
                        "folder", "王工", "missile", "local-bge", "semantic", 512, 64,
                        "Milvus Lite（本地）", "local", None, "hybrid_rrf")
    lib = repo.get_library("lib-1")
    assert lib is not None
    rec("K2: 建库全字段", lib["domain"] == "missile" and lib["chunk_size"] == 512
        and lib["retrieve_strategy"] == "hybrid_rrf" and lib["docs"] == 0)
    repo.update_library("lib-1", {"name": "改名", "color": "#ff0000"})
    rec("K2: 编辑+时间戳", must(repo.get_library("lib-1"))["name"] == "改名" and must(repo.get_library("lib-1"))["updated_at"])
    repo.set_library_counts("lib-1", 3, 10)
    rec("K2: 计数回填", must(repo.get_library("lib-1"))["docs"] == 3 and must(repo.get_library("lib-1"))["vectors"] == 10)
    rec("K2: 名称映射（domain COALESCE）", repo.library_names()[0]["domain"] == "missile")

    # ---- K3 条目 ----
    db.execute("INSERT INTO knowledge_entry(entry_id,library_id,title,summary,tags,scope,updated_at) "
               "VALUES('e-1','lib-1','边界层加密','总结','[\"mesh\"]','全平台','2026-02-01')")
    db.execute("INSERT INTO knowledge_entry(entry_id,library_id,title,summary,tags,scope,updated_at) "
               "VALUES('e-2','lib-1','湍流模型','总结','[]','项目组','2026-01-01')")
    rec("K3: 倒序列表", [e["entry_id"] for e in repo.list_entries("lib-1")] == ["e-1", "e-2"])
    rec("K3: 关键词过滤", [e["entry_id"] for e in repo.list_entries("lib-1", search="边界层")] == ["e-1"])
    rec("K3: scope 过滤", [e["entry_id"] for e in repo.list_entries("lib-1", scope="项目组")] == ["e-2"])
    repo.update_entry("e-1", {"title": "新标题"})
    rec("K3: 编辑", must(repo.get_entry("e-1"))["title"] == "新标题")
    db.execute("INSERT INTO kb_entry_tag(entry_id,tag_id) VALUES('e-1','tag-1')")
    repo.delete_entry("e-1")
    repo.delete_entry_tags("e-1")
    rec("K3: 删除+标签清理", repo.get_entry("e-1") is None
        and must(db.one("SELECT COUNT(*) c FROM kb_entry_tag WHERE entry_id='e-1'"))["c"] == 0)
    rec("K3: 计数", repo.count_entries("lib-1") == 1)

    # ---- K4 分块 / FTS ----
    db.execute("INSERT INTO kb_chunk(chunk_id,file_id,seq,text,library_id) VALUES(1,'f-1',0,'首块文本','lib-1')")
    db.execute("INSERT INTO kb_chunk(chunk_id,file_id,seq,text,library_id) VALUES(2,'f-1',1,'次块','lib-1')")
    # 与 ingest.py 一致：chunk_id 以整数参数绑定（FTS5 UNINDEXED 列无类型亲和，
    # 文本字面量 '1' 与整数 1 不相等，会造成删除假阴性）
    db.execute("INSERT INTO kb_fts(chunk_id,library_id,text) VALUES(?,?,?)", (1, "lib-1", "首块文本"))
    db.execute("INSERT INTO kb_fts(chunk_id,library_id,text) VALUES(?,?,?)", (2, "lib-1", "次块"))
    rec("K4: 首块文本", repo.first_chunk_text("f-1") == "首块文本")
    rec("K4: 分块计数", repo.count_chunks("lib-1") == 2)
    rows = repo.chunks_of_library("lib-1")
    rec("K4: embed_model 回落", all(r["embed_model"] == "local-bge" for r in rows))
    repo.delete_chunks([1, 2])
    rec("K4: 级联删 FTS+chunk", repo.count_chunks("lib-1") == 0
        and must(db.one("SELECT COUNT(*) c FROM kb_fts"))["c"] == 0)
    repo.delete_chunks([])   # 空列表不炸
    rec("K4: 空列表安全", True)

    # ---- K5 入库文件 ----
    db.execute("INSERT INTO ingest_file(file_id,library_id,file_name,raw_path) VALUES('f-1','lib-1','a.md','E:/x/a.md')")
    rec("K5: 文件读取", must(repo.get_file("f-1"))["file_name"] == "a.md")
    rec("K5: 库内文件", repo.files_of_library("lib-1")[0]["raw_path"] == "E:/x/a.md")
    repo.delete_files_of_library("lib-1")
    rec("K5: 清理", repo.get_file("f-1") is None)

    # ---- K6 孤儿标签清理 ----
    db.execute("INSERT INTO taxonomy_link(entity_type,entity_id,tag_id) VALUES('kb_entry','e-2','tag-1')")
    db.execute("INSERT INTO taxonomy_link(entity_type,entity_id,tag_id) VALUES('kb_entry','ghost','tag-1')")
    db.execute("INSERT INTO taxonomy_link(entity_type,entity_id,tag_id) VALUES('kb_library','lib-1','tag-2')")
    repo.purge_orphan_entry_links()
    left = db.query("SELECT entity_type,entity_id FROM taxonomy_link ORDER BY entity_type,entity_id")
    rec("K6: 只清孤儿条目关联", [(r["entity_type"], r["entity_id"]) for r in left]
        == [("kb_entry", "e-2"), ("kb_library", "lib-1")], f"实际 {left}")

    # ---- K7 事件游标 ----
    rec("K7: 空表游标 0", repo.max_event_seq() == 0)

    # ---- K8 删库 / 分层 ----
    repo.delete_library("lib-1")
    rec("K8: 删库", repo.get_library("lib-1") is None)
    src = (ROOT / "backend/app/api/knowledge.py").read_text(encoding="utf-8")
    rec("K8: API 无直写 SQL", "SELECT " not in src and "INSERT " not in src
        and "UPDATE " not in src and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("knowledge 域回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
