"""mesh/flow 域 repo 下沉离线回归（临时库隔离，不发 HTTP、不依赖 GridStar/MCP）。

覆盖：defect_session/defect_round/defect_manual_fix/part_session（mesh_repo）、
flow_context 全部写路径（flow_repo）、model_repo v3.31 新增函数、分层约束。
特别锁定：upsert_parts 原 SQL 列错位口径（语义零变化，待确认后修复）、
set_part_files 不写 updated_at 的原口径。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_mesh_check.py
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
    tmp = Path(tempfile.mkdtemp(prefix="mesh_check_"))
    c = sqlite3.connect(str(tmp / "mesh.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import mesh_repo, flow_repo, model_repo

    # ---- M1 defect_session ----
    rec("M1: 初始为空", mesh_repo.get_defect_session() is None)
    mesh_repo.init_defect_session('["free_edge"]')
    s = mesh_repo.get_defect_session()
    assert s is not None
    rec("M1: 初始化", s["round"] == 1 and s["models_json"] == '["free_edge"]' and s["files_json"] == "[]")
    mesh_repo.patch_defect_session({"dir": "E:/x", "round": 2, "sandbox": 1})
    s = mesh_repo.get_defect_session()
    assert s is not None
    rec("M1: 动态 patch", s["dir"] == "E:/x" and s["round"] == 2 and s["sandbox"] == 1 and s["updated_at"])
    mesh_repo.patch_defect_session({})   # 空字典不炸
    rec("M1: 空 patch 安全", True)

    # ---- M2 defect_round ----
    mesh_repo.upsert_round("dr-r1", 1, "pass", 3, 5, 0, "通过")
    mesh_repo.upsert_round("dr-r2", 2, "fail", 2, 4, 4, "回环")
    mesh_repo.upsert_round("dr-r1", 1, "fail", 3, 5, 5, "改判")   # OR REPLACE
    rows = mesh_repo.recent_rounds(10)
    rec("M2: 倒序+覆盖", [r["round"] for r in rows] == [2, 1] and rows[1]["result"] == "fail")
    rec("M2: 限流", len(mesh_repo.recent_rounds(1)) == 1)

    # ---- M3 defect_manual_fix ----
    mesh_repo.insert_manual_fix("mf-1", 1, "a.stp", "free_edge", '["缝合"]', 1, 1, 0, 1, 1, "备注", "王工")
    rows = mesh_repo.recent_manual_fixes(10)
    rec("M3: 流水", rows[0]["fix_id"] == "mf-1" and rows[0]["simulated"] == 1 and rows[0]["by_user"] == "王工")

    # ---- M4 part_session ----
    rec("M4: 初始为空", mesh_repo.get_part_session() is None)
    mesh_repo.init_part_session()
    rec("M4: 初始化", must(mesh_repo.get_part_session())["parts_json"] == "[]")
    before = must(mesh_repo.get_part_session())["updated_at"]
    mesh_repo.set_part_files('[{"name":"a.stp"}]')
    after = mesh_repo.get_part_session()
    assert after is not None
    rec("M4: files 落库不写 updated_at（原口径）", after["files_json"] == '[{"name":"a.stp"}]'
        and after["updated_at"] == before)
    mesh_repo.patch_part_session({"judge": "ok", "confirmed": 1})
    rec("M4: 动态 patch", must(mesh_repo.get_part_session())["judge"] == "ok"
        and must(mesh_repo.get_part_session())["confirmed"] == 1)
    # v3.42 已修复列错位：judge 初始化为 ''、confirmed=0，raw_count/degraded/note 各归其位
    db.execute("DELETE FROM part_session WHERE id=1")   # 清空以走 INSERT 分支
    mesh_repo.upsert_parts("E:/m.stp", "missile", '[{"part":"nose"}]', 7, 1, "N")
    p = mesh_repo.get_part_session()
    assert p is not None
    rec("M4: upsert 插入分支列对齐", p["judge"] == "" and p["raw_count"] == 7
        and p["degraded"] == 1 and p["note"] == "N" and p["confirmed"] == 0, f"实际 {dict(p)}")
    mesh_repo.set_part_judge("bad")
    mesh_repo.upsert_parts("E:/m2.stp", "aircraft", "[]", 9, 0, "M")
    p = mesh_repo.get_part_session()
    assert p is not None
    rec("M4: upsert 冲突分支 judge 清空", p["judge"] == "" and p["model_path"] == "E:/m2.stp"
        and p["raw_count"] == 9 and p["degraded"] == 0 and p["note"] == "M")
    mesh_repo.set_part_judge("bad")
    rec("M4: 判定", must(mesh_repo.get_part_session())["judge"] == "bad")
    mesh_repo.set_part_confirmed()
    rec("M4: 确认", must(mesh_repo.get_part_session())["confirmed"] == 1)

    # ---- F1 flow_context ----
    ctx = flow_repo.get_context_row()
    assert ctx is not None
    rec("F1: 自动初始化", ctx["id"] == 1 and ctx["v"] == 1)
    flow_repo.patch_context({"dir": "E:/d", "defects": 3})
    rec("F1: 动态 patch", must(flow_repo.get_context_row())["defects"] == 3)
    flow_repo.set_identified("E:/d2", 5)
    rec("F1: set_identified", must(flow_repo.get_context_row())["dir"] == "E:/d2"
        and must(flow_repo.get_context_row())["defects"] == 5)
    flow_repo.set_plan_executed(5, 8, '["c.stp"]', "E:/clean")
    r = flow_repo.get_context_row()
    assert r is not None
    rec("F1: set_plan_executed", r["plan"] == 8 and r["plan_executed"] == 1 and r["clean_dir"] == "E:/clean")
    flow_repo.set_clean_pass('["c2.stp"]')
    rec("F1: set_clean_pass", must(flow_repo.get_context_row())["clean_files"] == '["c2.stp"]')
    flow_repo.set_review_fail("残留缺陷")
    r = flow_repo.get_context_row()
    assert r is not None
    rec("F1: set_review_fail", r["clean_files"] == "[]" and r["plan_executed"] == 0 and r["last_error"] == "残留缺陷")
    flow_repo.set_wrong_parts()
    rec("F1: set_wrong_parts", must(flow_repo.get_context_row())["wrong_parts"] == 1)
    flow_repo.set_parts_confirmed()
    r = flow_repo.get_context_row()
    assert r is not None
    rec("F1: set_parts_confirmed", r["parts_confirmed"] == 1 and r["wrong_parts"] == 0)
    flow_repo.handover('["h.stp"]', "E:/h")
    r = flow_repo.get_context_row()
    assert r is not None
    rec("F1: handover", r["clean_files"] == '["h.stp"]' and r["plan_executed"] == 1 and r["parts_confirmed"] == 0)

    # ---- R1 model_repo v3.31 新增 ----
    db.execute("INSERT INTO base_model(model_id,name,point,version,metric,train_samples,updated_at) "
               "VALUES('det-missile','检测','缺陷检测','v1.0',0.8,100,'2026-01-01')")
    rec("R1: get_base_model", must(model_repo.get_base_model("det-missile"))["version"] == "v1.0")
    model_repo.upsert_active_version("det-missile:v1.1", "det-missile", "incremental", "defect-v1",
                                     120, 20, "v1.0", 0.85, 0.82)
    rec("R1: version_strings", [v["version"] for v in model_repo.version_strings("det-missile")] == ["det-missile:v1.1"])
    model_repo.upsert_active_version("det-missile:v1.2", "det-missile", "incremental", "defect-v1",
                                     130, 30, "v1.1", 0.88, 0.85)
    model_repo.archive_active("det-missile")
    vs = model_repo.list_versions("det-missile")
    rec("R1: archive_active", all(v["status"] == "history" for v in vs))
    model_repo.insert_training_run("run-1", "incremental", "det-missile", "E:/ds", 8, 0.001, 16, 640,
                                   120, 20, "v1.0", "v1.1")
    run = model_repo.get_run("run-1")
    assert run is not None
    rec("R1: insert_training_run", run["status"] == "running" and run["sample_count"] == 120)
    model_repo.append_run_epoch("run-1", 1, 0.16, 12.5, "epoch 1\n")
    model_repo.append_run_epoch("run-1", 2, 0.14, 25.0, "epoch 2\n")
    run = model_repo.get_run("run-1")
    assert run is not None
    rec("R1: epoch 追加", run["epoch"] == 2 and run["log"] == "epoch 1\nepoch 2\n")
    model_repo.complete_run("run-1")
    rec("R1: complete_run", must(model_repo.get_run("run-1"))["status"] == "completed"
        and must(model_repo.get_run("run-1"))["progress"] == 100)
    model_repo.insert_training_run("run-2", "incremental", "det-missile", "E:/ds", 8, 0.001, 16, 640,
                                   120, 20, "v1.0", "v1.2")
    model_repo.fail_run("run-2", "RuntimeError: x")
    rec("R1: fail_run", must(model_repo.get_run("run-2"))["reason"] == "RuntimeError: x")
    model_repo.update_base_after_train("det-missile", "v1.2", 0.88, 0.85, 130)
    bm = model_repo.get_base_model("det-missile")
    assert bm is not None
    rec("R1: update_base_after_train", bm["version"] == "v1.2" and bm["train_samples"] == 130)
    model_repo.insert_corrected_sample("s-1", "defect", "a.stp", 560, 330, "自由边", "free_edge", "n", "王工")
    model_repo.insert_corrected_sample("s-2", "parts", "b.stp", 640, 640, "弹头", "nose", "det-missile:v1.0", "王工")
    s1 = db.one("SELECT * FROM annotation_sample WHERE sample_id='s-1'")
    assert s1 is not None
    rec("R1: insert_corrected_sample", s1["corrected"] == 1 and s1["refluxed"] == 0 and s1["state"] == "labeled")
    rec("R1: pending_defect_samples", [r["sample_id"] for r in model_repo.pending_defect_samples("free_edge")] == ["s-1"])
    rec("R1: pending_parts_samples", [r["sample_id"] for r in model_repo.pending_parts_samples("%det-missile%")] == ["s-2"])
    rec("R1: count_pending_parts", model_repo.count_pending_parts("%det-missile%") == 1)
    model_repo.mark_refluxed_defect("free_edge")
    model_repo.mark_refluxed_parts("%det-missile%")
    rec("R1: 回流消费", model_repo.count_pending_parts("%det-missile%") == 0
        and model_repo.pending_defect_samples("free_edge") == [])
    rec("R1: recent_samples 倒序", [r["sample_id"] for r in model_repo.recent_samples("defect", 10)] == ["s-1"])
    rec("R1: mesh_parts_samples", [r["sample_id"] for r in model_repo.mesh_parts_samples()] == ["s-2"])

    # ---- L1 分层约束 ----
    for mod in ("defect_ops", "parts_ops", "flow"):
        src = (ROOT / f"backend/app/api/{mod}.py").read_text(encoding="utf-8")
        rec(f"L1: api/{mod}.py 无直写 SQL", "SELECT " not in src and "INSERT " not in src
            and "UPDATE " not in src and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("mesh/flow 域回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
