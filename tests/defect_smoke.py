"""02A 脏几何识别与处理 · 专项回归

覆盖点（对齐原型 v3.13.4）：
  1. 缺陷目录口径：11 类 / 36 方法条目 / 13 默认
  2. 真实识别缺权重 → MODEL_MISSING，沙箱可跑通
  3. 识别产出两级结果（明细 detections + 汇总 summary）与默认方案
  4. 空方案不可执行（VALIDATION_ERROR）
  5. 未执行处理不可人工确认（TASK_STATE_INVALID）
  6. 人工确认 fail → 轮次 +1、回到识别、标记回环、清空干净数模
  7. 回环第 2 轮识别新增缺陷类型 leak（原型 LOOP_FINDINGS）
  8. 人工确认 pass → 放行干净数模、写轮次记录、handoff_ready
  9. 识别判定 bad → 解锁标注/增量训练入口；再点同按钮（none）撤销判定
 10. 分部件：未判定 ok 不可确认（TASK_STATE_INVALID）
 11. 纠正/标注回流 → annotation_sample + labels.jsonl + judge=fixed + 明细 corrected 标记
 12. 回流明细按模型聚合待训练数
 13. 无待回流样本不可训练（TRAINING_SAMPLE_INSUFFICIENT）
 14. 增量训练真实落库：training_run → 新版本 active + 样本消费 refluxed=1
 15. 模型版本启用/停用/回滚走真实模型库（DF-*）

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe platform\\tests\\defect_smoke.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests

B = "http://127.0.0.1:8010/api/v1"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "logs" / "tests"
OUT.mkdir(parents=True, exist_ok=True)

results: list[dict] = []


def rec(name: str, ok: bool, detail) -> None:
    results.append({"test": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " :: " + str(detail)[:300], flush=True)


s = requests.Session()


def get(p, timeout=30):
    return s.get(B + p, timeout=timeout)


def post(p, body=None, timeout=60):
    return s.post(B + p, json=body if body is not None else {}, timeout=timeout)


def patch(p, body=None, timeout=30):
    return s.patch(B + p, json=body if body is not None else {}, timeout=timeout)


# ---------------------------------------------------------------- 0. 身份与复位
s.post(B + "/users/switch", json={"user_id": "u-admin"}, timeout=10)

# 复位会话到第 1 轮，保证回归可重复
patch("/defect/state", {"round": 1, "processStatus": "idle", "review": "none",
                        "cleanFiles": [], "loopback": False, "loopReason": "", "judge": {}})

# ---------------------------------------------------------------- 1. 目录口径
m = get("/defect/methods").json()
c = m["counts"]
rec("defect-catalog-11-36-13",
    c["types"] == 11 and c["methods"] == 36 and c["defaults"] == 13, c)

models = get("/defect/models").json()
# 每个模型至少登记 3 个版本（增量训练会追加，故不做等值断言）；
# 恰好 1 个 active；权重未提供 → available 恒 false。
rec("defect-models-versions",
    len(models["items"]) == 11
    and all(len(x["versions"]) >= 3 for x in models["items"])
    and all(sum(1 for v in x["versions"] if v["status"] == "active") == 1 for x in models["items"])
    and all(x["available"] is False for x in models["items"]),
    {"models": len(models["items"]),
     "versions": [len(x["versions"]) for x in models["items"]]})

# ---------------------------------------------------------------- 2. 真实识别缺权重
r = post("/defect/identify", {"sandbox": False})
d = r.json()
rec("defect-real-model-missing",
    r.status_code in (400, 409, 503) and (d.get("code") == "MODEL_MISSING"
                                        or d.get("error", {}).get("code") == "MODEL_MISSING"),
    {"status": r.status_code, "body": d})

# ---------------------------------------------------------------- 3. 沙箱识别
st = get("/defect/state").json()
files = st.get("files") or []
idn = post("/defect/identify", {"sandbox": True, "round": 1}).json()
rec("defect-identify-sandbox",
    idn.get("ok") and idn.get("detections") and idn.get("summary") and idn.get("default_plan"),
    {"files": idn.get("file_count"), "types": idn.get("type_count"),
     "defects": idn.get("defect_count"), "summary_rows": len(idn.get("summary") or [])})

# 两级结果一致性：汇总数量之和 == 明细数量之和
tot_detail = sum(x["count"] for x in idn["detections"])
tot_sum = sum(x["count"] for x in idn["summary"])
rec("defect-summary-consistent", tot_detail == tot_sum == idn["defect_count"],
    {"detail": tot_detail, "summary": tot_sum, "reported": idn["defect_count"]})

# ---------------------------------------------------------------- 4. 空方案拦截
r = post("/defect/plan/execute", {"plan": {}})
d = r.json()
rec("defect-empty-plan-blocked",
    r.status_code >= 400 and (d.get("code") == "VALIDATION_ERROR"
                              or d.get("error", {}).get("code") == "VALIDATION_ERROR"),
    {"status": r.status_code, "body": d})

# ---------------------------------------------------------------- 5. 未执行不可确认
r = post("/defect/review", {"verdict": "pass"})
d = r.json()
rec("defect-review-gate-before-execute",
    r.status_code >= 400 and (d.get("code") == "TASK_STATE_INVALID"
                              or d.get("error", {}).get("code") == "TASK_STATE_INVALID"),
    {"status": r.status_code, "body": d})

# ---------------------------------------------------------------- 6. 执行 + fail 回环
ex = post("/defect/plan/execute", {"plan": idn["default_plan"],
                                   "before": idn["defect_count"], "round": 1}).json()
rec("defect-plan-execute", ex.get("ok") and ex.get("planExecuted"),
    {"types": ex.get("type_count"), "methods": ex.get("method_count"),
     "before": ex.get("before_count"), "after": ex.get("after_count")})

rv = post("/defect/review", {"verdict": "fail", "reason": "自测：孔洞未封净，换 Shrink Wrap 再来"}).json()
rec("defect-review-fail-loopback",
    rv.get("review") == "fail" and rv.get("round") == 2 and rv.get("loopback")
    and rv.get("next_tab") == "ident" and rv.get("clean_count") == 0,
    {"round": rv.get("round"), "new_defect_type": rv.get("new_defect_type"),
     "next_tab": rv.get("next_tab")})

st2 = get("/defect/state").json()
rec("defect-state-after-fail",
    st2["round"] == 2 and st2["process"]["status"] == "idle"
    and not st2["cleanFiles"] and st2["loopback"],
    {"round": st2["round"], "process": st2["process"]["status"],
     "clean": len(st2["cleanFiles"]), "loopback": st2["loopback"]})

# ---------------------------------------------------------------- 7. 第 2 轮新增缺陷
idn2 = post("/defect/identify", {"sandbox": True, "round": 2}).json()
loop_new = [x for x in idn2["detections"] if x.get("loop_new")]
rec("defect-round2-new-type",
    idn2.get("round") == 2 and any(x["type"] == "leak" for x in loop_new),
    {"round": idn2.get("round"), "loop_new": [(x["type"], x["file"]) for x in loop_new]})

# ---------------------------------------------------------------- 8. pass 放行
post("/defect/plan/execute", {"plan": idn2["default_plan"],
                              "before": idn2["defect_count"], "round": 2})
rv2 = post("/defect/review", {"verdict": "pass", "note": "自测：第二轮人工确认通过"}).json()
rec("defect-review-pass-handoff",
    rv2.get("review") == "pass" and rv2.get("handoff_ready") and rv2.get("clean_count", 0) > 0,
    {"round": rv2.get("round"), "clean_count": rv2.get("clean_count"),
     "cleanFiles": (rv2.get("cleanFiles") or [])[:3]})

rd = get("/defect/rounds").json()["items"]
uniq = len({x["round"] for x in rd}) == len(rd)  # 每轮只允许一条记录（去重主键）
rec("defect-round-history",
    uniq and any(x["result"] == "fail" and x["round"] == 1 for x in rd)
    and any(x["result"] == "pass" and x["round"] == 2 for x in rd),
    [(x["round"], x["result"], x["method_count"]) for x in rd[:6]])

# ---------------------------------------------------------------- 9. 识别判定解锁训练
f0 = (idn2.get("files") or ["demo.step"])[0]
j = post("/defect/judge", {"file": f0, "verdict": "bad"}).json()
rec("defect-judge-unlock-train", j.get("ok") and j.get("train_unlocked"),
    {"file": f0, "judge": j.get("judge"), "train_unlocked": j.get("train_unlocked")})

# 原型 setJudge：再点同一按钮 = 撤销（verdict=none）
jn = post("/defect/judge", {"file": f0, "verdict": "none"}).json()
rec("defect-judge-toggle-none",
    jn.get("ok") and f0 not in (jn.get("judge") or {}) and not jn.get("train_unlocked"),
    {"file": f0, "judge": jn.get("judge"), "train_unlocked": jn.get("train_unlocked")})

# ---------------------------------------------------------------- 10. 分部件门控
dom = get("/mesh/parts/domains").json()
rec("parts-domains-4", len(dom["items"]) == 4 and len(dom["labels"]) == 7,
    {"domains": [x["id"] for x in dom["items"]]})

patch("/mesh/parts/state", {"judge": "", "confirmed": 0, "parts": []})
r = post("/mesh/parts/confirm", {})
d = r.json()
rec("parts-confirm-gate",
    r.status_code >= 400 and (d.get("code") == "TASK_STATE_INVALID"
                              or d.get("error", {}).get("code") == "TASK_STATE_INVALID"),
    {"status": r.status_code, "body": d})

pi = post("/mesh/parts/identify", {"domain": "missile", "sandbox": True}).json()
rec("parts-identify", bool(pi.get("parts") or pi.get("items")),
    {"keys": list(pi.keys())[:8]})

pj = post("/mesh/parts/judge", {"verdict": "ok"}).json()
pc = post("/mesh/parts/confirm", {}).json()
rec("parts-judge-then-confirm", pj.get("ok") and pc.get("ok"),
    {"judge": pj.get("judge"), "confirmed": pc.get("confirmed")})

# ---------------------------------------------------------------- 11. 纠正/标注回流
# 复位到第 1 轮干净现场（判 bad 已重置处理态，重新识别一遍便于取明细）
patch("/defect/state", {"round": 1, "processStatus": "idle", "review": "none",
                        "cleanFiles": [], "loopback": False, "loopReason": "", "judge": {}})
idn3 = post("/defect/identify", {"sandbox": True, "round": 1}).json()
det0 = idn3["detections"][0]
cf, ct = det0["file"], det0["type"]
# 纠正为「误检」并给出修正数量
cr = post("/defect/correct", {"file": cf, "type": ct, "verdict": "false",
                              "location": det0.get("location") or "",
                              "count": max(0, int(det0.get("count") or 1) - 1),
                              "note": "自测：该处为工艺孔，非缺陷"}).json()
sid = cr.get("sample_id") or ""
st3 = get("/defect/state").json()
marked = any(x.get("corrected") for x in st3["detections"]
             if x.get("file") == cf and x.get("type") == ct)
rec("defect-correct-reflux",
    cr.get("ok") and sid.startswith("DC-") and st3["judge"].get(cf) == "fixed" and marked,
    {"sample_id": sid, "judge": st3["judge"].get(cf), "corrected_mark": marked,
     "model": cr.get("model")})

lb = ROOT / "data" / "annotations" / "defect" / "labels.jsonl"
has_jsonl = lb.exists() and any(sid in ln for ln in lb.read_text(encoding="utf-8").splitlines())
rec("defect-correct-labels-jsonl", has_jsonl, {"path": str(lb), "hit": has_jsonl})

# ---------------------------------------------------------------- 12. 回流明细聚合
co = get("/defect/corrections").json()
rec("defect-corrections-pending",
    co.get("pending", 0) >= 1 and co["pending_by_model"].get(ct, 0) >= 1
    and any(x["sample_id"] == sid for x in co["items"]),
    {"total": co.get("total"), "pending": co.get("pending"),
     "pending_by_model": co.get("pending_by_model")})

# ---------------------------------------------------------------- 13. 无样本不可训练
# 挑一个本轮没有回流样本的缺陷类型（11 类里除 ct 之外任选）
other = next(x["model_id"] for x in models["items"] if x["model_id"] != ct)
r = post("/defect/train", {"model": other, "epochs": 4})
d = r.json()
rec("defect-train-no-sample",
    r.status_code >= 400 and (d.get("code") == "TRAINING_SAMPLE_INSUFFICIENT"
                              or d.get("error", {}).get("code") == "TRAINING_SAMPLE_INSUFFICIENT"),
    {"model": other, "status": r.status_code,
     "code": d.get("code") or d.get("error", {}).get("code")})

# 参数越界拦截
r = post("/defect/train", {"model": ct, "epochs": 999})
d = r.json()
rec("defect-train-param-invalid",
    r.status_code >= 400 and (d.get("code") == "TRAINING_PARAM_INVALID"
                              or d.get("error", {}).get("code") == "TRAINING_PARAM_INVALID"),
    {"status": r.status_code, "code": d.get("code") or d.get("error", {}).get("code")})

# ---------------------------------------------------------------- 14. 增量训练真实落库
mm_before = next(x for x in get("/defect/models").json()["items"] if x["model_id"] == ct)
tr = post("/defect/train", {"model": ct, "epochs": 4, "lr": 0.001, "batch_size": 8}).json()
rid = tr.get("run_id") or ""
rec("defect-train-start", tr.get("ok") and rid.startswith("TR-") and tr.get("target_version"),
    {"run_id": rid, "baseline": tr.get("baseline_version"), "target": tr.get("target_version"),
     "pending_samples": tr.get("pending_samples")})

run = {}
for _ in range(60):
    time.sleep(0.4)
    run = get("/training/runs/" + rid).json()
    run = run.get("run") or run
    if run.get("status") in ("completed", "failed"):
        break
rec("defect-train-completed",
    run.get("status") == "completed" and run.get("progress") == 100 and run.get("epoch") == 4,
    {"status": run.get("status"), "progress": run.get("progress"), "epoch": run.get("epoch"),
     "reason": run.get("reason")})

mm_after = next(x for x in get("/defect/models").json()["items"] if x["model_id"] == ct)
tgt = tr.get("target_version")
act = next((v for v in mm_after["versions"] if v["status"] == "active"), {})
co2 = get("/defect/corrections").json()
consumed = next((x for x in co2["items"] if x["sample_id"] == sid), {})
# 断言「新版本已入表且自动启用 + 样本已消费」；版本总数会随重复运行累积，不做绝对数断言
rec("defect-train-version-bump",
    any(v["version"] == tgt for v in mm_after["versions"])
    and act.get("version") == tgt and mm_after["version"] == tgt
    and consumed.get("refluxed") is True,
    {"target": tgt, "versions_after": [v["version"] for v in mm_after["versions"]],
     "active": act.get("version"), "model_version": mm_after["version"],
     "sample_refluxed": consumed.get("refluxed"), "acc": act.get("acc")})

# ---------------------------------------------------------------- 15. 版本启用/停用/回滚
vid_new = act.get("version_id") or (mm_after["base_model"] + ":" + tgt)
vid_old = next((v["version_id"] for v in mm_after["versions"] if v["status"] != "active"), "")
en = post("/models/" + quote(vid_new, safe="") + "/enable")
rec("defect-version-enable", en.status_code == 200 and (en.json().get("ok") is not False),
    {"version": vid_new, "status": en.status_code, "body": str(en.json())[:160]})

rb = post("/models/" + quote(vid_old, safe="") + "/rollback")
mm_rb = next(x for x in get("/defect/models").json()["items"] if x["model_id"] == ct)
act_rb = next((v for v in mm_rb["versions"] if v["status"] == "active"), {})
rec("defect-version-rollback",
    rb.status_code == 200 and act_rb.get("version_id") == vid_old,
    {"target": vid_old, "status": rb.status_code, "active_after": act_rb.get("version_id")})

# ---------------------------------------------------------------- 汇总
passed = sum(1 for x in results if x["ok"])
print(f"\n===== 02A 专项回归：{passed}/{len(results)} PASS =====", flush=True)
(OUT / "defect_smoke.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
sys.exit(0 if passed == len(results) else 1)
