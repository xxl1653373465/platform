from __future__ import annotations
import json
import time
from pathlib import Path
from fastapi import APIRouter, Request
from ..core.db import now, uid
from ..core.errors import err
from ..core.security import current_user, require
from ..repo import flow_repo, mesh_repo, model_repo, tool_repo
from ..core import events
from ..services import mcp_bridge
from ..core.config import GRIDSTAR_MCP_SSE, DATA_DIR
from .mesh_common import DEMO_DIR

router = APIRouter(prefix="/api/v1", tags=["mesh-ops"])

# ---------------------------------------------------------------- 分部件
PART_LABELS = ["nose", "fuselage", "tail", "wingLeadingEdge1", "wingSideSurface1",
               "wingTrailingEdge1", "wingTip1"]
PART_CN = {"nose": "弹头", "fuselage": "弹身", "tail": "尾段",
           "wingLeadingEdge1": "弹翼前缘", "wingSideSurface1": "弹翼侧面",
           "wingTrailingEdge1": "弹翼后缘", "wingTip1": "弹翼翼尖"}
DOMAIN_MODELS = [
    {"id": "missile", "name": "导弹领域", "model_id": "M-SEG-MS", "version": "v2.1",
     "acc": 94.2, "samples": 1820, "available": True},
    {"id": "plane", "name": "飞机领域", "model_id": "M-SEG-AIR", "version": "v1.8",
     "acc": 93.5, "samples": 1460, "available": True},
    {"id": "aero", "name": "空天飞机（预留域）", "model_id": "M-SEG-AERO", "version": "v1.4",
     "acc": 91.8, "samples": 980, "available": False},
    {"id": "rocket", "name": "火箭（预留域）", "model_id": "M-SEG-ROCKET", "version": "v1.2",
     "acc": 92.4, "samples": 760, "available": False},
]

# ---- 批量分部件（原型 02 PBASE 口径）------------------------------------
# 19 类中文部件标签（原型 PART_LABELS），按领域归类；PART_CN 保留英文键→中文，
# 用于 GridStar 真实分组名匹配（GetAllSpitAssemblyGroupProperty 返回英文分组）。
PART_LABELS_CN = ["弹头", "弹身", "尾段", "内腔", "弹翼", "尾翼", "舵面", "整流罩",
                  "机翼", "小翼", "襟翼", "副翼", "机身", "机背", "舱段", "进气道",
                  "一级", "二级", "尾喷管"]
DOMAIN_PARTS = {
    "M-SEG-MS": ["弹头", "弹身", "尾段", "内腔", "弹翼", "尾翼", "舵面", "整流罩"],
    "M-SEG-AIR": ["机翼", "小翼", "襟翼", "副翼", "机身"],
    "M-SEG-AERO": ["机身", "机背", "舱段", "进气道"],
    "M-SEG-ROCKET": ["一级", "二级", "整流罩", "尾喷管"],
}
# 5 个真实数模 → 领域模型归属 + 该数模实际部件（原型 P-01~P-05，每个 4 部件）
PART_FILES_SEED = [
    {"id": "P-01", "name": "missile.iges", "title": "导弹 Ma6 弹身", "model_id": "M-SEG-MS",
     "parts": ["弹头", "弹身", "尾段", "内腔"], "conf": [0.97, 0.95, 0.93, 0.89]},
    {"id": "P-02", "name": "弹.igs", "title": "导弹 Ma6 尾翼组件", "model_id": "M-SEG-MS",
     "parts": ["弹翼", "尾翼", "舵面", "整流罩"], "conf": [0.94, 0.92, 0.74, 0.88]},
    {"id": "P-03", "name": "modelban.iges", "title": "民机翼身组合体（modelban）", "model_id": "M-SEG-AIR",
     "parts": ["机翼", "小翼", "襟翼", "副翼"], "conf": [0.96, 0.91, 0.86, 0.90]},
    {"id": "P-04", "name": "Spacecraft.stp", "title": "空天飞机机身 Spacecraft", "model_id": "M-SEG-AERO",
     "parts": ["机身", "机背", "舱段", "进气道"], "conf": [0.95, 0.90, 0.88, 0.84]},
    {"id": "P-05", "name": "1v02.stp", "title": "火箭一级", "model_id": "M-SEG-ROCKET",
     "parts": ["一级", "二级", "整流罩", "尾喷管"], "conf": [0.95, 0.90, 0.89, 0.87]},
]


def _seg_model(mid: str) -> dict:
    """领域分割模型（读真实模型库；缺登记时回落到 DOMAIN_MODELS 常量）。"""
    base = next((d for d in DOMAIN_MODELS if d["model_id"] == mid), None)
    if not base:
        raise err("NOT_FOUND", f"未知领域模型：{mid}")
    bm = model_repo.get_base_model(mid) or {}
    vs = model_repo.list_versions(mid)
    active = next((v for v in vs if v["status"] == "active"), vs[0] if vs else None)
    ver = (active["version"].split(":")[-1] if active else base["version"])
    acc = round((active.get("acc") or base["acc"] / 100) * 100, 1) if active else base["acc"]
    samples = (active.get("sample_count") if active else None) or base["samples"]
    pend = model_repo.count_pending_parts("%" + mid + "%")
    return {"id": mid, "model_id": mid, "name": bm.get("name") or base["name"],
            "domain": base["name"].replace("领域", "").replace("（预留域）", ""),
            "domain_id": base["id"], "reserved": "预留" in base["name"],
            "ver": ver, "version": ver, "acc": acc,
            "f1": (active.get("f1") if active else None) or 0.0,
            "samples": samples, "pending": pend,
            "active": bool(bm.get("enabled", 1)), "available": base["available"],
            "labels": DOMAIN_PARTS.get(mid, []),
            "versions": [{"version_id": v["version"], "ver": v["version"].split(":")[-1],
                          "acc": round((v.get("acc") or 0) * 100, 1), "f1": v.get("f1") or 0,
                          "samples": v.get("sample_count") or 0, "status": v["status"],
                          "date": (v.get("trained_at") or "")[:10]} for v in vs]}


def _parts_batch_session() -> dict:
    """批量分部件会话（多数模）。首次访问按真实磁盘扫描初始化数模清单。"""
    r = mesh_repo.get_part_session()
    if not r:
        mesh_repo.init_part_session()
        r = mesh_repo.get_part_session()
    assert r is not None  # init 后会话行必存在

    def jl(key, default):
        try:
            v = json.loads(r.get(key) or "null")
            return default if v is None else v
        except Exception:
            return default

    files = jl("files_json", None)
    if files is None:
        files = _scan_part_files()
        mesh_repo.set_part_files(json.dumps(files, ensure_ascii=False))
    selected = jl("selected_json", [d["model_id"] for d in DOMAIN_MODELS])
    checked = jl("checked_json", [f["id"] for f in files])
    batch = jl("batch_json", {"status": "idle", "done": 0, "total": len(checked),
                              "started": "", "elapsed": "", "accuracy": 0.0, "batch_id": ""})
    return {"dir": r.get("dir") or str(DEMO_DIR), "selected": selected, "checked": checked,
            "files": files, "round": int(r.get("round") or 0), "batch": batch,
            "log": jl("log_json", []), "confirmed": bool(r.get("confirmed")),
            "updatedAt": r.get("updated_at")}


def _scan_part_files() -> list[dict]:
    """按原型 5 个登记数模扫描真实磁盘；缺失的标注 exists=false，不伪报。"""
    out = []
    for f in PART_FILES_SEED:
        p = DEMO_DIR / f["name"]
        out.append({"id": f["id"], "name": f["name"], "title": f["title"],
                    "model": f["model_id"], "src": str(p),
                    "size": p.stat().st_size if p.exists() else 0, "exists": p.exists(),
                    "judge": None, "identified": False, "parts": []})
    return out


def _save_batch(**fields) -> None:
    cols = {"dir": "dir", "round": "round", "confirmed": "confirmed"}
    jcols = {"selected": "selected_json", "checked": "checked_json", "files": "files_json",
             "batch": "batch_json", "log": "log_json"}
    up = {}
    for k, col in cols.items():
        if k in fields:
            up[col] = (1 if fields[k] else 0) if col == "confirmed" else fields[k]
    for k, col in jcols.items():
        if k in fields:
            up[col] = json.dumps(fields[k], ensure_ascii=False)
    mesh_repo.patch_part_session(up)


def _blog(s: dict, ty: str, msg: str) -> list:
    """批量识别日志（原型 PT.log，最多保留 40 条）。"""
    log = list(s.get("log") or [])
    log.insert(0, {"t": now()[11:16], "ty": ty, "m": msg})
    return log[:40]


def _visible_parts(s: dict) -> list:
    """按已选领域模型过滤后的可见部件（原型 pVisible）。"""
    out = []
    for f in s["files"]:
        for p in f.get("parts") or []:
            if p.get("model") in s["selected"]:
                out.append({"file": f["id"], "part": p})
    return out


def _parts_stats(s: dict) -> dict:
    """确认门控统计（原型 pPendingFiles / pBadFiles / pAllWrong）。"""
    vis_files = [f for f in s["files"] if f.get("model") in s["selected"] and f.get("identified")]
    pending = sum(1 for f in vis_files if (f.get("judge") or "pending") == "pending")
    bad = sum(1 for f in vis_files if f.get("judge") == "bad")
    wrong = sum(1 for f in vis_files for p in (f.get("parts") or [])
                if p.get("model") in s["selected"] and p.get("status") == "wrong")
    return {"files": len(s["files"]), "visible_parts": len(_visible_parts(s)),
            "identified_files": len(vis_files), "pending_files": pending,
            "bad_files": bad, "wrong_parts": wrong,
            "checked_files": len([f for f in s["files"]
                                  if f["id"] in s["checked"] and f.get("model") in s["selected"]]),
            "pending_samples": sum(_seg_model(m)["pending"] for m in s["selected"])}


@router.get("/mesh/parts/domains")
def parts_domains():
    return {"items": DOMAIN_MODELS, "labels": PART_CN,
            "models": [_seg_model(d["model_id"]) for d in DOMAIN_MODELS],
            "part_labels": PART_LABELS_CN,
            "note": "领域模型精度/样本为登记口径；实际分割依赖 GridStar 分组或 9009 推理服务"}


@router.get("/mesh/parts/batch")
def parts_batch_state():
    """批量分部件会话全量：模型 / 数模 / 部件 / 判定 / 统计（前端单一数据源）。"""
    s = _parts_batch_session()
    return {**s, "models": [_seg_model(d["model_id"]) for d in DOMAIN_MODELS],
            "stats": _parts_stats(s), "part_labels": PART_LABELS_CN}


@router.patch("/mesh/parts/batch")
def parts_batch_patch(body: dict, request: Request):
    """勾选领域模型 / 数模、设置目录、复位会话。"""
    require(current_user(request), "train")
    s = _parts_batch_session()
    up = {}
    if "selected" in body:
        ids = [m for m in (body["selected"] or []) if any(d["model_id"] == m for d in DOMAIN_MODELS)]
        up["selected"] = ids
    if "checked" in body:
        up["checked"] = [f for f in (body["checked"] or []) if any(x["id"] == f for x in s["files"])]
    if "dir" in body:
        up["dir"] = body["dir"] or ""
    if body.get("reset"):
        up.update({"files": _scan_part_files(), "round": 0, "confirmed": False,
                   "batch": {"status": "idle", "done": 0, "total": 0, "started": "",
                             "elapsed": "", "accuracy": 0.0, "batch_id": ""}, "log": []})
    _save_batch(**up)
    return parts_batch_state()


def _identify_one(f: dict, rnd: int, sandbox: bool) -> dict:
    """单个数模分部件识别。真实模式读 GridStar 分组；沙箱按领域标准部件模拟并标注。"""
    seed = next((x for x in PART_FILES_SEED if x["id"] == f["id"]), None)
    names = (seed["parts"] if seed else DOMAIN_PARTS.get(f["model"], []))[:4]
    confs = (seed["conf"] if seed else [0.9] * len(names))
    groups: list[str] = []
    degraded = False
    note = ""
    if sandbox:
        note = "沙箱分部件：按领域标准部件清单模拟分组，用于验证人工判定与确认闸门，不代表 GridStar 真实分组。"
    else:
        svc = tool_repo.get_service("gridstar")
        if not svc or svc["status"] != "connected":
            raise err("SERVICE_UNAVAILABLE", "GridStar 未连接，无法读取分部件分组",
                      {"hint": "可先用沙箱模式验证流程，或启动 GridStar 后重试", "file": f["name"]})
        g = mcp_bridge.call_tool("GetAllSpitAssemblyGroupProperty", {}, endpoint=GRIDSTAR_MCP_SSE)
        if not g.get("ok"):
            raise err("TOOL_ERROR", g.get("error") or "分组查询失败")
        groups = _walk_group_names(g.get("result"))
        degraded = not groups
        note = ("当前工程无分部件分组，且 AI 分割推理服务未运行；平台不伪报分割成功。"
                if degraded else "来自 GetAllSpitAssemblyGroupProperty 实时分组。")
    parts = []
    for i, n in enumerate(names):
        base_conf = confs[i] if i < len(confs) else 0.9
        conf = min(0.99, round(base_conf + rnd * 0.02, 2))  # 原型 pConf：每轮 +0.02
        hit = [x for x in groups if n in x or n.lower() in x.lower()] if groups else []
        parts.append({"name": n, "label": n, "model": f["model"], "conf": conf,
                      "confidence": conf, "status": "ok",
                      "found": True if sandbox else bool(hit),
                      "group": hit[0] if hit else (n if sandbox else ""),
                      "sandbox": sandbox})
    return {**f, "parts": parts, "identified": True, "judge": None,
            "raw_count": len(groups) if groups else len(names),
            "degraded": degraded, "note": note}


def _walk_group_names(v) -> list[str]:
    names: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k in ("name", "groupName", "group_name", "group"):
                if isinstance(x.get(k), str) and x[k].strip():
                    names.append(x[k].strip())
            for vv in x.values():
                walk(vv)
        elif isinstance(x, list):
            for vv in x:
                walk(vv)
    walk(v)
    return sorted(set(names))


@router.post("/mesh/parts/batch/run")
def parts_batch_run(body: dict, request: Request):
    """批量 / 单个数模分部件识别（原型 runPartBatch）。
    file_ids 为空 → 跑所有已勾选数模；否则只跑指定数模。"""
    cu = current_user(request)
    require(cu, "train")
    s = _parts_batch_session()
    if not s["selected"]:
        raise err("VALIDATION_ERROR", "未选择任何领域模型，无法识别")
    ids = body.get("file_ids") or s["checked"]
    targets = [f for f in s["files"] if f["id"] in ids and f.get("model") in s["selected"]]
    if not targets:
        raise err("VALIDATION_ERROR", "未勾选任何可识别数模（需同时勾选其所属领域模型）",
                  {"selected": s["selected"], "checked": s["checked"]})
    sandbox = bool(body.get("sandbox"))
    rnd = int(s["round"])
    bid = "PART-" + str(int(time.time() * 1000))[-4:]
    t0 = time.time()
    files = [dict(f) for f in s["files"]]
    log = list(s["log"])
    done = 0
    for f in targets:
        idx = next(i for i, x in enumerate(files) if x["id"] == f["id"])
        files[idx] = _identify_one(files[idx], rnd, sandbox)
        done += 1
        log.insert(0, {"t": now()[11:16], "ty": "progress",
                       "m": f"{f['name']} · {len(files[idx]['parts'])} 个部件 · 待人工确认"})
    acc = round(sum(p["conf"] for f in files for p in (f.get("parts") or [])) /
                max(1, sum(len(f.get("parts") or []) for f in files)) * 100, 1)
    log.insert(0, {"t": now()[11:16], "ty": "task",
                   "m": f"{bid} 完成 · {done} 个数模 · {len(_visible_parts({**s, 'files': files}))} 个部件 · 待人工确认"})
    batch = {"status": "done", "done": done, "total": len(targets), "batch_id": bid,
             "started": now()[11:16], "elapsed": f"{time.time() - t0:.1f} s", "accuracy": acc}
    _save_batch(files=files, batch=batch, log=log[:40], confirmed=False)
    events.publish("mesh.parts.identified", {"batch_id": bid, "files": done, "sandbox": sandbox,
                                             "round": rnd + 1, "by": cu["name"]}, producer="SegmentAgent")
    return {**parts_batch_state(), "ok": True, "batch_id": bid, "sandbox": sandbox}


@router.post("/mesh/parts/batch/judge")
def parts_batch_judge(body: dict, request: Request):
    """逐数模人工判定（原型 pSetJudge）：ok / bad / fixed / none，再点同值 = 撤销。"""
    cu = current_user(request)
    require(cu, "train")
    fid = body.get("file_id") or ""
    v = body.get("verdict") or ""
    if v not in ("ok", "bad", "fixed", "none"):
        raise err("VALIDATION_ERROR", "verdict 必须为 ok / bad / fixed / none")
    s = _parts_batch_session()
    files = [dict(f) for f in s["files"]]
    f = next((x for x in files if x["id"] == fid), None)
    if not f:
        raise err("NOT_FOUND", f"数模不存在：{fid}")
    if not f.get("identified"):
        raise err("TASK_STATE_INVALID", "该数模尚未识别，无法判定")
    cur = f.get("judge") or "pending"
    f["judge"] = None if (v == "none" or cur == v) else v
    _save_batch(files=files, confirmed=False)
    events.publish("mesh.parts.judged", {"file_id": fid, "file": f["name"], "verdict": f["judge"] or "none",
                                         "by": cu["name"]}, producer="SegmentAgent")
    return {"ok": True, "file_id": fid, "judge": f["judge"] or "pending",
            "train_unlocked": f["judge"] in ("bad", "fixed"), "stats": _parts_stats(_parts_batch_session())}


@router.post("/mesh/parts/correct")
def parts_correct(body: dict, request: Request):
    """部件标注 / 纠正回流（原型 pAnnotate → 保存）：写 annotation_sample(domain='parts')。
    verdict: label(类别标错) / false(误检) / miss(漏检)。"""
    cu = current_user(request)
    require(cu, "train")
    fid = body.get("file_id") or ""
    pname = body.get("part") or ""
    verdict = body.get("verdict") or "label"
    if verdict not in ("label", "false", "miss"):
        raise err("VALIDATION_ERROR", "verdict 必须为 label / false / miss")
    s = _parts_batch_session()
    files = [dict(f) for f in s["files"]]
    f = next((x for x in files if x["id"] == fid), None)
    if not f:
        raise err("NOT_FOUND", f"数模不存在：{fid}")
    p = next((x for x in (f.get("parts") or []) if x["name"] == pname), None)
    if not p:
        raise err("NOT_FOUND", f"部件不存在：{pname}")
    new_label = body.get("label") or pname
    if new_label not in PART_LABELS_CN:
        raise err("VALIDATION_ERROR", f"标注类别必须是 19 类之一：{new_label}",
                  {"allowed": PART_LABELS_CN})
    mid = f["model"]
    sid = uid("PT-")
    note = f"[{mid}] {verdict}：{pname} → {new_label}" + ("；" + body["note"] if body.get("note") else "")
    model_repo.insert_corrected_sample(sid, "parts", f.get("src") or f["name"], 640, 640,
                                       new_label, pname, note, cu["name"])
    d = DATA_DIR / "annotations" / "parts"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "labels.jsonl").open("a", encoding="utf-8") as fp:
        fp.write(json.dumps({"sample_id": sid, "domain": "parts", "model": mid,
                             "source_uri": f.get("src") or f["name"], "file_id": fid,
                             "label": {"class": new_label, "part": pname, "verdict": verdict,
                                       "boxes": body.get("boxes") or []},
                             "state": "labeled", "annotator": cu["name"], "corrected": True,
                             "refluxed": False, "updated_at": now()}, ensure_ascii=False) + "\n")
    p["label"] = new_label
    p["status"] = "corrected"
    f["judge"] = "fixed"
    log = _blog(s, "task", f"{f['name']} · {pname} 标注为 {new_label} · 已回流 {mid}")
    _save_batch(files=files, log=log, confirmed=False)
    events.publish("mesh.parts.corrected", {"file_id": fid, "part": pname, "label": new_label,
                                            "model": mid, "sample_id": sid, "by": cu["name"]},
                   producer="SegmentAgent")
    return {"ok": True, "sample_id": sid, "model": mid, "file_id": fid, "part": pname,
            "label": new_label, "judge": "fixed",
            "pending_samples": _seg_model(mid)["pending"],
            "note": f"已回流 {mid} 标注样本；可在分部件训练卡对该领域模型增量再训练。"}


@router.get("/mesh/parts/corrections")
def parts_corrections():
    """分部件回流明细（按领域模型聚合待训练数）。"""
    rows = model_repo.recent_samples("parts", 200)
    items, pending = [], {}
    for r in rows:
        issue = r.get("issue") or ""
        mid = next((m["model_id"] for m in DOMAIN_MODELS if m["model_id"] in issue), "")
        items.append({"sample_id": r["sample_id"], "model": mid,
                      "file": Path(r.get("source_uri") or "").name,
                      "part": r.get("part") or "", "label": r.get("label_class") or "",
                      "issue": issue, "annotator": r.get("annotator") or "",
                      "refluxed": bool(r.get("refluxed")), "updated_at": r.get("updated_at")})
        if mid and not r.get("refluxed"):
            pending[mid] = pending.get(mid, 0) + 1
    return {"items": items, "pending_by_model": pending,
            "total": len(items), "pending": sum(pending.values())}


@router.post("/mesh/parts/train")
def parts_train(body: dict, request: Request):
    """领域分割模型增量再训练（原型 pt-train-start）。
    与 02A 同口径：训练运行 / 新版本登记 / 样本消费真实落库；权重未提供，epoch 指标为登记口径模拟。"""
    cu = current_user(request)
    require(cu, "train")
    mid = body.get("model") or ""
    m = _seg_model(mid)
    epochs = int(body.get("epochs") or 8)
    lr = float(body.get("lr") or 0.001)
    bs = int(body.get("batch_size") or 8)
    problems = []
    if not (1 <= epochs <= 200): problems.append({"field": "epochs", "message": "1..200"})
    if not (0 < lr <= 0.1): problems.append({"field": "lr", "message": "(0,0.1]"})
    if not (1 <= bs <= 128): problems.append({"field": "batch_size", "message": "1..128"})
    if problems:
        raise err("TRAINING_PARAM_INVALID", "训练参数越界", problems)
    pending = model_repo.pending_parts_samples("%" + mid + "%")
    if not pending:
        raise err("TRAINING_SAMPLE_INSUFFICIENT", f"{m['name']} 暂无待回流样本，请先标注错误部件",
                  {"model": mid, "hint": "判「识别有误」→ 一键启动标注工具 → 保存回流"})
    n = len(pending)
    vs = model_repo.version_strings(mid)

    def _key(v: str) -> tuple:
        try:
            a, b = v.split(":")[-1].lstrip("v").split(".")
            return (int(a), int(b))
        except Exception:
            return (0, 0)
    top = max([_key(x["version"]) for x in vs] + [_key(m["ver"])])
    new_ver = f"v{top[0]}.{top[1] + 1}"
    vid = f"{mid}:{new_ver}"
    acc = min(99.2, round(m["acc"] + 0.4 + 0.12 * n, 1))
    f1 = min(0.99, round((m["f1"] or 0.89) + 0.006 * n, 3))
    samples = m["samples"] + n
    rid = "TR-" + str(int(time.time() * 1000))[-6:]
    model_repo.insert_training_run(rid, "incremental", mid, str(DATA_DIR / "annotations" / "parts"),
                                   epochs, lr, bs, 640, samples, n, m["ver"], new_ver)
    import threading

    def _progress():
        try:
            for ep in range(1, epochs + 1):
                time.sleep(0.18)
                loss = max(0.028, 0.182 - ep * 0.017)
                model_repo.append_run_epoch(rid, ep, round(loss, 5), round(ep / epochs * 100, 1),
                                            f"epoch {ep}/{epochs} loss={loss:.4f}（登记口径模拟，权重未提供）\n")
                events.publish("training.progress", {"run_id": rid, "epoch": ep, "total_epochs": epochs,
                                                     "loss": round(loss, 5), "lr": lr, "simulated": True},
                               producer="TrainRunner")
            model_repo.archive_active(mid)
            model_repo.upsert_active_version(vid, mid, "incremental", "parts-v1", samples, n, m["ver"], acc / 100, f1)
            model_repo.update_base_after_train(mid, new_ver, acc / 100, f1, samples)
            model_repo.mark_refluxed_parts("%" + mid + "%")
            model_repo.complete_run(rid)
            events.publish("training.completed", {"run_id": rid, "version": new_ver, "base_model": mid,
                                                  "acc": acc / 100, "f1": f1, "simulated": True,
                                                  "note": "分割模型权重未提供，指标为登记口径"},
                           producer="TrainRunner")
        except Exception as exc:
            model_repo.fail_run(rid, f"{type(exc).__name__}: {exc}")

    threading.Thread(target=_progress, daemon=True).start()
    return {"ok": True, "run_id": rid, "model": mid, "baseline_version": m["ver"],
            "target_version": new_ver, "pending_samples": n, "epochs": epochs, "lr": lr,
            "batch_size": bs, "projected_acc": acc, "projected_f1": f1, "status": "running",
            "note": "训练运行与版本登记真实落库；分割模型权重未提供，epoch 指标为登记口径模拟。"}


# ---------------------------------------------------------------- 部件标注：调起 GridStar
# 用户口径：部件识别的标注工具就是 GridStar 本身，不是平台自建 Canvas。
# GridStarAgent 的 MCP 工具集里没有 annotation 函数，也没有启动外部程序的能力，
# 所以「调起」必须由平台侧做：拉起 GridStar 主程序 + FastMCP，再把分组管理工具清单
# 与操作指引交给用户，在 GridStar 内完成分组标注后回填平台。
PART_ANNOTATE_TOOLS = [
    {"tool": "UGSpitAssemblyCreateNewGroup", "purpose": "新建部件分组（标注一个新部件类别）"},
    {"tool": "MoveNodesToNewGroup", "purpose": "把选中的面/节点移入目标分组（框选归属）"},
    {"tool": "RenameGroup", "purpose": "重命名分组为 19 类标准部件名"},
    {"tool": "DeleteGroup", "purpose": "删除误检的多余分组"},
    {"tool": "GetAllSpitAssemblyGroupProperty", "purpose": "读回当前全部分组，用于回填平台"},
    {"tool": "GetCurrentSelectedIDs", "purpose": "读取 GridStar 里当前选中的对象 ID"},
]


@router.post("/mesh/parts/annotate/launch")
def parts_annotate_launch(body: dict, request: Request):
    """调起 GridStar 作为部件标注工具。

    步骤：确保 GridStar(1313) + FastMCP(5656) 就绪 → 返回标注指引与分组工具清单。
    GridStar 未安装/启动失败时返回明确错误与降级建议，不伪报已调起。
    """
    cu = current_user(request)
    require(cu, "train")
    from ..services import services_mgr
    fid = body.get("file_id") or ""
    s = _parts_batch_session()
    f = next((x for x in s["files"] if x["id"] == fid), None) if fid else None
    if fid and not f:
        raise err("NOT_FOUND", f"数模不存在：{fid}")
    if f and not f.get("identified"):
        raise err("TASK_STATE_INVALID", "该数模尚未识别，请先识别再标注")
    launched, status, error = False, "stopped", ""
    try:
        r = services_mgr.start("gridstar")
        launched = r.get("status") == "connected"
        status = r.get("status") or "unknown"
    except Exception as exc:
        error = str(getattr(exc, "detail", None) or exc)
        status = "error"
    mcp_ok = services_mgr.port_open(5656)
    log = _blog(s, "task" if launched else "warn",
                (f"调起 GridStar 标注工具 · {f['name'] if f else '当前工程'}"
                 if launched else f"GridStar 调起失败：{error}"))
    _save_batch(log=log)
    events.publish("mesh.parts.annotate.launched",
                   {"file_id": fid, "file": f["name"] if f else "", "launched": launched,
                    "status": status, "mcp": mcp_ok, "by": cu["name"]},
                   producer="SegmentAgent")
    return {"ok": launched, "launched": launched, "service": "gridstar", "status": status,
            "mcp_ready": mcp_ok, "endpoint": "http://127.0.0.1:1313", "mcp_endpoint": "http://127.0.0.1:5656",
            "file_id": fid, "file": f["name"] if f else "", "model": f["model"] if f else "",
            "part_labels": PART_LABELS_CN, "tools": PART_ANNOTATE_TOOLS,
            "steps": [
                "GridStar 已打开（若未自动前置，请在任务栏切到 GridStar 窗口）",
                "打开待标注数模，进入「分部件装配组」面板",
                "用 UGSpitAssemblyCreateNewGroup 新建分组，按 19 类标准部件名命名",
                "框选面 → MoveNodesToNewGroup 移入对应分组；误检分组用 DeleteGroup 删除",
                "标注完成后回到平台点「读回 GridStar 分组」，再保存回流",
            ],
            "error": error,
            "note": ("部件识别的标注工具就是 GridStar；平台只负责调起与回填，不自建标注画布。"
                     if launched else
                     "GridStar 未能调起：请确认已安装并可在本机启动，或先用平台回填接口登记标注结果。")}


@router.post("/mesh/parts/annotate/sync")
def parts_annotate_sync(body: dict, request: Request):
    """从 GridStar 读回分组，作为标注结果回填（部件标注的"保存"前半段）。"""
    cu = current_user(request)
    require(cu, "train")
    fid = body.get("file_id") or ""
    s = _parts_batch_session()
    files = [dict(x) for x in s["files"]]
    f = next((x for x in files if x["id"] == fid), None) if fid else None
    if fid and not f:
        raise err("NOT_FOUND", f"数模不存在：{fid}")
    svc = tool_repo.get_service("gridstar")
    if not svc or svc["status"] != "connected":
        raise err("SERVICE_UNAVAILABLE", "GridStar 未连接，无法读回分组",
                  {"hint": "先点「调起 GridStar 标注工具」"})
    g = mcp_bridge.call_tool("GetAllSpitAssemblyGroupProperty", {}, endpoint=GRIDSTAR_MCP_SSE)
    if not g.get("ok"):
        raise err("TOOL_ERROR", g.get("error") or "分组查询失败")
    groups = _walk_group_names(g.get("result"))
    matched = [n for n in groups if any(lbl in n or n in lbl for lbl in PART_LABELS_CN)]
    if f:
        parts = [dict(p) for p in (f.get("parts") or [])]
        for p in parts:
            hit = [x for x in groups if p["name"] in x or x in p["name"]]
            p["found"] = bool(hit)
            p["group"] = hit[0] if hit else p.get("group", "")
        f["parts"] = parts
        f["raw_count"] = len(groups)
        _save_batch(files=files, log=_blog(s, "task", f"{f['name']} 读回 {len(groups)} 个分组"))
    events.publish("mesh.parts.annotate.synced", {"file_id": fid, "groups": len(groups),
                                                  "matched": len(matched), "by": cu["name"]},
                   producer="SegmentAgent")
    # 空结果要说清原因：GridStar 返回 success + 空列表是真实状态（未打开数模 / 未建分组），
    # 不是调用失败。不编造分组，只给出可执行的下一步。
    if not groups:
        note = ("GridStar 当前没有可读回的装配分组（实时返回空列表）。常见原因：① GridStar 里尚未打开待标注数模；"
                "② 已打开但还没用 UGSpitAssemblyCreateNewGroup 建分组。请先在 GridStar 内完成分组标注再读回；"
                "若只需登记纠正结论，也可直接在下方选择部件与正确类别后保存回流。")
    else:
        note = (f"来自 GridStar GetAllSpitAssemblyGroupProperty 实时分组：读回 {len(groups)} 个，"
                f"匹配 19 类标准部件名 {len(matched)} 个；确认无误后保存回流。")
    return {"ok": True, "file_id": fid, "groups": groups[:80], "group_count": len(groups),
            "matched_labels": matched, "parts": (f or {}).get("parts", []),
            "empty": not groups, "note": note}


@router.post("/mesh/parts/identify/incremental")
def parts_identify_incremental(body: dict, request: Request):
    """部件识别增量识别：用当前启用的领域模型版本，只重跑「新增 / 已标注待复核」的数模。

    与 /mesh/parts/again（全量再识别一轮）的区别：不 bump 全局轮次、不清零已确认判定，
    只针对增量目标更新部件与置信度，结果并入会话。
    """
    cu = current_user(request)
    require(cu, "train")
    s = _parts_batch_session()
    if not any(f.get("identified") for f in s["files"]):
        raise err("TASK_STATE_INVALID", "尚未执行分部件识别，请先做一次全量识别")
    ids = body.get("file_ids") or []
    files = [dict(f) for f in s["files"]]
    if ids:
        targets = [f for f in files if f["id"] in ids]
    else:
        # 默认增量目标：未识别的 + 判定有误/已标注的
        targets = [f for f in files if not f.get("identified") or f.get("judge") in ("bad", "fixed")]
    targets = [f for f in targets if f.get("model") in s["selected"]]
    if not targets:
        raise err("TASK_STATE_INVALID", "没有新增或待复核的数模，无需增量识别",
                  {"hint": "先标注一处错误部件，或勾选新数模后重试"})
    sandbox = bool(body.get("sandbox", True))
    rnd = int(s["round"])
    used_versions = {m: _seg_model(m)["ver"] for m in s["selected"]}
    updated = 0
    for f in targets:
        idx = next(i for i, x in enumerate(files) if x["id"] == f["id"])
        keep_judge = files[idx].get("judge")
        new = _identify_one(files[idx], rnd, sandbox)
        # 增量识别不清零人工判定（与全量再识别的关键差别）
        new["judge"] = keep_judge
        for p in new.get("parts") or []:
            p["incremental"] = True
            p["model_version"] = used_versions.get(f["model"], "")
        files[idx] = new
        updated += 1
    log = _blog(s, "task", f"增量识别 · {updated} 个数模 · 判定保留 · 模型版本 {len(used_versions)} 个")
    _save_batch(files=files, log=log)
    events.publish("mesh.parts.identified", {"incremental": True, "files": updated,
                                             "used_versions": used_versions, "by": cu["name"]},
                   producer="SegmentAgent")
    return {**parts_batch_state(), "ok": True, "incremental": True, "updated_files": updated,
            "targets": [f["id"] for f in targets], "used_versions": used_versions,
            "note": "增量识别只重跑新增/待复核数模，保留已有判定；置信度提升为登记口径，权重未提供。"}


@router.post("/mesh/parts/again")
def parts_again(body: dict, request: Request):
    """再识别一轮（原型 pt-again）：round+1，置信度按 pConf 每轮 +0.02，判定清零。"""
    cu = current_user(request)
    require(cu, "train")
    s = _parts_batch_session()
    if not any(f.get("identified") for f in s["files"]):
        raise err("TASK_STATE_INVALID", "尚未执行分部件识别，无法再识别")
    rnd = int(s["round"]) + 1
    files = [_identify_one(dict(f), rnd, bool(body.get("sandbox", True)))
             if f.get("identified") else dict(f) for f in s["files"]]
    log = _blog(s, "task", f"第 {rnd + 1} 轮再识别 · 置信度按轮次 +0.02 · 判定已清零")
    _save_batch(files=files, round=rnd, log=log, confirmed=False)
    events.publish("mesh.parts.identified", {"round": rnd + 1, "again": True, "by": cu["name"]},
                   producer="SegmentAgent")
    return {**parts_batch_state(), "ok": True, "round": rnd}


@router.post("/mesh/parts/batch/confirm")
def parts_batch_confirm(body: dict | None = None, *, request: Request):
    """批量确认门控（原型 pt-confirm）：无待判定 / 无识别有误 / 无待标注部件，且有可见部件。"""
    require(current_user(request), "train")
    s = _parts_batch_session()
    st = _parts_stats(s)
    if not st["identified_files"]:
        raise err("TASK_STATE_INVALID", "尚未执行分部件识别，无法确认")
    if not st["visible_parts"]:
        raise err("TASK_STATE_INVALID", "当前所选领域模型下没有可见部件，请勾选模型")
    if st["pending_files"] or st["bad_files"] or st["wrong_parts"]:
        raise err("TASK_STATE_INVALID", "仍有数模未判定或判定有误，需全部人工确认后才能进入表面网格",
                  {"pending_files": st["pending_files"], "bad_files": st["bad_files"],
                   "wrong_parts": st["wrong_parts"]})
    _save_batch(confirmed=True)
    flow_repo.set_parts_confirmed()
    events.publish("mesh.parts.confirmed", {"files": st["identified_files"], "parts": st["visible_parts"]},
                   producer="SegmentAgent")
    return {"ok": True, "partsConfirmed": True, "confirmed": True, **st}


def _part_session() -> dict:
    r = mesh_repo.get_part_session()
    if not r:
        mesh_repo.init_part_session()
        r = mesh_repo.get_part_session()
    assert r is not None  # init 后会话行必存在
    try:
        parts = json.loads(r.get("parts_json") or "[]")
    except Exception:
        parts = []
    return {"model_path": r.get("model_path") or "", "domain": r.get("domain") or "missile",
            "parts": parts, "judge": r.get("judge") or "", "confirmed": bool(r.get("confirmed")),
            "raw_count": r.get("raw_count") or 0, "degraded": bool(r.get("degraded")),
            "note": r.get("note") or "", "updatedAt": r.get("updated_at")}


@router.get("/mesh/parts/state")
def parts_state():
    return _part_session()


_PART_COLS = {"model_path": "model_path", "domain": "domain", "judge": "judge",
              "confirmed": "confirmed", "note": "note"}


@router.patch("/mesh/parts/state")
def parts_patch(body: dict, request: Request):
    """会话字段更新（前端复位 / 人工修正部件归属时使用）。"""
    require(current_user(request), "train")
    fields = {}
    for k, col in _PART_COLS.items():
        if k in body:
            fields[col] = (1 if body[k] else 0) if col == "confirmed" else body[k]
    if "parts" in body:
        fields["parts_json"] = json.dumps(body["parts"] or [], ensure_ascii=False)
    if not fields:
        return _part_session()
    mesh_repo.patch_part_session(fields)
    return _part_session()


def _save_parts(model: str, domain: str, parts: list, raw_count: int,
                degraded: bool, note: str, mode: str) -> dict:
    """分部件识别结果统一落库（真实 MCP / 沙箱共用）。"""
    mesh_repo.upsert_parts(model, domain, json.dumps(parts, ensure_ascii=False),
                           raw_count, 1 if degraded else 0, note)
    events.publish("mesh.parts.identified", {"model_path": model, "raw_count": raw_count,
                                             "degraded": degraded, "mode": mode},
                   producer="SegmentAgent")
    return {"ok": True, "mode": mode, "model_path": model, "domain": domain,
            "raw_count": raw_count, "parts": parts, "degraded": degraded, "note": note,
            "judge": "", "confirmed": False,
            "found_count": sum(1 for p in parts if p.get("found"))}


@router.post("/mesh/parts/identify")
def parts_identify(body: dict, request: Request):
    require(current_user(request), "train")
    model = body.get("model_path") or ""
    domain = body.get("domain") or "missile"

    # 沙箱模式：GridStar 未连接时验证分部件判定 → 确认 → 交接链路，结果显式标注
    if body.get("sandbox"):
        names = list(PART_LABELS)
        parts = [{"part": n, "label": PART_CN.get(n, n), "found": True, "group": n,
                  "confidence": 0.93, "sandbox": True} for n in names]
        note = ("沙箱分部件：按领域标准部件清单模拟分组，用于验证人工判定与确认闸门，"
                "不代表 GridStar 真实分组结果。")
        return _save_parts(model, domain, parts, len(names), False, note, "sandbox")

    svc = tool_repo.get_service("gridstar")
    if not svc or svc["status"] != "connected":
        raise err("SERVICE_UNAVAILABLE", "GridStar 未连接，无法读取分部件分组",
                  {"hint": "可先用沙箱模式验证流程，或启动 GridStar 后重试"})
    groups = mcp_bridge.call_tool("GetAllSpitAssemblyGroupProperty", {}, endpoint=GRIDSTAR_MCP_SSE)
    if not groups.get("ok"):
        raise err("TOOL_ERROR", groups.get("error") or "分组查询失败")
    raw = groups.get("result")
    names: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for k in ("name", "groupName", "group_name"):
                if isinstance(v.get(k), str):
                    names.append(v[k])
            for vv in v.values():
                walk(vv)
        elif isinstance(v, list):
            for vv in v:
                walk(vv)
    walk(raw)
    names = sorted(set(n for n in names if n))
    parts = []
    for n in PART_LABELS:
        hit = [x for x in names if n.lower() in x.lower()]
        parts.append({"part": n, "label": PART_CN.get(n, n), "found": bool(hit),
                      "group": hit[0] if hit else "", "confidence": 0.95 if hit else 0.0})
    degraded = len(names) == 0
    note = ("当前工程无分部件分组，且 AI 分割推理服务未运行（ClassifyMissile 兜底 false）；"
            "平台不伪报分割成功。请启动 9009 推理服务后在 02 网格任务第 3 阶段重试，或手工划分分组。") if degraded else \
           "来自 GetAllSpitAssemblyGroupProperty 实时分组。"
    out = _save_parts(model, domain, parts, len(names), degraded, note, "mcp")
    out["groups"] = names[:80]
    return out


@router.post("/mesh/parts/judge")
def parts_judge(body: dict, request: Request):
    """分部件人工判定门控：判「有误」才开放标注与内嵌训练。"""
    cu = current_user(request)
    require(cu, "train")
    v = body.get("verdict") or ""
    if v not in ("ok", "bad"):
        raise err("VALIDATION_ERROR", "verdict 必须为 ok 或 bad")
    mesh_repo.set_part_judge(v)
    if v == "bad":
        flow_repo.set_wrong_parts()
    events.publish("mesh.parts.judged", {"verdict": v, "by": cu["name"]}, producer="SegmentAgent")
    return {"ok": True, "judge": v, "train_unlocked": v == "bad"}


@router.post("/mesh/parts/confirm")
def parts_confirm(body: dict | None = None, *, request: Request):
    require(current_user(request), "train")
    s = _part_session()
    if not s["parts"]:
        raise err("TASK_STATE_INVALID", "尚未执行分部件识别，无法确认")
    if s["judge"] != "ok":
        raise err("TASK_STATE_INVALID", "需先人工判定「识别正确」才能确认分部件",
                  {"judge": s["judge"] or "未判定"})
    mesh_repo.set_part_confirmed()
    flow_repo.set_parts_confirmed()
    events.publish("mesh.parts.confirmed", {"parts": len(s["parts"])}, producer="SegmentAgent")
    found = sum(1 for p in s["parts"] if p.get("found"))
    return {"ok": True, "partsConfirmed": True, "confirmed": True,
            "part_count": len(s["parts"]), "found_count": found,
            "missing": [p["label"] for p in s["parts"] if not p.get("found")],
            "degraded": s["degraded"]}


@router.get("/mesh/parts/samples")
def parts_samples():
    rows = model_repo.mesh_parts_samples()
    if rows:
        return {"items": [{"sample_id": r["sample_id"], "class": r.get("label_class") or "—",
                           "part": r.get("part") or "", "state": r.get("state") or "todo",
                           "source_uri": r.get("source_uri") or "", "issue": r.get("issue") or "",
                           "refluxed": bool(r.get("refluxed"))} for r in rows],
                "note": "来自 annotation_sample 真实表"}
    rows = [{"sample_id": f"M-{i:04d}", "class": ["弹头", "弹身", "尾段", "弹翼"][i % 4],
             "state": "labeled" if i % 3 else "review", "source_uri": "", "issue": "", "refluxed": False}
            for i in range(1, 13)]
    return {"items": rows, "note": "annotation_sample 暂无分部件样本，返回登记演示集"}
