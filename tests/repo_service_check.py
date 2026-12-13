"""服务层 SQL 收口（v3.32）离线回归：train / capability / services_mgr / mcp_bridge / ingest / retrieve。

临时库隔离，不发 HTTP、不依赖 GridStar/MCP/向量服务。
重点锁定：样本回流 scope 隔离（通用训练不得消费缺陷/部件样本）、
queued/completed 状态口径、f1=None 不写 baseline_score、service 表无 updated_at。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_service_check.py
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


def sample(sid, domain, part="", issue=""):
    db.execute("""INSERT INTO annotation_sample(sample_id,domain,source_uri,width,height,label_class,part,issue,
                  state,corrected,refluxed,annotator,updated_at) VALUES(?,?,?,?,?,?,?,?,'labeled',1,0,'t','2026-01-01')""",
               (sid, domain, "u", 640, 640, "c", part, issue))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="svc_check_"))
    c = sqlite3.connect(str(tmp / "svc.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import model_repo, tool_repo, knowledge_repo

    # ---- T1 样本回流 scope 隔离 ----
    sample("s-def", "defect", part="free_edge")
    sample("s-def2", "defect", part="gap")
    sample("s-parts", "parts", issue="[M-SEG-MISSILE] 弹头")
    sample("s-mesh", "mesh")
    rec("T1: DF 按缺陷类型计数", model_repo.count_pending_for_model("DF-free_edge") == 1
        and model_repo.count_pending_for_model("DF-gap") == 1)
    rec("T1: M-SEG- 按归属标记计数", model_repo.count_pending_for_model("M-SEG-MISSILE") == 1)
    rec("T1: M-SEG 通用计数", model_repo.count_pending_for_model("M-SEG") == 1)
    model_repo.mark_refluxed_for_model("M-SEG")
    rec("T1: 通用训练不跨域消费（隔离）", model_repo.count_pending_for_model("DF-free_edge") == 1
        and model_repo.count_pending_for_model("M-SEG-MISSILE") == 1
        and model_repo.count_pending_for_model("M-SEG") == 0)
    model_repo.mark_refluxed_for_model("DF-free_edge")
    rec("T1: DF 消费不影响他类", model_repo.count_pending_for_model("DF-gap") == 1)

    # ---- T2 训练运行生命周期 ----
    model_repo.insert_training_run("tr-q", "full", "M-SEG", "E:/ds", 8, 0.001, 16, 640,
                                   10, 0, "v0", "v1", status="queued")
    rec("T2: queued 登记", must(model_repo.get_run("tr-q"))["status"] == "queued")
    model_repo.start_run("tr-q")
    rec("T2: start_run", must(model_repo.get_run("tr-q"))["status"] == "running"
        and must(model_repo.get_run("tr-q"))["started_at"])
    model_repo.append_run_epoch("tr-q", 1, 0.2, 12.5, "e1\n")
    model_repo.append_run_epoch("tr-q", 2, 0.1, 25.0, "e2\n")
    r = model_repo.get_run("tr-q")
    assert r is not None
    rec("T2: epoch/loss/progress/log", r["epoch"] == 2 and r["loss"] == 0.1
        and r["progress"] == 25.0 and r["log"] == "e1\ne2\n")
    model_repo.complete_run("tr-q")
    rec("T2: complete_run", must(model_repo.get_run("tr-q"))["status"] == "completed")
    model_repo.insert_training_run("tr-f", "full", "M-SEG", "E:/ds", 8, 0.001, 16, 640, 10, 0, "v0", "v2")
    model_repo.fail_run("tr-f", "RuntimeError: x")
    rec("T2: fail_run", must(model_repo.get_run("tr-f"))["status"] == "failed")

    # ---- T3 版本登记口径 ----
    db.execute("INSERT INTO base_model(model_id,name,point,version,metric,baseline_score,train_samples,updated_at) "
               "VALUES('M-SEG','通用','seg','v0',0.5,0.42,10,'2026-01-01')")
    model_repo.upsert_active_version("seg-v1", "M-SEG", "full", "local-1", 10, 0, "v0", 0.6, 0.55,
                                     status="completed")
    rec("T3: completed 登记", must(model_repo.get_version("seg-v1"))["status"] == "completed")
    model_repo.upsert_active_version("seg-vold", "M-SEG", "full", "local-1", 8, 0, "v0", 0.5, 0.4)
    model_repo.archive_other_active("M-SEG", "seg-v1")
    rec("T3: 保留式归档", must(model_repo.get_version("seg-vold"))["status"] == "history"
        and must(model_repo.get_version("seg-v1"))["status"] == "completed")
    model_repo.activate_version("seg-v1")
    rec("T3: activate", must(model_repo.get_version("seg-v1"))["status"] == "active")
    model_repo.update_base_after_train("M-SEG", "seg-v1", 0.6, None, 10)
    bm = model_repo.get_base_model("M-SEG")
    assert bm is not None
    rec("T3: f1=None 不写 baseline_score", bm["version"] == "seg-v1" and bm["metric"] == 0.6
        and bm["baseline_score"] == 0.42)

    # ---- T4 推理写路径 ----
    model_repo.insert_inference_job("ij-1", "M-SEG", "E:/md", "folder", "E:/ds", 3)
    j = db.one("SELECT * FROM inference_job WHERE job_id='ij-1'")
    assert j is not None
    rec("T4: queued 登记", j["status"] == "queued" and j["total"] == 3 and j["processed"] == 0)
    model_repo.start_inference("ij-1")
    model_repo.insert_inference_result("ir-1", "ij-1", "a.png", "free_edge", "free_edge", 0.9, "correct")
    model_repo.update_inference_progress("ij-1", 1, 1, 0, 0, 1.0)
    model_repo.complete_inference("ij-1")
    j = db.one("SELECT * FROM inference_job WHERE job_id='ij-1'")
    assert j is not None
    rec("T4: 全链", j["status"] == "completed" and j["processed"] == 1 and j["accuracy"] == 1.0
        and j["finished_at"])
    rec("T4: 结果行", must(db.one("SELECT * FROM inference_result WHERE result_id='ir-1'"))["verdict"] == "correct")
    model_repo.insert_inference_job("ij-2", "M-SEG", "E:/md", "folder", "E:/ds", 1)
    model_repo.fail_inference("ij-2", "ValueError: y")
    rec("T4: fail_inference", must(db.one("SELECT * FROM inference_job WHERE job_id='ij-2'"))["error"] == "ValueError: y")

    # ---- T5 能力发现 ----
    db.execute("INSERT INTO tool(tool_id,label,domain,enabled,category) VALUES('t1','T1','mesh',1,'几何')")
    db.execute("INSERT INTO tool(tool_id,label,domain,enabled,category) VALUES('t2','T2','mesh',0,'几何')")
    db.execute("INSERT INTO tool(tool_id,label,domain,enabled,category) VALUES('t3','T3','kb',1,'检索')")
    rec("T5: 默认仅启用", [t["tool_id"] for t in tool_repo.discover_tools()] == ["t3", "t1"])
    rec("T5: domain 过滤", [t["tool_id"] for t in tool_repo.discover_tools(domain="mesh")] == ["t1"])
    rec("T5: category 过滤", [t["tool_id"] for t in tool_repo.discover_tools(category="检索")] == ["t3"])
    rec("T5: 含停用", len(tool_repo.discover_tools(only_enabled=False)) == 3)
    db.execute("INSERT INTO skill(skill_id,name,domain,enabled,created_at,steps_json) VALUES('k1','K1','mesh',1,'2026-01-02','[]')")
    db.execute("INSERT INTO skill(skill_id,name,domain,enabled,created_at) VALUES('k2','K2','mesh',NULL,'2026-01-03')")
    db.execute("INSERT INTO skill(skill_id,name,domain,enabled,created_at) VALUES('k3','K3','mesh',0,'2026-01-04')")
    rec("T5: skill NULL 视为启用+倒序", [s["skill_id"] for s in tool_repo.discover_skills()] == ["k2", "k1"])
    rec("T5: get_skill/steps", must(tool_repo.get_skill("k1"))["name"] == "K1"
        and must(tool_repo.get_skill_steps("k1"))["steps_json"] == "[]")

    # ---- T6 service 表（无 updated_at）----
    db.execute("INSERT INTO service(service_id,name,status) VALUES('gridstar','GridStar','stopped')")
    db.execute("INSERT INTO service(service_id,name,status) VALUES('geom','Geom','stopped')")
    db.execute("INSERT INTO service(service_id,name,status) VALUES('other','O','stopped')")
    rec("T6: 清单排序", [s["service_id"] for s in tool_repo.list_local_services()] == ["geom", "gridstar", "other"])
    tool_repo.update_local_service("geom", {"status": "running", "pid": "123"})
    rec("T6: 动态更新（无时间戳列）", must(tool_repo.get_service("geom"))["status"] == "running"
        and must(tool_repo.get_service("geom"))["pid"] == "123")
    tool_repo.mark_gridstar_connected()
    g = tool_repo.get_service("gridstar")
    assert g is not None
    rec("T6: mark_gridstar_connected", g["status"] == "connected" and g["error"] == "" and g["last_check_at"])

    # ---- T7 mcp_bridge ----
    tool_repo.insert_client("mc-1", "测试端", "http://x/mcp", "streamable_http", "none", "",
                            "connected", "[]", "", 0)
    tool_repo.insert_log("info", "注册 MCP 客户端 测试端")
    rec("T7: 客户端+日志", must(db.one("SELECT * FROM mcp_client WHERE client_id='mc-1'"))["name"] == "测试端"
        and must(db.one("SELECT * FROM mcp_log ORDER BY rowid DESC LIMIT 1"))["level"] == "info")
    rec("T5: list_clients 复用", [x["client_id"] for x in tool_repo.list_clients()] == ["mc-1"])

    # ---- T8 ingest 写路径 ----
    db.execute("INSERT INTO knowledge_library(library_id,name) VALUES('lib-1','测试库')")
    knowledge_repo.insert_ingest_file("f-1", "lib-1", "a.pdf", "team", 500, "E:/raw/a.pdf")
    f = db.one("SELECT * FROM ingest_file WHERE file_id='f-1'")
    assert f is not None
    rec("T8: uploaded 登记", f["step"] == "uploaded" and f["percent"] == 5 and f["raw_path"] == "E:/raw/a.pdf")
    knowledge_repo.update_ingest_progress("f-1", "chunking", 40, "")
    knowledge_repo.set_ingest_text_len("f-1", 1234)
    f = db.one("SELECT * FROM ingest_file WHERE file_id='f-1'")
    assert f is not None
    rec("T8: 进度/文本长度", f["step"] == "chunking" and f["percent"] == 40 and f["text_len"] == 1234)
    cid1 = knowledge_repo.insert_chunk("f-1", 0, "气动弹性剪裁方法", 8, "lib-1", "local-bge")
    cid2 = knowledge_repo.insert_chunk("f-1", 1, "复合材料铺层优化", 8, "lib-1", "local-bge")
    rec("T8: chunk 自增 id", isinstance(cid1, int) and cid2 == cid1 + 1)
    knowledge_repo.insert_fts_row((cid1, "lib-1", "气动弹性剪裁方法"))
    knowledge_repo.insert_fts_row((cid2, "lib-1", "复合材料铺层优化"))
    knowledge_repo.insert_uploaded_entry("ke-1", "lib-1", "a", "摘要", "[]", "上传文件：a.pdf",
                                         "team", "当前用户", "气动组", "", "知识库", "", "")
    rec("T8: 计数", knowledge_repo.count_entries("lib-1") == 1 and knowledge_repo.count_chunks("lib-1") == 2)
    knowledge_repo.set_library_counts("lib-1", 1, 2)
    lib = knowledge_repo.get_library("lib-1")
    assert lib is not None
    rec("T8: 库计数回写", lib["docs"] == 1 and lib["vectors"] == 2)
    knowledge_repo.set_ingest_error("f-1", "向量通道不可用，已写入 FTS 降级索引")
    rec("T8: 降级标注", must(db.one("SELECT * FROM ingest_file WHERE file_id='f-1'"))["error"].startswith("向量通道"))

    # ---- T9 retrieve 读路径 ----
    # kb_fts 为默认 unicode61 分词：连续中文是单一 token，生产中文检索靠 LIKE 兜底（既有口径）。
    # 此处用整词 MATCH 验证 SQL 管道本身。
    hits = knowledge_repo.fts_search('"气动弹性剪裁方法"', ["lib-1"], 10)
    rec("T9: FTS MATCH", len(hits) == 1 and hits[0]["chunk_id"] == cid1)
    cand = knowledge_repo.chunk_like_search(["铺层"], ["lib-1"])
    rec("T9: LIKE 兜底", len(cand) == 1 and cand[0]["chunk_id"] == cid2)
    rec("T9: 库模型映射", knowledge_repo.library_embed_models()[0]["embed_model"] == "local-bge")
    rec("T9: 向量回表", len(knowledge_repo.chunks_by_ids([cid1, cid2])) == 2)
    rec("T9: 库策略默认", must(knowledge_repo.library_strategy("lib-1"))["retrieve_strategy"] == "hybrid_rrf")

    # ---- L1 分层约束 ----
    mods = ["train", "capability", "services_mgr", "mcp_bridge",
            "knowledge/ingest", "knowledge/retrieve"]
    for mod in mods:
        src = (ROOT / f"backend/app/services/{mod}.py").read_text(encoding="utf-8")
        rec(f"L1: services/{mod}.py 无直写 SQL", "SELECT " not in src and "INSERT " not in src
            and "UPDATE " not in src and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("服务层收口回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
