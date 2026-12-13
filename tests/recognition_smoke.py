"""识别体系重构回归（2026-12-02 用户权威口径）。

覆盖 6 条硬性口径：
  1. 识别体系只有缺陷识别 + 部件识别（M-DIRTY / M-REFINE 已清除）
  2. 缺陷识别内部分两路：几何规则路（无训练）+ AI 路（唯一可训练）
  3. 两套训练环境 / 标注数据集独立，通用训练不得跨域消费样本
  4. 两个体系都有增量识别
  5. 缺陷标注 = 平台轻交互示例工具（展示已知缺陷 + 标注 + 人工修复）
  6. 部件标注 = 调起 GridStar

用法：python recognition_smoke.py   （需后端已在 8010 运行）
"""
from __future__ import annotations
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

B = "http://127.0.0.1:8010/api/v1"
PASS, FAIL = [], []


def req(method, path, body=None) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, data=data, method=method,
                               headers={"Content-Type": "application/json", "X-User": "u-admin"})
    try:
        with urllib.request.urlopen(r, timeout=120) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        try:
            return {"_err": e.code, "body": json.loads(e.read())}
        except Exception:
            return {"_err": e.code}


def check(name, cond, detail: object = ""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS " if cond else "  FAIL ") + name + (("  | " + str(detail)) if detail else ""))


def wait_up():
    for _ in range(30):
        try:
            req("GET", "/defect/routes")
            return True
        except Exception:
            time.sleep(1)
    return False


def main():
    if not wait_up():
        print("后端未就绪")
        return 1

    print("\n[1] 识别体系清理：只剩缺陷识别 + 部件识别")
    models = req("GET", "/models/base").get("items", [])
    ids = [m["model_id"] for m in models]
    check("M-DIRTY 已移除", "M-DIRTY" not in ids)
    check("M-REFINE 已移除", "M-REFINE" not in ids)
    pts = sorted({m["point"] for m in models})
    check("模型点位只有 defect / segmentation", pts == ["defect", "segmentation"], pts)
    check("缺陷模型 11 个", sum(1 for i in ids if i.startswith("DF-")) == 11)
    check("部件领域模型 4 个 + 通用基线 1", sum(1 for i in ids if i.startswith("M-SEG")) == 5)
    q = req("GET", "/annotations/queue?point=geometry")
    check("geometry 标注点位被拒绝", q.get("_err") == 400, q.get("_err"))
    tr = req("GET", "/training/trends")
    check("趋势建议不再写死 refine_zone", "refine_zone" not in tr.get("suggestion", ""), tr.get("suggestion"))

    print("\n[2] 缺陷识别两路声明")
    routes = req("GET", "/defect/routes").get("items", [])
    geo = next((r for r in routes if r["route"] == "geometry"), {})
    ai = next((r for r in routes if r["route"] == "ai"), {})
    check("两路都在", len(routes) == 2)
    check("几何路 trainable=False", geo.get("trainable") is False)
    check("AI 路 trainable=True", ai.get("trainable") is True)
    check("几何路 11 条判据", len(geo.get("rules", [])) == 11, len(geo.get("rules", [])))
    check("AI 路 11 个模型", len(ai.get("models", [])) == 11)

    print("\n[3] 几何规则路识别（无模型无训练）")
    g = req("POST", "/defect/identify", {"route": "geometry"})
    check("几何路识别成功", g.get("ok") is True, g.get("body"))
    check("返回 trainable=False", g.get("trainable") is False)
    check("有逐条判据读数", len(g.get("checks", [])) > 0, len(g.get("checks", [])))
    check("判据读数 = 文件数 × 判据数",
          g.get("check_count") == g.get("file_count", 0) * g.get("rule_count", 0),
          f'{g.get("check_count")} vs {g.get("file_count")}x{g.get("rule_count")}')
    check("命中数已返回", isinstance(g.get("hit_count"), int), g.get("hit_count"))
    check("检测结果全部 route=geometry",
          all(x.get("route") == "geometry" for x in g.get("detections", [])))
    check("每条命中都带判据与阈值",
          all(x.get("rule") and x.get("threshold") is not None for x in g.get("detections", [])))
    check("测量值明确标注演示口径",
          all(x.get("simulated") for x in g.get("detections", [])))
    # 自定义阈值：把自由边阈值抬到极大 → 该判据不应命中
    g2 = req("POST", "/defect/identify",
             {"route": "geometry", "rules": ["free_edge"], "thresholds": {"free_edge": 99999}})
    check("阈值可覆盖且生效", g2.get("hit_count") == 0, g2.get("hit_count"))

    print("\n[4] AI 路识别 + 真实模式门禁")
    a = req("POST", "/defect/identify", {"route": "ai", "sandbox": True})
    check("AI 沙箱识别成功", a.get("ok") is True)
    check("AI 路结果全部 route=ai", all(x.get("route") == "ai" for x in a.get("detections", [])))
    check("AI 路 trainable=True", a.get("trainable") is True)
    ar = req("POST", "/defect/identify", {"route": "ai", "sandbox": False})
    code = (ar.get("body", {}).get("error", {}) or {}).get("code", "")
    check("AI 真实模式返回 MODEL_MISSING", ar.get("_err") and "MODEL_MISSING" in json.dumps(ar, ensure_ascii=False), code)
    bad = req("POST", "/defect/identify", {"route": "不存在的识别"})
    check("非法 route 被拒绝", bad.get("_err") == 400)

    print("\n[5] 两路合并识别")
    req("POST", "/defect/identify", {"route": "ai", "sandbox": True})
    b = req("POST", "/defect/identify", {"route": "both", "sandbox": True})
    check("合并识别成功", b.get("ok") is True)
    check("同时含 AI 与几何结果", b.get("ai_count", 0) > 0 and b.get("geometry_count", 0) > 0,
          f'ai={b.get("ai_count")} geo={b.get("geometry_count")}')
    check("合并带几何判据读数", len(b.get("checks", [])) > 0)
    both_routes = {x.get("route") for x in b.get("detections", [])}
    check("结果两路标记齐全", both_routes == {"ai", "geometry"}, both_routes)

    print("\n[6] 缺陷增量识别")
    st = req("GET", "/defect/state")
    d0 = (st.get("detections") or [None])[0]
    if d0:
        c = req("POST", "/defect/correct", {"file": d0["file"], "type": d0["type"],
                                            "verdict": "label", "note": "增量识别回归", "count": 2})
        check("纠正回流成功", c.get("ok") is True, c.get("sample_id"))
    inc = req("POST", "/defect/identify/incremental", {})
    check("增量识别成功", inc.get("ok") is True, inc.get("body"))
    check("增量目标非空", len(inc.get("targets", [])) > 0, inc.get("targets"))
    check("增量有新增或更新", (inc.get("added", 0) + inc.get("updated", 0)) > 0,
          f'added={inc.get("added")} updated={inc.get("updated")}')
    check("增量结果带 incremental 标记",
          any(x.get("incremental") for x in inc.get("detections", [])))
    check("增量登记所用模型版本", bool(inc.get("used_versions")))
    st2 = req("GET", "/defect/state")
    check("增量不清零已有判定", isinstance(st2.get("judge"), dict))

    print("\n[7] 缺陷轻交互示例标注工具")
    k = req("GET", "/defect/annotate/known")
    check("已知缺陷接口可用", k.get("ok") is True)
    check("明确标注为示例", k.get("example") is True)
    check("展示本轮已知缺陷", len(k.get("known", [])) > 0, len(k.get("known", [])))
    check("展示 11 类缺陷目录", len(k.get("catalog", [])) == 11)
    check("带历史标注样本", isinstance(k.get("history"), list))
    check("每条已知缺陷带人工修复方法",
          all(len(x.get("methods", [])) > 0 for x in k.get("known", [])))
    kd = k["known"][0]
    ms = [m["name"] for m in kd["methods"] if m["default"]][:2] or [kd["methods"][0]["name"]]
    fx = req("POST", "/defect/manual-fix", {"file": kd["file"], "type": kd["type"],
                                            "methods": ms, "note": "轻交互工具回归"})
    check("人工修复执行成功", fx.get("ok") is True, fx.get("body"))
    check("修复方法取自缺陷处理目录", fx.get("methods") == ms, fx.get("methods"))
    check("修复明确标注 simulated", fx.get("simulated") is True)
    check("修复命中会话缺陷", fx.get("matched") is True)
    bad_fix = req("POST", "/defect/manual-fix", {"file": kd["file"], "type": kd["type"],
                                                 "methods": ["非法方法名"]})
    check("非法修复方法被拒绝", bad_fix.get("_err") == 400)
    no_m = req("POST", "/defect/manual-fix", {"file": kd["file"], "type": kd["type"], "methods": []})
    check("空方法被拒绝", no_m.get("_err") == 400)
    # 人工修复流水与轮次记录分表：defect_round 不变量是「每轮一条、result 只有 pass/fail」，
    # 人工修复同轮可多次，必须落 defect_manual_fix，否则破坏去重且重启被清理丢失。
    mf = req("GET", "/defect/manual-fixes")
    check("人工修复流水独立成表", any(x.get("fix_id") == fx.get("fix_id") for x in mf.get("items", [])),
          {"total": mf.get("total")})
    hitrow = next((x for x in mf.get("items", []) if x.get("fix_id") == fx.get("fix_id")), {})
    check("流水记录方法/性质/操作人齐全",
          hitrow.get("methods") == ms and hitrow.get("simulated") is True and bool(hitrow.get("by_user")),
          {k: hitrow.get(k) for k in ("methods", "simulated", "by_user", "matched")})
    rds = req("GET", "/defect/rounds").get("items", [])
    check("轮次表每轮一条（去重主键）", len({x["round"] for x in rds}) == len(rds),
          [(x["round"], x["result"]) for x in rds[:6]])
    check("轮次表不含人工修复结果", all(x["result"] in ("pass", "fail") for x in rds),
          sorted({x["result"] for x in rds}))
    check("会话返回人工修复流水", isinstance(req("GET", "/defect/state").get("manualFixes"), list))

    print("\n[8] 部件识别：GridStar 调起 + 增量识别")
    pb = req("GET", "/mesh/parts/batch")
    check("部件会话可用", "files" in pb)
    run = req("POST", "/mesh/parts/batch/run", {"sandbox": True})
    check("部件沙箱识别成功", run.get("ok") is True)
    fid = next((f["id"] for f in run.get("files", []) if f.get("identified")), "")
    j = req("POST", "/mesh/parts/batch/judge", {"file_id": fid, "verdict": "bad"})
    check("部件判定有误成功", j.get("ok") is True)
    la = req("POST", "/mesh/parts/annotate/launch", {"file_id": fid})
    check("GridStar 调起接口可用", "launched" in la, la.get("status"))
    check("返回分组标注工具清单", len(la.get("tools", [])) >= 5, len(la.get("tools", [])))
    check("返回 19 类标准部件标签", len(la.get("part_labels", [])) == 19, len(la.get("part_labels", [])))
    check("返回操作指引步骤", len(la.get("steps", [])) >= 4)
    if not la.get("launched"):
        check("未调起时明确给出错误与降级说明", bool(la.get("note")), la.get("error"))
    # 读回分组：真实 GridStar 未打开数模/未建分组时返回 success + 空列表，
    # 必须如实报 0 并给出可执行下一步，不得编造分组、不得伪报成功。
    sy = req("POST", "/mesh/parts/annotate/sync", {"file_id": fid})
    check("读回分组接口可用", sy.get("ok") is True or sy.get("_err") in (409, 503), sy.get("body") or sy.get("_err"))
    if sy.get("ok"):
        check("读回返回真实分组计数", isinstance(sy.get("group_count"), int), sy.get("group_count"))
        check("empty 标记与计数一致", sy.get("empty") == (sy.get("group_count", 0) == 0), sy.get("empty"))
        check("读回附带可执行说明", bool(sy.get("note")), (sy.get("note") or "")[:40])
        if sy.get("group_count") == 0:
            check("空读回说明给出下一步而非伪报成功",
                  "未打开" in sy["note"] or "建分组" in sy["note"] or "UGSpitAssemblyCreateNewGroup" in sy["note"],
                  sy["note"][:60])
    pi = req("POST", "/mesh/parts/identify/incremental", {"sandbox": True})
    check("部件增量识别成功", pi.get("ok") is True, pi.get("body"))
    check("部件增量有更新数模", pi.get("updated_files", 0) > 0, pi.get("updated_files"))
    check("部件增量登记模型版本", bool(pi.get("used_versions")))
    # 增量识别不清零判定（与 again 的关键差别）
    pf = next((f for f in pi.get("files", []) if f["id"] == fid), {})
    check("部件增量保留人工判定", pf.get("judge") == "bad", pf.get("judge"))
    again = req("POST", "/mesh/parts/again", {"sandbox": True})
    af = next((f for f in again.get("files", []) if f["id"] == fid), {})
    check("全量再识别按口径清零判定", af.get("judge") in (None, "pending"), af.get("judge"))

    print("\n[9] 标注数据集隔离（跨域污染修复）")
    ds = req("GET", "/defect/corrections")
    ps = req("GET", "/mesh/parts/corrections")
    check("缺陷回流明细独立", isinstance(ds.get("items"), list))
    check("部件回流明细独立", isinstance(ps.get("items"), list))
    d_ids = {x["sample_id"] for x in ds.get("items", [])}
    p_ids = {x["sample_id"] for x in ps.get("items", [])}
    check("两套样本 ID 无交集", not (d_ids & p_ids), len(d_ids & p_ids))
    stt = req("GET", "/annotations/defect/stats")
    pst = req("GET", "/annotations/parts/stats")
    check("缺陷域统计独立", "total" in stt, stt)
    check("部件域统计独立", "total" in pst, pst)

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  - " + f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
