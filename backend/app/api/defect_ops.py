from __future__ import annotations
import json
import time
from pathlib import Path
from fastapi import APIRouter, Request, HTTPException
from ..core.db import now, uid
from ..core.errors import err
from ..core.security import current_user, require
from ..repo import flow_repo, mesh_repo, model_repo
from ..core import events
from ..services import defect_catalog as dc
from ..services import geometry_rules as gr
from ..core.config import DATA_DIR
from .mesh_common import DEMO_DIR

router = APIRouter(prefix="/api/v1", tags=["mesh-ops"])

# 原型 v3.13.4 02A 默认演示缺陷清单（文件名 → [(type, location, count, confidence)]）
# modelban.iges 在磁盘缺失，平台用 弹.igs 补位并沿用其演示清单；输出仍明确标注为沙箱口径。
DEMO_PROFILE = {
    "missile.iges": [
        ("hole", "尾段对接环 Z=3.42 m", 3, 0.94),
        ("redun", "中段蒙皮分割线", 14, 0.83),
        ("curve", "尾喷口环向曲线", 5, 0.72),
        ("inexact", "弹身样条控制点", 9, 0.69),
        ("leak", "尾段对接环缝", 2, 0.87),
        ("nonmanifold", "挂点与弹身交线", 1, 0.74),
    ],
    "弹.igs": [
        ("hole", "前缘 R=0.18 m 铆钉孔", 1, 0.88),
        ("badface", "翼尖小翼根部", 4, 0.90),
        ("curvegap", "后缘襟翼滑轨附近", 6, 0.76),
    ],
    "Duct.igs": [
        ("overlap", "翼根整流罩搭接区", 2, 0.91),
        ("nonmanifold", "翼身融合过渡段", 2, 0.86),
    ],
    "Spacecraft.stp": [
        ("baffle", "进气道第 2 隔板", 1, 0.79),
        ("tangent", "唇口相切过渡", 2, 0.81),
    ],
}



# ---------------------------------------------------------------- 会话读写
def _session() -> dict:
    r = mesh_repo.get_defect_session()
    if not r:
        mesh_repo.init_defect_session(json.dumps([t["key"] for t in dc.TYPES]))
        r = mesh_repo.get_defect_session()
    assert r is not None  # init 后会话行必存在
    def jl(k, d):
        try:
            return json.loads(r.get(k) or "null") or d
        except Exception:
            return d
    return {
        "round": r.get("round") or 1, "dir": r.get("dir") or str(DEMO_DIR),
        "models": jl("models_json", [t["key"] for t in dc.TYPES]),
        "files": jl("files_json", []), "detections": jl("detections_json", []),
        "judge": jl("judge_json", {}), "plan": jl("plan_json", {}),
        "process": {"status": r.get("process_status") or "idle"},
        "review": r.get("review") or "none", "cleanFiles": jl("clean_files_json", []),
        "loopback": bool(r.get("loopback")), "loopReason": r.get("loop_reason") or "",
        "sandbox": bool(r.get("sandbox")), "updatedAt": r.get("updated_at"),
        "rounds": mesh_repo.recent_rounds(20),
        "manualFixes": mesh_repo.recent_manual_fixes(20),
    }


_COLS = {"dir": "dir", "round": "round", "models": "models_json", "files": "files_json",
         "detections": "detections_json", "judge": "judge_json", "plan": "plan_json",
         "cleanFiles": "clean_files_json", "loopReason": "loop_reason"}
_JSON_KEYS = {"models", "files", "detections", "judge", "plan", "cleanFiles"}


def _patch(body: dict) -> dict:
    fields = {}
    for k, col in _COLS.items():
        if k in body:
            v = body[k]
            if k in _JSON_KEYS:
                v = json.dumps(v, ensure_ascii=False)
            fields[col] = v
    for k, col in (("processStatus", "process_status"), ("review", "review"),
                   ("loopback", "loopback"), ("sandbox", "sandbox")):
        if k in body:
            v = body[k]
            if isinstance(v, bool):
                v = 1 if v else 0
            fields[col] = v
    mesh_repo.patch_defect_session(fields)
    return _session()


@router.get("/defect/state")
def defect_state():
    """02A 权威会话态：轮次 / 判定 / 方案 / 确认结果，前端刷新后据此恢复。"""
    return _session()


@router.patch("/defect/state")
def defect_patch(body: dict, request: Request):
    require(current_user(request), "train")
    return _patch(body)


@router.get("/defect/methods")
def defect_methods(domain: str = "", model: str = "", with_knowledge: int = 0):
    """11 类缺陷 × 36 方法条目（13 默认）权威目录，供方法多选与「方法参考」弹窗。

    with_knowledge=1 时，为每类缺陷附带知识库中对应的处理方法/经验/参数/判据，
    让「选方法」时能直接看到该缺陷有哪些沉淀可参考。
    知识检索走独立分面模块，失败不影响方法目录本身返回（解耦）。
    """
    items = dc.catalog()
    if with_knowledge:
        try:
            from ..services.knowledge import facets
            for t in items:
                r = facets.resolve_for(domain=domain or "导弹", model=model,
                                       defect=t.get("name", ""), stage="缺陷处理", limit=4)
                t["knowledge"] = r["groups"]
                t["knowledge_total"] = r["total"]
        except Exception:
            for t in items:
                t["knowledge"] = {}
                t["knowledge_total"] = 0
    return {"items": items, "counts": dc.method_count(),
            "note": "口径取自交互原型 TYPES 常量（11 类 / 36 方法条目 / 13 默认）；"
                    "原型 README 的 44/17 表述与代码不符，以代码为准。"}


@router.get("/defect/definitions")
def defect_definitions():
    """v3.25 航空航天流体「几何缺陷与特征定义分类」目录（18 条，含完整定义字段）。

    来源：用户提供的 xlsx（工作表 01_航空流体_缺陷特征）。
    返回：名称 / 分组(A-E) / 定义 / 判据 / 产生原因 / 影响机理 / 处理技术族 / 代表工具命令，
    外加平台映射：covered 表示平台是否已能识别该类并有对应处理方法，
    methods 直接从 defect_catalog 取，不另立方法表（解耦：改方法只改一处）。
    """
    from ..services import defect_definitions as dd
    from ..services import defect_store as ds
    return {"items": dd.items(), "summary": dd.summary(), "source": dd.SOURCE,
            "groups": ds.list_groups(),
            "note": "covered=false 表示平台尚未接入该类识别（含必须保留的物理特征），"
                    "页面如实标「待接入」，不伪报能力。"}


# ==================== v3.25 缺陷目录 CRUD（入库可编辑） ====================

def _catalog_guard(request: Request) -> dict:
    """缺陷目录（类型/定义/分类）是跨模块共用的分类数据，口径同 taxonomy_write：
    管理员/专家/工程师可写，只读访客与外部协作方不可改。
    此前 9 个 CRUD 端点完全无鉴权，任何请求都能改权威目录。"""
    cu = current_user(request)
    require(cu, "taxonomy_write")
    return cu


@router.post("/defect/types")
def create_defect_type(body: dict, request: Request):
    """新增缺陷类型（含方法列表）。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.create_type(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.patch("/defect/types/{key}")
def update_defect_type(key: str, body: dict, request: Request):
    """编辑缺陷类型（可含 methods 整体替换）。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.update_type(key, body)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/defect/types/{key}")
def delete_defect_type(key: str, request: Request):
    """删除缺陷类型（内置不可删，可停用）。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        ds.delete_type(key)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/defect/definitions")
def create_defect_definition(body: dict, request: Request):
    """新增缺陷/特征定义。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.create_definition(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.patch("/defect/definitions/{key}")
def update_defect_definition(key: str, body: dict, request: Request):
    """编辑缺陷/特征定义。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.update_definition(key, body)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/defect/definitions/{key}")
def delete_defect_definition(key: str, request: Request):
    """删除缺陷/特征定义（内置不可删，可停用）。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        ds.delete_definition(key)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ---- 分类管理 CRUD ----

@router.get("/defect/groups")
def list_defect_groups():
    """返回所有分类（含自定义）。"""
    from ..services import defect_store as ds
    return {"items": ds.list_groups()}


@router.post("/defect/groups")
def create_defect_group(body: dict, request: Request):
    """新增分类。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.create_group(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.patch("/defect/groups/{code}")
def update_defect_group(code: str, body: dict, request: Request):
    """编辑分类。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        return ds.update_group(code, body)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/defect/groups/{code}")
def delete_defect_group(code: str, request: Request):
    """删除分类（内置不可删，有关联定义时拒绝）。"""
    _catalog_guard(request)
    from ..services import defect_store as ds
    try:
        ds.delete_group(code)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/defect/models")
def defect_models():
    """11 类专用识别模型清单：版本/启停来自真实模型库（base_model + model_version）。
    权重未提供 → available 恒 false，真实识别返回 MODEL_MISSING。"""
    items = []
    for t in dc.TYPES:
        mid = "DF-" + t["key"]
        bm = model_repo.get_base_model(mid) or {}
        vs = model_repo.list_versions(mid)
        active = next((v for v in vs if v["status"] == "active"), vs[0] if vs else None)
        versions = [{"version_id": v["version"], "version": v["version"].split(":")[-1],
                     "acc": round((v.get("acc") or 0) * 100, 1), "f1": v.get("f1") or 0,
                     "samples": v.get("sample_count") or 0, "status": v["status"],
                     "trained_at": (v.get("trained_at") or "")[:10]} for v in vs]
        items.append({"model_id": t["key"], "base_model": mid, "name": t["model"], "defect": t["name"],
                      "version": (active["version"].split(":")[-1] if active else t["ver"]),
                      "acc": round((active.get("acc") or 0) * 100, 1) if active else t["acc"],
                      "f1": active.get("f1") if active else t["f1"],
                      "train_samples": active.get("sample_count") if active else t["samples"],
                      "impact": t["impact"], "enabled": bool(bm.get("enabled")),
                      "status": "not_loaded", "available": False, "versions": versions})
    return {"items": items, "counts": dc.method_count(),
            "note": "11 类缺陷专用模型尚未提供权重，真实识别返回 MODEL_MISSING；沙箱模式仅用于流程验证。"
                    "版本启用/停用/回滚走真实模型库接口 /models/{version}/enable|disable|rollback。"}


# ---------------------------------------------------------------- 识别
# 缺陷识别内部分两路（用户 2026-12-02 权威口径）：
#   route='geometry' 几何规则路 → services/geometry_rules.py，判据+阈值，无模型无训练
#   route='ai'       AI 路      → 11 个 DF-* 模型，唯一需要训练/增量训练的一路
#   route='both'     两路都跑，结果合并（默认，便于一次看全）
@router.get("/defect/routes")
def defect_routes():
    """两路识别的能力声明：前端据此渲染路选择与「有无训练入口」。"""
    return {"items": [
        {"route": "geometry", "name": "几何（规则）识别", "trainable": False,
         "basis": "判据 + 阈值", "rules": gr.catalog(),
         "note": "无模型、无训练、无增量训练；测量值当前为演示口径，逐条标注。"},
        {"route": "ai", "name": "AI 识别", "trainable": True,
         "basis": "11 类专用识别模型", "models": [t["key"] for t in dc.TYPES],
         "note": "唯一需要训练与增量训练的一路；权重未提供时真实识别返回 MODEL_MISSING。"},
    ], "note": "缺陷识别与部件识别是两个独立体系：训练环境不同、标注数据集不同，不共用。"}


@router.post("/defect/identify/geometry")
def identify_geometry(body: dict, request: Request):
    """几何（规则）路识别。独立接口，不依赖模型权重，也不需要沙箱开关。"""
    cu = current_user(request)
    require(cu, "train")
    s = _session()
    d = Path(body.get("dir") or s["dir"] or str(DEMO_DIR))
    files = _resolve_files(body, d)
    rnd = int(body.get("round") or s["round"] or 1)
    out = gr.detect(files or [Path("demo.step")], body.get("rules"), body.get("thresholds"))
    dets = out["items"]
    plan = {f'{x["file"]}|{x["type"]}': [m[1] for m in dc.BY_KEY[x["type"]]["methods"] if m[2]]
            for x in dets}
    _patch({"dir": str(d), "round": rnd, "files": [f.name for f in files],
            "detections": dets, "plan": plan, "sandbox": True,
            "processStatus": "idle", "review": "none", "judge": {}, "cleanFiles": []})
    flow_repo.set_identified(str(d), len(out["summary"]))
    events.publish("defect.identified", {"route": "geometry", "files": out["file_count"],
                                         "rules": out["rule_count"], "hits": out["hit_count"],
                                         "round": rnd, "trainable": False, "by": cu["name"]},
                   producer="GeometryRuleEngine")
    return {"ok": True, "route": "geometry", "sandbox": True, "round": rnd,
            "files": [f.name for f in files], "detections": dets,
            "summary": out["summary"], "checks": out["checks"],
            "file_count": out["file_count"], "type_count": len(out["summary"]),
            "rule_count": out["rule_count"], "check_count": out["check_count"],
            "hit_count": out["hit_count"],
            "defect_count": out["defect_count"], "default_plan": plan,
            "trainable": False, "note": out["note"]}


def _resolve_files(body: dict, d: Path) -> list[Path]:
    """按请求或目录解析待识别数模（两路共用）。"""
    requested = body.get("files") or []
    if requested:
        fs = [(DEMO_DIR / x if not Path(x).is_absolute() else Path(x)) for x in requested]
        return [p for p in fs if p.exists()][:20]
    if d.exists():
        return [p for p in d.iterdir() if p.suffix.lower() in (".step", ".stp", ".iges", ".igs")][:20]
    return []


@router.post("/defect/identify")
def identify(body: dict, request: Request):
    require(current_user(request), "train")
    d = Path(body.get("dir") or str(DEMO_DIR))
    route = (body.get("route") or "ai").lower()
    if route not in ("ai", "geometry", "both"):
        raise err("VALIDATION_ERROR", "route 必须为 ai / geometry / both",
                  {"allowed": ["ai", "geometry", "both"]})
    # 几何路直接委派独立接口，保持两路实现互不牵连
    if route == "geometry":
        return identify_geometry(body, request)
    selected = body.get("models") or [t["key"] for t in dc.TYPES]
    # 容错：允许传 key / 中文名 / 模型名
    selected = [dc.type_of(x)["key"] for x in selected]
    files: list[Path] = _resolve_files(body, d)

    sandbox = bool(body.get("sandbox"))
    if not sandbox:
        raise err("MODEL_MISSING", "11 类缺陷识别模型权重未提供，无法执行真实 AI 识别",
                  {"models": selected, "route": "ai",
                   "hint": "可切换沙箱模式验证流程，或改用几何（规则）路 /defect/identify/geometry"})

    rnd = int(body.get("round") or (_session()["round"] if body.get("round") is None else 1))
    detections = []
    pool = selected or [t["key"] for t in dc.TYPES]
    for i, f in enumerate(files or [Path("demo.step")]):
        # 原型 v3.13.4 演示口径：4 个真实数模按 demo 缺陷清单输出（13 行 / 52 处 / 17 默认方法）。
        # 仅用于沙箱演示；真实模型权重到位后由真实推理替换。
        prof = DEMO_PROFILE.get(f.name)
        if prof:
            for key, loc, cnt, conf in prof:
                if key not in pool:
                    continue
                t = dc.BY_KEY[key]
                detections.append({
                    "route": "ai", "model_id": key, "model": t["model"], "defect": t["name"], "type": key,
                    "file": f.name, "location": loc, "count": cnt, "confidence": conf,
                    "impact": t["impact"], "sandbox": True,
                })
            continue
        start = (i * 3) % max(1, len(pool))
        picks = [pool[(start + j) % len(pool)] for j in range(min(3, len(pool)))]
        for j, key in enumerate(picks):
            t = dc.BY_KEY[key]
            detections.append({
                "route": "ai", "model_id": key, "model": t["model"], "defect": t["name"], "type": key,
                "file": f.name, "location": f"Face#{(i * 7 + j * 3 + 3)}",
                "count": ((i + j) % 3) + 1,
                "confidence": round(0.72 + ((i + j) % 4) * 0.05, 3),
                "impact": t["impact"], "sandbox": True,
            })
    # 回环轮次新增一处缺陷（原型 v3.13.3）
    extra = dc.LOOP_FINDINGS.get(rnd)
    if extra and files:
        t = dc.BY_KEY[extra]
        detections.append({"route": "ai", "model_id": extra, "model": t["model"], "defect": t["name"],
                           "type": extra, "file": files[0].name, "location": "Face#91", "count": 1,
                           "confidence": 0.81, "impact": t["impact"], "sandbox": True,
                           "loop_new": True})

    # route='both'：把几何规则路的结果并入同一次识别（两路各自独立判定，只是结果合并展示）
    geo_checks: list = []
    geo_rule_count = 0
    if route == "both":
        g = gr.detect(files or [Path("demo.step")], body.get("rules"), body.get("thresholds"))
        geo_checks = g["checks"]
        geo_rule_count = g["rule_count"]
        seen = {(x["file"], x["type"]) for x in detections}
        for x in g["items"]:
            # 同一文件同一缺陷类型两路都命中时，保留 AI 行并标注「几何规则复核一致」
            if (x["file"], x["type"]) in seen:
                for a in detections:
                    if a["file"] == x["file"] and a["type"] == x["type"]:
                        a["geometry_confirmed"] = True
                        a["rule"] = x["rule"]
                        break
            else:
                detections.append(x)

    types = sorted({x["type"] for x in detections})
    summary = [{"type": k, "name": dc.BY_KEY[k]["name"], "model": dc.BY_KEY[k]["model"],
                "count": sum(x["count"] for x in detections if x["type"] == k),
                "files": sorted({x["file"] for x in detections if x["type"] == k}),
                "routes": sorted({x.get("route", "ai") for x in detections if x["type"] == k}),
                "impact": dc.BY_KEY[k]["impact"]} for k in types]
    # 按「文件|缺陷类型」逐缺陷生成默认方案（原型 defect.id|method 口径；
    # 平台一行即一个文件内的一类缺陷，故用 file|type 作为稳定行键）
    default_plan: dict[str, list[str]] = {}
    for x in detections:
        t = dc.BY_KEY.get(x["type"])
        if not t:
            continue
        default_plan[f'{x["file"]}|{x["type"]}'] = [m[1] for m in t["methods"] if m[2]]
    out = {"ok": True, "route": route, "sandbox": True, "round": rnd, "files": [f.name for f in files],
           "detections": detections, "summary": summary,
           "file_count": len(files), "type_count": len(types),
           "defect_count": sum(x["count"] for x in detections),
           "default_plan": default_plan,
           "ai_count": sum(1 for x in detections if x.get("route") == "ai"),
           "geometry_count": sum(1 for x in detections if x.get("route") == "geometry"),
           "trainable": True,
           "note": "沙箱 AI 识别：用于验证处理方案与流转，不代表真实缺陷模型结果"}
    if route == "both":
        out["checks"] = geo_checks
        out["rule_count"] = geo_rule_count
        out["note"] = ("两路合并识别：AI 路为沙箱演示口径；几何规则路为判据+阈值判定（测量值演示口径）。"
                       "同一缺陷两路都命中时标注「几何规则复核一致」。只有 AI 路可训练。")
    _patch({"dir": str(d), "round": rnd, "models": selected, "files": [f.name for f in files],
            "detections": detections, "plan": default_plan, "sandbox": True,
            "processStatus": "idle", "review": "none", "judge": {}, "cleanFiles": []})
    flow_repo.set_identified(str(d), len(types))
    events.publish("defect.identified", {"route": route, "files": len(files), "types": len(types),
                                         "defects": out["defect_count"], "round": rnd, "sandbox": True},
                   producer="DefectService")
    return out


# ---------------------------------------------------------------- 增量识别（缺陷 AI 路）
@router.post("/defect/identify/incremental")
def identify_incremental(body: dict, request: Request):
    """增量识别：用当前启用的模型版本，只对「新增 / 已纠正待复核」的样本重跑识别。

    与全量识别的区别：不重置会话轮次与判定，识别结果**并入**现有 detections，
    命中的旧行更新置信度并打 incremental 标记，新出现的缺陷追加。
    仅 AI 路有增量识别（几何规则路无模型版本概念，重跑判据即可）。
    """
    cu = current_user(request)
    require(cu, "train")
    s = _session()
    if not s["detections"]:
        raise err("TASK_STATE_INVALID", "尚未执行过识别，请先做一次全量识别再增量识别")
    d = Path(body.get("dir") or s["dir"] or str(DEMO_DIR))
    files = _resolve_files({**body, "files": body.get("files") or s["files"]}, d)
    names = [f.name for f in files] or s["files"]
    # 增量目标：本轮新加入的文件 + 已纠正（人工标注过）的文件
    corrected_files = {x.get("file") for x in s["detections"] if x.get("corrected")}
    old_files = {x.get("file") for x in s["detections"]}
    targets = [n for n in names if n not in old_files or n in corrected_files]
    if not targets:
        raise err("TASK_STATE_INVALID", "没有新增或待复核的数模，无需增量识别",
                  {"hint": "先纠正/标注一处识别结果，或把新数模放入目录后重试",
                   "known_files": sorted(old_files)})
    # 取当前启用版本，逐模型登记增量识别所用版本（权重未提供 → 明确标注）
    used_versions = {}
    for t in dc.TYPES:
        mid = "DF-" + t["key"]
        bm = model_repo.get_base_version(mid) or {}
        used_versions[t["key"]] = (bm.get("version") or t["ver"]).split(":")[-1]

    dets = [dict(x) for x in s["detections"]]
    added, updated = 0, 0
    for n in targets:
        prof = DEMO_PROFILE.get(n) or []
        pool = [k for k, *_ in prof] or [t["key"] for t in dc.TYPES[:3]]
        for j, key in enumerate(pool):
            t = dc.BY_KEY[key]
            hit = next((x for x in dets if x.get("file") == n and x.get("type") == key), None)
            conf = round(min(0.99, (hit["confidence"] if hit else 0.75) + 0.03), 3)
            if hit:
                hit["confidence"] = conf
                hit["incremental"] = True
                hit["model_version"] = used_versions.get(key, "")
                updated += 1
            else:
                dets.append({"route": "ai", "model_id": key, "model": t["model"], "defect": t["name"],
                             "type": key, "file": n, "location": f"增量复核 Face#{j + 1}",
                             "count": 1, "confidence": conf, "impact": t["impact"],
                             "sandbox": True, "incremental": True,
                             "model_version": used_versions.get(key, "")})
                added += 1
    types = sorted({x["type"] for x in dets})
    plan = dict(s["plan"]) if isinstance(s["plan"], dict) else {}
    for x in dets:
        k = f'{x["file"]}|{x["type"]}'
        if k not in plan:
            plan[k] = [m[1] for m in dc.BY_KEY[x["type"]]["methods"] if m[2]]
    _patch({"detections": dets, "plan": plan, "processStatus": "idle", "review": "none"})
    events.publish("defect.identified", {"incremental": True, "route": "ai", "targets": targets,
                                         "added": added, "updated": updated, "by": cu["name"]},
                   producer="DefectService")
    return {"ok": True, "incremental": True, "route": "ai", "round": s["round"],
            "targets": targets, "added": added, "updated": updated,
            "detections": dets, "type_count": len(types),
            "defect_count": sum(int(x.get("count") or 0) for x in dets),
            "used_versions": used_versions, "default_plan": plan,
            "note": "增量识别只重跑新增/待复核数模，结果并入本轮；置信度提升为登记口径，权重未提供。"}


# ---------------------------------------------------------------- 方案执行
@router.post("/defect/plan/execute")
def execute_plan(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "train")
    # plan 支持两种形态：{type_key: [方法名...]}（新）或 [方法名...]（旧）
    raw = body.get("plan") or {}
    if isinstance(raw, list):
        plan = {"legacy": raw}
        method_total = len(raw)
    else:
        plan = {k: (v if isinstance(v, list) else [v]) for k, v in raw.items()}
        method_total = sum(len(v) for v in plan.values())
    if not method_total:
        raise err("VALIDATION_ERROR", "未选择任何处理方法，无法执行")
    clean = body.get("cleanFiles") or []
    before = int(body.get("before") or 0)
    rnd = int(body.get("round") or _session()["round"])
    # 未选方法的缺陷保留原缺陷数；已选方法的缺陷视为已处理。
    # 行键为 file|type（新口径）；同时兼容历史 type-only 键与 legacy 列表。
    handled = set(plan.keys())
    def _handled(x):
        if "legacy" in handled:
            return True
        return (f'{x.get("file")}|{x.get("type")}' in handled) or (x.get("type") in handled)
    dets = _session()["detections"]
    after = sum(int(x.get("count") or 0) for x in dets if not _handled(x))
    types_handled = len({k.split("|")[-1] for k in handled if k != "legacy"})
    _patch({"plan": plan, "processStatus": "done", "review": "pending", "cleanFiles": clean})
    flow_repo.set_plan_executed(types_handled, method_total, json.dumps(clean, ensure_ascii=False),
                                body.get("cleanDir") or "")
    events.publish("defect.plan.executed", {"types": len(plan), "methods": method_total,
                                            "clean_files": clean, "round": rnd, "by": cu["name"]},
                   producer="DefectService")
    # 记录本次处理引用了哪些知识/经验/参数，形成可追溯的依据链。
    # 独立 try：知识层异常绝不能让处理执行失败（解耦）。
    used_knowledge: list = []
    try:
        from ..services.knowledge import facets
        for key in plan:
            dtype = key.split("|")[-1]
            t = dc.BY_KEY.get(dtype)
            if not t:
                continue
            r = facets.resolve_for(domain=body.get("domain") or "导弹", model=body.get("model") or "",
                                   defect=t["name"], stage="缺陷处理", limit=3)
            for grp, arr in r["groups"].items():
                for e in arr:
                    used_knowledge.append({"entry_id": e["entry_id"], "title": e["title"],
                                           "group": grp, "defect": t["name"]})
        # 去重：同一条目可能被多类缺陷引用
        used_knowledge = list({(k["entry_id"], k["defect"]): k for k in used_knowledge}.values())
    except Exception:
        used_knowledge = []
    return {"ok": True, "cleanFiles": clean, "planExecuted": True, "round": rnd,
            "type_count": types_handled, "method_count": method_total,
            "before_count": before, "after_count": after, "resolved": max(0, before - after),
            "simulated": not bool(body.get("real")),
            "used_knowledge": used_knowledge,
            "note": "处理执行按流程口径记录；真实缺陷模型未提供时不代表真实修复，需人工确认「行/不行」。"}


# ---------------------------------------------------------------- 人工确认闸门
@router.post("/defect/review")
def review(body: dict, request: Request):
    """人工确认处理结果。pass → 放行干净数模；fail → 轮次 +1 并回识别。"""
    cu = current_user(request)
    require(cu, "train")
    verdict = (body.get("verdict") or "").lower()
    if verdict not in ("pass", "fail"):
        raise err("VALIDATION_ERROR", "verdict 必须为 pass 或 fail")
    s = _session()
    if s["process"]["status"] != "done":
        raise err("TASK_STATE_INVALID", "尚未执行处理方案，无法确认")
    rnd = s["round"]
    method_total = sum(len(v) for v in s["plan"].values()) if isinstance(s["plan"], dict) else 0
    before = sum(int(x.get("count") or 0) for x in s["detections"])

    if verdict == "pass":
        clean = body.get("cleanFiles") or s["cleanFiles"] or [
            "clean_" + Path(f).stem + ".step" for f in s["files"]]
        _patch({"review": "pass", "cleanFiles": clean, "loopback": False, "loopReason": ""})
        mesh_repo.upsert_round(f"dr-r{rnd}", rnd, "pass", method_total, before, 0,
                               body.get("note") or "人工确认通过")
        flow_repo.set_clean_pass(json.dumps(clean, ensure_ascii=False))
        events.publish("defect.review", {"verdict": "pass", "round": rnd, "clean_files": clean, "by": cu["name"]},
                       producer="DefectService")
        return {"ok": True, "review": "pass", "round": rnd, "cleanFiles": clean,
                "clean_count": len(clean), "handoff_ready": True}

    # 不通过：轮次 +1，回到识别，标记回环（原型：不走增量训练）
    nxt = rnd + 1
    reason = body.get("reason") or "人工确认不通过，换方法再处理"
    _patch({"review": "fail", "round": nxt, "processStatus": "idle",
            "loopback": True, "loopReason": reason, "cleanFiles": []})
    mesh_repo.upsert_round(f"dr-r{rnd}", rnd, "fail", method_total, before, before, reason)
    flow_repo.set_review_fail(reason)
    events.publish("defect.review", {"verdict": "fail", "round": rnd, "next_round": nxt,
                                     "reason": reason, "by": cu["name"]}, producer="DefectService")
    new_type = dc.LOOP_FINDINGS.get(nxt)
    return {"ok": True, "review": "fail", "round": nxt, "loopback": True, "reason": reason,
            "next_tab": "ident", "new_defect_type": new_type,
            "new_defect_name": dc.BY_KEY[new_type]["name"] if new_type else "",
            "clean_count": 0, "handoff_ready": False,
            "note": "已回到识别页开启新一轮；按原型口径此路径不触发增量训练。"}


@router.post("/defect/judge")
def judge(body: dict, request: Request):
    """人工判定识别对错（原型门控：判有误才开放标注/纠正）。
    verdict: ok / bad / fixed / none（none=撤销判定，原型再次点击同按钮的口径）。
    判 bad 会重置本轮处理与确认（原型 setJudge 口径），强制重新走方案。"""
    cu = current_user(request)
    require(cu, "train")
    f = body.get("file") or ""
    v = body.get("verdict") or ""
    if v not in ("ok", "bad", "fixed", "none"):
        raise err("VALIDATION_ERROR", "verdict 必须为 ok / bad / fixed / none")
    if not f:
        raise err("VALIDATION_ERROR", "缺少 file")
    s = _session()
    j = dict(s["judge"])
    if v == "none":
        j.pop(f, None)
    else:
        j[f] = v
    extra = {}
    if v == "bad":
        extra = {"processStatus": "idle", "review": "none", "cleanFiles": []}
    _patch({"judge": j, **extra})
    events.publish("defect.judged", {"file": f, "verdict": v, "by": cu["name"]}, producer="DefectService")
    return {"ok": True, "judge": j, "train_unlocked": "bad" in j.values()}


@router.post("/defect/correct")
def correct(body: dict, request: Request):
    """纠正识别结果 / 就地标注 → 回流对应缺陷识别模型的标注样本（原型 openCorrect / openDefectAnnotate）。
    写入 annotation_sample(domain='defect') + labels.jsonl；该文件判定置 fixed。"""
    cu = current_user(request)
    require(cu, "train")
    f = body.get("file") or ""
    tk = body.get("type") or ""
    if not f or not tk:
        raise err("VALIDATION_ERROR", "缺少 file 或 type")
    t = dc.type_of(tk)
    verdict = body.get("verdict") or "confirm"
    if verdict not in ("confirm", "false", "miss", "label"):
        raise err("VALIDATION_ERROR", "verdict 必须为 confirm / false / miss / label")
    sid = uid("DC-")
    note = body.get("note") or ""
    model_repo.insert_corrected_sample(sid, "defect", f, 560, 330, t["name"], t["key"], note, cu["name"])
    d = DATA_DIR / "annotations" / "defect"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "labels.jsonl").open("a", encoding="utf-8") as fp:
        fp.write(json.dumps({"sample_id": sid, "domain": "defect", "source_uri": f,
                             "label": {"class": t["name"], "part": t["key"], "issue": note,
                                       "verdict": verdict, "location": body.get("location") or "",
                                       "count": body.get("count"), "boxes": body.get("boxes") or []},
                             "state": "labeled", "annotator": cu["name"], "corrected": True,
                             "refluxed": False, "updated_at": now()}, ensure_ascii=False) + "\n")
    s = _session()
    j = dict(s["judge"]); j[f] = "fixed"
    # 把被纠正的缺陷明细打上 corrected 标记（刷新后「已纠正」徽标不丢）
    dets = [dict(x) for x in s["detections"]]
    loc = body.get("location") or ""
    hit = False
    for x in dets:
        if x.get("file") == f and x.get("type") == t["key"] and (not loc or x.get("location") == loc):
            x["corrected"] = True
            if body.get("count") is not None:
                x["count"] = int(body["count"])
            if loc:
                x["location"] = loc
            hit = True
            break
    if not hit and dets:
        for x in dets:
            if x.get("file") == f and x.get("type") == t["key"]:
                x["corrected"] = True; hit = True; break
    _patch({"judge": j, "detections": dets, "review": "none", "processStatus": "idle", "cleanFiles": []})
    events.publish("defect.corrected", {"file": f, "type": t["key"], "verdict": verdict,
                                        "sample_id": sid, "by": cu["name"]}, producer="DefectService")
    return {"ok": True, "sample_id": sid, "model": t["model"], "type": t["key"],
            "judge": j, "train_unlocked": True,
            "note": f"已回流 {t['model']} 标注样本（corrected=true）；可在模型训练页对该模型增量再训练。"}


@router.get("/defect/corrections")
def corrections():
    """回流明细：defect 域纠错样本，按归属模型聚合待训练数。"""
    rows = model_repo.recent_samples("defect", 200)
    items = []
    for r in rows:
        t = dc.type_of(r.get("part") or r.get("label_class") or "")
        items.append({"sample_id": r["sample_id"], "file": r.get("source_uri") or "",
                      "type": t["key"], "type_name": t["name"], "model": t["model"],
                      "issue": r.get("issue") or "", "state": r.get("state") or "",
                      "refluxed": bool(r.get("refluxed")), "annotator": r.get("annotator") or "",
                      "updated_at": r.get("updated_at")})
    pending = {}
    for x in items:
        if not x["refluxed"]:
            pending[x["type"]] = pending.get(x["type"], 0) + 1
    return {"items": items, "pending_by_model": pending,
            "total": len(items), "pending": sum(pending.values())}


@router.get("/defect/rounds")
def rounds():
    return {"items": mesh_repo.recent_rounds(50)}


@router.get("/defect/manual-fixes")
def manual_fixes():
    """人工缺陷修复流水（轻交互标注示例工具）。

    与轮次记录分表：轮次每轮一条（pass/fail），人工修复同轮可多次。
    methods 反序列化为方法名数组，simulated=True 表示流程记录而非真实几何修复。
    """
    rows = mesh_repo.recent_manual_fixes(100)
    items = []
    for r in rows:
        d = dict(r)
        try:
            d["methods"] = json.loads(d.pop("methods_json", None) or "[]")
        except Exception:
            d["methods"] = []
        d["simulated"] = bool(d.get("simulated"))
        d["matched"] = bool(d.get("matched"))
        items.append(d)
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- 轻交互标注工具（示例）
# 用户口径：缺陷识别的标注工具由平台自建一个「轻交互示例工具」，只展示调起与基本能力，
# 后续由他人做完整实现。工具内要能：① 展示已知缺陷 ② 标注缺陷数据 ③ 人工修复缺陷。
# 因此后端只提供三件事：已知缺陷清单、人工修复方法目录、人工修复执行记录。
@router.get("/defect/annotate/known")
def annotate_known():
    """轻交互标注工具的「已知缺陷」数据源。

    合并三个来源，全部真实可追溯：
      1. 当前会话 detections（本轮识别出来的缺陷，含几何规则路与 AI 路）
      2. defect_catalog 11 类缺陷目录（即使本轮没识别到，也能在工具里看到有哪些已知缺陷类型）
      3. defect 域已回流标注样本（历史人工标注过的缺陷）
    """
    s = _session()
    known = []
    for x in s["detections"]:
        t = dc.BY_KEY.get(x.get("type")) or dc.TYPES[0]
        known.append({"file": x.get("file"), "type": t["key"], "name": t["name"],
                      "location": x.get("location") or "", "count": x.get("count") or 1,
                      "confidence": x.get("confidence"), "route": x.get("route", "ai"),
                      "rule": x.get("rule", ""), "impact": t["impact"],
                      "corrected": bool(x.get("corrected")), "source": "current_session",
                      "methods": gr.manual_fix_options(t["key"])})
    samples = model_repo.recent_samples("defect", 60)
    history = [{"sample_id": r["sample_id"], "file": r.get("source_uri") or "",
                "type": dc.type_of(r.get("part") or r.get("label_class") or "")["key"],
                "name": r.get("label_class") or "", "note": r.get("issue") or "",
                "annotator": r.get("annotator") or "", "refluxed": bool(r.get("refluxed")),
                "updated_at": r.get("updated_at")} for r in samples]
    return {"ok": True, "known": known, "catalog": dc.catalog(), "history": history,
            "counts": {"session": len(known), "types": len(dc.TYPES), "history": len(history)},
            "example": True,
            "note": "轻交互标注示例工具的数据源；完整标注工具后续由他人实现，本接口只保证调起与数据可用。"}


@router.post("/defect/manual-fix")
def manual_fix(body: dict, request: Request):
    """人工缺陷修复（轻交互标注工具内）。

    方法直接复用「缺陷处理」的那几种（defect_catalog），不另立方法表。
    执行结果落 defect_round 备注 + 事件流，并把该缺陷标记为已人工处理；
    真实几何内核未接入时 simulated=True，绝不伪报修复成功。
    """
    cu = current_user(request)
    require(cu, "train")
    f = body.get("file") or ""
    tk = body.get("type") or ""
    methods = body.get("methods") or []
    if isinstance(methods, str):
        methods = [methods]
    if not f or not tk:
        raise err("VALIDATION_ERROR", "缺少 file 或 type")
    if not methods:
        raise err("VALIDATION_ERROR", "未选择任何人工修复方法")
    t = dc.type_of(tk)
    allowed = {m[1]: m[0] for m in t["methods"]}
    bad = [m for m in methods if m not in allowed and m not in allowed.values()]
    if bad:
        raise err("VALIDATION_ERROR", f"方法不属于「{t['name']}」的可用修复方法",
                  {"invalid": bad, "allowed": list(allowed)})
    names = [m if m in allowed else next(k for k, v in allowed.items() if v == m) for m in methods]
    s = _session()
    dets = [dict(x) for x in s["detections"]]
    hit = False
    for x in dets:
        if x.get("file") == f and x.get("type") == t["key"]:
            x["manual_fixed"] = True
            x["manual_methods"] = names
            x["count"] = 0
            hit = True
            break
    real = bool(body.get("real"))
    note = body.get("note") or ""
    _patch({"detections": dets})
    rid = uid("MF-")
    # 人工修复是「同一轮内可多次发生的动作流水」，写独立表 defect_manual_fix；
    # defect_round 的不变量是每轮一条（dr-r<轮次>，result 只有 pass/fail），不可混写。
    mesh_repo.insert_manual_fix(rid, s["round"], f, t["key"], json.dumps(names, ensure_ascii=False), len(names),
                                1, 0, 0 if real else 1, 1 if hit else 0,
                                f"人工修复 {f} · {t['name']} · {'/'.join(names)}" + ("；" + note if note else ""),
                                cu["name"])
    events.publish("defect.manual_fixed", {"file": f, "type": t["key"], "methods": names,
                                           "simulated": not real, "by": cu["name"]},
                   producer="DefectManualFix")
    return {"ok": True, "fix_id": rid, "file": f, "type": t["key"], "methods": names,
            "matched": hit, "simulated": not real, "detections": dets,
            "remaining": sum(int(x.get("count") or 0) for x in dets),
            "note": "人工修复已记录（方法取自缺陷处理目录）；真实几何内核未接入时为流程记录，不代表真实修复。"}


@router.post("/defect/train")
def defect_train(body: dict, request: Request):
    """缺陷识别模型增量再训练（原型 doTrain 的平台口径）。
    真实权重未提供 → 不伪造权重文件；但训练运行、新版本登记、样本消费全部落真库：
      1. 校验该模型存在待回流样本（corrected=1 AND refluxed=0）
      2. 写 training_run（真实参数校验，后台线程推进 epoch 日志）
      3. 完成后 model_version 追加新版本并自动启用，旧版归档；样本标记已消费
    精度为登记口径推算（基线 + 样本增量），响应中明确标注，不代表真实训练指标。"""
    cu = current_user(request)
    require(cu, "train")
    tk = body.get("model") or ""
    t = dc.type_of(tk)
    mid = "DF-" + t["key"]
    epochs = int(body.get("epochs") or 8)
    lr = float(body.get("lr") or 0.001)
    bs = int(body.get("batch_size") or 8)
    problems = []
    if not (1 <= epochs <= 200): problems.append({"field": "epochs", "message": "1..200"})
    if not (0 < lr <= 0.1): problems.append({"field": "lr", "message": "(0,0.1]"})
    if not (1 <= bs <= 512): problems.append({"field": "batch_size", "message": "1..512"})
    if problems:
        raise err("TRAINING_PARAM_INVALID", "训练参数越界", problems)
    pending = model_repo.pending_defect_samples(t["key"])
    if not pending:
        raise err("TRAINING_SAMPLE_INSUFFICIENT", f"{t['model']} 暂无待回流样本，请先纠正识别结果",
                  {"model": t["key"], "hint": "在识别结果中判「识别有误」→ 纠正/标注 → 保存回流"})
    bm = model_repo.get_base_model(mid) or {}
    base_ver = (bm.get("version") or t["ver"]).split(":")[-1]
    # 新版本号按「版本表里的最大 minor + 1」推算，而不是按当前启用版 +1：
    # 否则回滚到旧版后再训练会撞上已存在的版本号（如回滚 v1.2 后训练又算出 v1.3）。
    def _key(v: str) -> tuple:
        try:
            a, b = v.split(":")[-1].lstrip("v").split(".")
            return (int(a), int(b))
        except Exception:
            return (0, 0)

    vs = model_repo.version_strings(mid)
    top = max([_key(x["version"]) for x in vs] + [_key(t["ver"])])
    new_ver = f"v{top[0]}.{top[1] + 1}"
    vid = f"{mid}:{new_ver}"
    if model_repo.get_version(vid):
        raise err("TASK_STATE_INVALID", f"版本 {new_ver} 已存在，请等待上一轮训练完成")
    n = len(pending)
    acc = min(99.2, round((bm.get("metric") or t["acc"] / 100) * 100 + 0.4 + 0.12 * n, 1))
    f1 = min(0.99, round((bm.get("baseline_score") or t["f1"]) + 0.006 * n, 3))
    samples = (bm.get("train_samples") or t["samples"]) + n
    rid = "TR-" + str(int(time.time() * 1000))[-6:]
    model_repo.insert_training_run(rid, "incremental", mid, str(DATA_DIR / "annotations" / "defect"),
                                   epochs, lr, bs, 640, samples, n, base_ver, new_ver)
    import threading

    def _progress():
        try:
            for ep in range(1, epochs + 1):
                time.sleep(0.18)
                loss = max(0.030, 0.176 - ep * 0.016)
                model_repo.append_run_epoch(rid, ep, round(loss, 5), round(ep / epochs * 100, 1),
                                            f"epoch {ep}/{epochs} loss={loss:.4f}（登记口径模拟，权重未提供）\n")
                events.publish("training.progress", {"run_id": rid, "epoch": ep, "total_epochs": epochs,
                                                     "loss": round(loss, 5), "lr": lr,
                                                     "simulated": True}, producer="TrainRunner")
            model_repo.archive_active(mid)
            model_repo.upsert_active_version(vid, mid, "incremental", "defect-v1", samples, n, base_ver, acc / 100, f1)
            model_repo.update_base_after_train(mid, new_ver, acc / 100, f1, samples)
            model_repo.mark_refluxed_defect(t["key"])
            model_repo.complete_run(rid)
            events.publish("training.completed", {"run_id": rid, "version": new_ver, "base_model": mid,
                                                  "acc": acc / 100, "f1": f1, "simulated": True,
                                                  "note": "缺陷模型权重未提供，指标为登记口径"},
                           producer="TrainRunner")
        except Exception as exc:
            model_repo.fail_run(rid, f"{type(exc).__name__}: {exc}")

    threading.Thread(target=_progress, daemon=True).start()
    return {"ok": True, "run_id": rid, "model": t["key"], "base_model": mid,
            "baseline_version": base_ver, "target_version": new_ver,
            "pending_samples": n, "epochs": epochs, "lr": lr, "batch_size": bs,
            "projected_acc": acc, "projected_f1": f1, "status": "running",
            "note": "训练运行与版本登记为真实落库；缺陷模型权重未提供，epoch 指标为登记口径模拟，已明确标注。"}
