"""models 域 repo 下沉离线回归（临时库隔离，不发 HTTP、不依赖 Milvus/numpy 计算）。

覆盖：版本启用/停用/归档与短版本号口径、推理纠正联动计数、标注统计/队列、
训练测试记录、趋势建议、分层约束。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_model_check.py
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
    tmp = Path(tempfile.mkdtemp(prefix="model_check_"))
    c = sqlite3.connect(str(tmp / "model.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import model_repo as repo

    # ---- M1 版本启用/归档/短版本号 ----
    db.execute("INSERT INTO base_model(model_id,name,point,version,train_samples) "
               "VALUES('DF-hole','孔洞识别','defect','v1.0',120)")
    db.execute("INSERT INTO model_version(version,base_model,acc,trained_at,status) "
               "VALUES('DF-hole:v1.0','DF-hole',0.8,'2026-01-01','active')")
    db.execute("INSERT INTO model_version(version,base_model,acc,trained_at,status) "
               "VALUES('DF-hole:v1.4','DF-hole',0.9,'2026-02-01','history')")
    repo.archive_active("DF-hole")
    repo.activate_version("DF-hole:v1.4")
    repo.set_base_version("DF-hole", "v1.4", 0.9)
    rec("M1: 旧 active 归档", must(repo.get_version("DF-hole:v1.0"))["status"] == "history")
    rec("M1: 新版本 active", must(repo.get_version("DF-hole:v1.4"))["status"] == "active")
    bm = db.one("SELECT version,metric FROM base_model WHERE model_id='DF-hole'")
    assert bm is not None
    rec("M1: 短版本号+指标", bm["version"] == "v1.4" and bm["metric"] == 0.9)
    rec("M1: 版本列表倒序", [v["version"] for v in repo.list_versions("DF-hole")]
        == ["DF-hole:v1.4", "DF-hole:v1.0"])
    repo.disable_version("DF-hole:v1.0")
    rec("M1: disable", must(repo.get_version("DF-hole:v1.0"))["status"] == "disabled")
    rec("M1: get_base_version", must(repo.get_base_version("DF-hole"))["version"] == "v1.4")

    # ---- M2 推理纠正联动 ----
    db.execute("INSERT INTO inference_job(job_id,base_model,status,started_at) "
               "VALUES('j-1','DF-hole','done','2026-01-01')")
    db.execute("INSERT INTO inference_result(result_id,job_id,sample_uri,predicted_class,confidence) "
               "VALUES('r-1','j-1','file://a.png','hole',0.4)")
    repo.correct_result("r-1", "gap", "gap", "误判")
    repo.bump_job_corrected("j-1")
    repo.upsert_sample("M-1", "file://a.png", "gap", "gap", "误判", "王工")
    r = repo.get_result("r-1")
    assert r is not None
    rec("M2: 纠正落库", r["corrected"] == 1 and r["corrected_class"] == "gap")
    rec("M2: 任务计数 +1", must(repo.get_job("j-1"))["corrected"] == 1)
    rec("M2: 样本 upsert", must(db.one("SELECT state,corrected FROM annotation_sample "
                                      "WHERE sample_id='M-1'"))["state"] == "labeled")
    rec("M2: 结果按置信度升序", [x["result_id"] for x in repo.list_results("j-1")] == ["r-1"])

    # ---- M3 标注统计/队列/打标 ----
    db.execute("INSERT INTO annotation_sample(sample_id,domain,state,corrected,refluxed,updated_at) "
               "VALUES('s-2','defect','new',0,0,'2026-01-01')")
    st = repo.sample_stats("defect")
    rec("M3: stats 口径", st["total"] == 1 and st["labeled"] == 0, f"实际 {st}")
    st_mesh = repo.sample_stats("mesh")
    rec("M3: mesh 域统计", st_mesh["total"] == 1 and st_mesh["labeled"] == 1
        and st_mesh["corrected"] == 1 and st_mesh["pending_reflux"] == 1)
    rec("M3: 队列只取未标注", [x["sample_id"] for x in repo.annotation_queue("defect")] == ["s-2"])
    repo.label_sample("s-2", "hole", "弹身", None, "李工")
    rec("M3: 打标生效", repo.annotation_queue("defect") == [])
    rec("M3: samples 过滤", len(repo.list_samples("defect", "labeled")) == 1)

    # ---- M4 训练记录 ----
    db.execute("INSERT INTO training_run(run_id,base_model,target_version,status,started_at) "
               "VALUES('tr-1','DF-hole','v1.5','completed','2026-01-01')")
    repo.insert_test("TT-1", "tr-1", "v1.5", 0.9, 0.88, 0.9, 0.89, "[[1]]", "[]", "报告")
    t = repo.get_test("TT-1")
    assert t is not None
    rec("M4: 测试记录", t["acc"] == 0.9 and t["confusion_json"] == "[[1]]")
    rec("M4: runs 列表", repo.list_runs()[0]["run_id"] == "tr-1")
    rec("M4: get_run", must(repo.get_run("tr-1"))["status"] == "completed")

    # ---- M5 趋势建议 ----
    weak = repo.weakest_base()
    rec("M5: 弱模型命中", weak and weak[0]["model_id"] == "DF-hole")
    rec("M5: 趋势行", len(repo.version_trend_rows()) == 2)

    # ---- M6 分层约束 ----
    src = (ROOT / "backend/app/api/models.py").read_text(encoding="utf-8")
    rec("M6: API 无直写 SQL", "SELECT " not in src and "INSERT " not in src
        and "UPDATE " not in src and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("models 域回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
