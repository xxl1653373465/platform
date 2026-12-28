"""02 网格生成 · 专项回归

覆盖点（对齐原型 02-网格生成.html）：
  1. 领域模型 4 个 × 真实版本表；19 类中文部件标签
  2. 批量分部件会话：5 数模（真实磁盘扫描，缺失不伪报）
  3. 批量识别 → 20 部件；单个数模识别
  4. 确认门控：未判定 / 判 bad 均不可确认
  5. 逐数模判定 ok/bad/fixed/none（再点同值撤销）
  6. 部件标注回流 → annotation_sample(domain='parts') + labels.jsonl
  7. 无待回流样本不可训练；参数越界拦截
  8. 领域模型增量训练 → 新版本 active + 样本消费
  9. 再识别 round+1，置信度 +0.02，判定清零
 10. 建任务参数校验（越界 / min>target / 非法枚举）
 11. 向导 auto_approve 直接入队；默认停 draft 待审
 12. 产物版本 v1/v2（重试产生新版本），报告按版本取
 13. 网格人工确认门控：未完成不可确认；bad 必须给根因+原因
 14. bad+geometry → 回环 02A；bad+params → 02 内重试；good → 沉淀记忆

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe platform\\tests\\mesh_smoke.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

B = "http://127.0.0.1:8010/api/v1"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "logs" / "tests"
OUT.mkdir(parents=True, exist_ok=True)
DEMO = str(ROOT / "data" / "demo" / "missile.iges")

results: list[dict] = []


def rec(name: str, ok: bool, detail) -> None:
    results.append({"test": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " :: " + str(detail)[:300], flush=True)


s = requests.Session()


def get(p, timeout=30):
    return s.get(B + p, timeout=timeout)


def post(p, body=None, timeout=90):
    return s.post(B + p, json=body if body is not None else {}, timeout=timeout)


def patch(p, body=None, timeout=30):
    return s.patch(B + p, json=body if body is not None else {}, timeout=timeout)


def code(r):
    d = r.json()
    return d.get("code") or d.get("error", {}).get("code")


def poll_task(tid, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = get("/tasks/" + tid).json()
        if d.get("status") in ("completed", "failed"):
            return d
        time.sleep(0.4)
    return get("/tasks/" + tid).json()


s.post(B + "/users/switch", json={"user_id": "u-admin"}, timeout=10)

# ---------------------------------------------------------------- 1. 领域模型与标签
dom = get("/mesh/parts/domains").json()
rec("parts-4-domain-models",
    len(dom["models"]) == 4 and all(len(m["versions"]) >= 3 for m in dom["models"])
    and len(dom["part_labels"]) == 19,
    {"models": [(m["id"], m["ver"], len(m["versions"])) for m in dom["models"]],
     "labels": len(dom["part_labels"])})

# ---------------------------------------------------------------- 2. 批量会话初始化
patch("/mesh/parts/batch", {"reset": True})
bt = get("/mesh/parts/batch").json()
missing = [f["name"] for f in bt["files"] if not f["exists"]]
rec("parts-batch-5-files",
    len(bt["files"]) == 5 and len(bt["selected"]) == 4 and len(bt["checked"]) == 5,
    {"files": [f["name"] for f in bt["files"]], "missing_on_disk": missing})

# ---------------------------------------------------------------- 3. 确认门控（未识别）
r = post("/mesh/parts/batch/confirm")
rec("parts-confirm-gate-before-identify",
    r.status_code >= 400 and code(r) == "TASK_STATE_INVALID", {"status": r.status_code, "code": code(r)})

# ---------------------------------------------------------------- 4. 批量识别
run = post("/mesh/parts/batch/run", {"sandbox": True}).json()
rec("parts-batch-run-20-parts",
    run.get("ok") and run["stats"]["visible_parts"] == 20 and run["stats"]["identified_files"] == 5,
    {"batch_id": run.get("batch_id"), "stats": run["stats"], "accuracy": run["batch"]["accuracy"]})

# 单个数模识别
one_run = post("/mesh/parts/batch/run", {"sandbox": True, "file_ids": ["P-03"]}).json()
rec("parts-single-file-run",
    one_run.get("ok") and one_run["batch"]["total"] == 1 and one_run["batch"]["done"] == 1,
    {"batch": one_run["batch"]})

# ---------------------------------------------------------------- 5. 未判定不可确认
r = post("/mesh/parts/batch/confirm")
rec("parts-confirm-gate-pending",
    r.status_code >= 400 and code(r) == "TASK_STATE_INVALID"
    and r.json().get("error", {}).get("detail", {}).get("pending_files") == 5,
    {"status": r.status_code, "detail": r.json().get("error", {}).get("detail")})

# ---------------------------------------------------------------- 6. 判定与撤销
j1 = post("/mesh/parts/batch/judge", {"file_id": "P-01", "verdict": "ok"}).json()
j2 = post("/mesh/parts/batch/judge", {"file_id": "P-01", "verdict": "ok"}).json()
rec("parts-judge-toggle",
    j1.get("judge") == "ok" and j2.get("judge") == "pending",
    {"first": j1.get("judge"), "again": j2.get("judge")})

jb = post("/mesh/parts/batch/judge", {"file_id": "P-01", "verdict": "bad"}).json()
rec("parts-judge-bad-unlock", jb.get("judge") == "bad" and jb.get("train_unlocked"),
    {"judge": jb.get("judge"), "train_unlocked": jb.get("train_unlocked")})

# 判 bad 后仍不可确认
r = post("/mesh/parts/batch/confirm")
rec("parts-confirm-gate-bad", r.status_code >= 400 and code(r) == "TASK_STATE_INVALID",
    {"status": r.status_code, "detail": r.json().get("error", {}).get("detail")})

# ---------------------------------------------------------------- 7. 标注回流
cr = post("/mesh/parts/correct", {"file_id": "P-01", "part": "内腔", "verdict": "label",
                                  "label": "尾段", "note": "自测：内腔应为尾段"}).json()
sid = cr.get("sample_id") or ""
bt2 = get("/mesh/parts/batch").json()
f01 = next(f for f in bt2["files"] if f["id"] == "P-01")
pmark = next((p for p in f01["parts"] if p["name"] == "内腔"), {})
rec("parts-correct-reflux",
    cr.get("ok") and sid.startswith("PT-") and f01["judge"] == "fixed"
    and pmark.get("status") == "corrected" and pmark.get("label") == "尾段",
    {"sample_id": sid, "judge": f01["judge"], "part": pmark})

lb = ROOT / "data" / "annotations" / "parts" / "labels.jsonl"
rec("parts-correct-labels-jsonl",
    lb.exists() and any(sid in ln for ln in lb.read_text(encoding="utf-8").splitlines()),
    {"path": str(lb)})

# 非法标注类别拦截
r = post("/mesh/parts/correct", {"file_id": "P-01", "part": "弹头", "label": "不存在的类别"})
rec("parts-correct-label-invalid", r.status_code >= 400 and code(r) == "VALIDATION_ERROR",
    {"status": r.status_code, "code": code(r)})

co = get("/mesh/parts/corrections").json()
rec("parts-corrections-pending",
    co["pending_by_model"].get("M-SEG-MS", 0) >= 1
    and any(x["sample_id"] == sid for x in co["items"]),
    {"pending": co["pending"], "by_model": co["pending_by_model"]})

# ---------------------------------------------------------------- 8. 训练门控与落库
r = post("/mesh/parts/train", {"model": "M-SEG-AIR", "epochs": 4})
rec("parts-train-no-sample", r.status_code >= 400 and code(r) == "TRAINING_SAMPLE_INSUFFICIENT",
    {"status": r.status_code, "code": code(r)})

r = post("/mesh/parts/train", {"model": "M-SEG-MS", "epochs": 4, "batch_size": 999})
rec("parts-train-param-invalid", r.status_code >= 400 and code(r) == "TRAINING_PARAM_INVALID",
    {"status": r.status_code, "code": code(r), "detail": r.json().get("error", {}).get("detail")})

tr = post("/mesh/parts/train", {"model": "M-SEG-MS", "epochs": 4}).json()
rid = tr.get("run_id") or ""
run_d = {}
for _ in range(60):
    time.sleep(0.4)
    run_d = get("/training/runs/" + rid).json()
    run_d = run_d.get("run") or run_d
    if run_d.get("status") in ("completed", "failed"):
        break
mm = next(m for m in get("/mesh/parts/batch").json()["models"] if m["id"] == "M-SEG-MS")
act = next((v for v in mm["versions"] if v["status"] == "active"), {})
co2 = get("/mesh/parts/corrections").json()
consumed = next((x for x in co2["items"] if x["sample_id"] == sid), {})
rec("parts-train-version-bump",
    run_d.get("status") == "completed" and act.get("ver") == tr.get("target_version")
    and mm["ver"] == tr.get("target_version") and consumed.get("refluxed") is True,
    {"run": run_d.get("status"), "target": tr.get("target_version"), "active": act.get("ver"),
     "refluxed": consumed.get("refluxed"), "acc": act.get("acc")})

# ---------------------------------------------------------------- 9. 全部判 ok → 确认放行
for fid in ("P-01", "P-02", "P-03", "P-04", "P-05"):
    cur = next(f for f in get("/mesh/parts/batch").json()["files"] if f["id"] == fid)
    if (cur.get("judge") or "pending") != "ok":
        post("/mesh/parts/batch/judge", {"file_id": fid, "verdict": "ok"})
cf = post("/mesh/parts/batch/confirm").json()
rec("parts-confirm-pass",
    cf.get("ok") and cf.get("confirmed") and cf["pending_files"] == 0 and cf["bad_files"] == 0,
    {"files": cf.get("identified_files"), "parts": cf.get("visible_parts")})

# ---------------------------------------------------------------- 10. 再识别轮次
before_conf = next(p["conf"] for f in get("/mesh/parts/batch").json()["files"]
                   if f["id"] == "P-01" for p in f["parts"] if p["name"] == "弹头")
ag = post("/mesh/parts/again", {"sandbox": True}).json()
after = next(f for f in ag["files"] if f["id"] == "P-01")
after_conf = next(p["conf"] for p in after["parts"] if p["name"] == "弹头")
rec("parts-again-round-conf",
    ag.get("ok") and ag["round"] == 1 and abs(after_conf - before_conf - 0.02) < 1e-6
    and (after.get("judge") or "pending") == "pending",
    {"round": ag["round"], "conf_before": before_conf, "conf_after": after_conf,
     "judge_reset": after.get("judge")})

# ---------------------------------------------------------------- 11. 建任务参数校验
r = post("/tasks", {"model_path": DEMO, "sandbox": True, "target_size": 0.001, "min_size": 0.5})
rec("task-param-min-gt-target", r.status_code >= 400 and code(r) == "PARAM_INVALID",
    {"status": r.status_code, "detail": r.json().get("error", {}).get("detail")})

r = post("/tasks", {"model_path": DEMO, "sandbox": True, "farfield_shape": "cone"})
rec("task-param-farfield-invalid", r.status_code >= 400 and code(r) == "PARAM_INVALID",
    {"status": r.status_code, "code": code(r)})

r = post("/tasks", {"model_path": DEMO, "sandbox": True, "growth_rate": 5})
rec("task-param-growth-invalid", r.status_code >= 400 and code(r) == "PARAM_INVALID",
    {"status": r.status_code, "code": code(r)})

# ---------------------------------------------------------------- 12. 向导默认待审 / 显式自动确认
t_draft = post("/tasks", {"title": "自测·向导默认待审", "model_path": DEMO, "sandbox": True,
                          "strategy": "fine1", "mach": 6.0}).json()
rec("task-wizard-default-draft",
    t_draft.get("status") == "draft" and t_draft["params"]["strategy"] == "fine1"
    and t_draft["params"]["mach"] == 6.0,
    {"task": t_draft.get("task_id"), "status": t_draft.get("status"),
     "strategy": t_draft["params"].get("strategy_label")})

t = post("/tasks", {"title": "自测·02 全流程", "model_path": DEMO, "sandbox": True,
                    "strategy": "fine2", "mach": 6.0, "auto_approve": True}).json()
tid = t["task_id"]
rec("task-wizard-auto-approve", t.get("auto_approved") and t.get("status") in ("queued", "running"),
    {"task": tid, "status": t.get("status")})

d = poll_task(tid)
rec("task-8stage-completed",
    d.get("status") == "completed" and len(d.get("stages", [])) == 8
    and all(x["status"] == "success" for x in d["stages"]),
    {"status": d.get("status"), "stages": [(x["stage_key"], x["status"]) for x in d.get("stages", [])]})

# ---------------------------------------------------------------- 13. 产物版本与报告
vs = get(f"/tasks/{tid}/versions").json()
rec("task-artifact-version-v1",
    len(vs["items"]) == 1 and vs["current"] == "v1"
    and any(f["name"] == "mesh-report.md" for f in vs["items"][0]["files"]),
    {"versions": [v["version"] for v in vs["items"]],
     "files": [f["name"] for f in vs["items"][0]["files"]]})

rp = get(f"/tasks/{tid}/report").json()
rec("task-report-5-sections",
    all(k in rp.get("content", "") for k in ("## 1. 结论", "## 2. 方法", "## 3. 关键数据",
                                             "## 4. 产物", "## 5. 限制")),
    {"version": rp.get("version"), "len": len(rp.get("content", ""))})

# ---------------------------------------------------------------- 14. 人工确认门控
r = post(f"/tasks/{tid}/review", {"verdict": "bad"})
rec("mesh-review-bad-needs-rootcause", r.status_code >= 400 and code(r) == "VALIDATION_ERROR",
    {"status": r.status_code, "code": code(r)})

r = post(f"/tasks/{tid}/review", {"verdict": "bad", "root_cause": "params"})
rec("mesh-review-bad-needs-reason", r.status_code >= 400 and code(r) == "VALIDATION_ERROR",
    {"status": r.status_code, "code": code(r)})

rv = post(f"/tasks/{tid}/review", {"verdict": "bad", "root_cause": "geometry",
                                   "reason": "自测：尾缘仍有缝隙"}).json()
fc = get("/flow/context").json()
rec("mesh-review-bad-geometry-loopback",
    rv.get("ok") and rv.get("loopback") and fc.get("loopback") and not fc.get("partsConfirmed"),
    {"next": rv.get("next"), "flow_loopback": fc.get("loopback"), "reason": fc.get("loopReason")})

rv2 = post(f"/tasks/{tid}/review", {"verdict": "good"}).json()
gr = get(f"/tasks/{tid}/review").json()
rec("mesh-review-good-adopt",
    rv2.get("ok") and gr.get("verdict") == "good" and gr.get("reviewer"),
    {"verdict": gr.get("verdict"), "reviewer": gr.get("reviewer"), "next": rv2.get("next")})

# 未完成任务不可确认
t2 = post("/tasks", {"title": "自测·待审不可确认", "model_path": DEMO, "sandbox": True}).json()
r = post(f"/tasks/{t2['task_id']}/review", {"verdict": "good"})
rec("mesh-review-gate-not-completed", r.status_code >= 400 and code(r) == "TASK_STATE_INVALID",
    {"status": r.status_code, "code": code(r)})

# ---------------------------------------------------------------- 15. 失败注入 + 调参重试
tf = post("/tasks", {"title": "自测·水密失败注入", "model_path": "x.iges", "sandbox": True,
                     "sandbox_fail": "watertight", "auto_approve": True}).json()
tfid = tf["task_id"]
df = poll_task(tfid, timeout=60)
rec("task-failure-injection", df.get("status") == "failed" and df.get("error_code") == "WATERTIGHT_FREE_EDGE",
    {"status": df.get("status"), "code": df.get("error_code")})

fcard = get(f"/tasks/{tfid}/failure").json()
rec("task-failure-evidence-card",
    fcard.get("code") == "WATERTIGHT_FREE_EDGE" and len(fcard.get("actions", [])) >= 3
    and fcard.get("category"),
    {"code": fcard.get("code"), "category": fcard.get("category"),
     "actions": [a["key"] for a in fcard.get("actions", [])]})

# 调参重试：越界参数应被拦下，不消耗重试次数
r = post(f"/tasks/{tfid}/retry", {"mode": "resume", "params": {"growth_rate": 9}})
rec("task-retry-param-invalid", r.status_code >= 400 and code(r) == "PARAM_INVALID",
    {"status": r.status_code, "code": code(r)})

rt = post(f"/tasks/{tfid}/retry", {"mode": "resume",
                                   "params": {"model_path": DEMO, "sandbox_fail": ""}}).json()
rec("task-retry-params-applied", rt.get("attempt") == 1 and rt.get("from_stage") == "watertight",
    {"attempt": rt.get("attempt"), "from_stage": rt.get("from_stage")})
poll_task(tfid)

# 已完成任务再跑一遍（原型「参数/阶段问题，在 02 内调参重跑」）→ 新版本 v2，旧版 v1 保留
rr = post(f"/tasks/{tid}/rerun", {"params": {"strategy": "base"}})
d4 = poll_task(tid)
vs2 = get(f"/tasks/{tid}/versions").json()
rec("task-rerun-new-version",
    rr.status_code == 200 and d4.get("status") == "completed"
    and vs2["current"] == "v2" and len(vs2["items"]) == 2,
    {"status": rr.status_code, "task_status": d4.get("status"),
     "versions": [v["version"] for v in vs2["items"]]})

rp1 = get(f"/tasks/{tid}/report?version=v1")
rp2 = get(f"/tasks/{tid}/report?version=v2")
rec("task-report-version-isolated",
    rp1.status_code == 200 and rp2.status_code == 200
    and rp1.json().get("version") == "v1" and rp2.json().get("version") == "v2"
    and "加密两档" in rp1.json()["content"] and "基准网格" in rp2.json()["content"],
    {"v1": rp1.json().get("version"), "v2": rp2.json().get("version"),
     "v1_strategy": [ln for ln in rp1.json().get("content", "").split("\n") if "网格策略" in ln],
     "v2_strategy": [ln for ln in rp2.json().get("content", "").split("\n") if "网格策略" in ln]})

# 重跑后人工确认状态应重置（新产物需重新确认）
gr2 = get(f"/tasks/{tid}/review").json()
rec("task-rerun-resets-review", (gr2.get("verdict") or "none") == "none",
    {"verdict": gr2.get("verdict")})

# ---------------------------------------------------------------- 汇总
passed = sum(1 for x in results if x["ok"])
print(f"\n===== 02 专项回归：{passed}/{len(results)} PASS =====", flush=True)
(OUT / "mesh_smoke.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
sys.exit(0 if passed == len(results) else 1)
