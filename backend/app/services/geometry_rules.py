"""缺陷识别 · 几何（规则）路。

【定位】缺陷识别内部分两路，本模块是其中的「几何规则路」：
  - 几何规则路：靠可量化的几何判据 + 阈值直接判定，**无模型、无训练、无增量训练**。
  - AI 路：11 个 DF-* 识别模型（见 defect_catalog），**只有这一路需要训练与增量训练**。
两路输出的缺陷类型共用同一套 defect_catalog 类型体系，因此下游「处理方法 / 人工修复 /
标注回流」完全复用，不需要各写一套。

【当前实现口径】纯本地规则演示（用户 2026-12-02 明确选择）：
  - 判据、阈值、量纲、判定逻辑都是真实定义，可直接被后续真实几何内核替换；
  - 测量值目前是「按文件名 + 判据确定性生成的演示值」，不是真实几何内核读数，
    每条结果都带 `simulated=True` 与 `measure_source` 说明，绝不伪报真实测量。
  - `source_tool` 字段登记了将来接真实内核时对应的 GridStar MCP 工具名，
    换实现时只改 `_measure()` 一个函数，规则表与判定逻辑不用动（解耦点）。

【与已废弃体系的区别】历史上的 M-DIRTY「几何脏面识别」是一个独立 AI 模型点位，
已按用户口径删除。几何规则路不是模型，不进模型库，不出现在训练页。
"""
from __future__ import annotations
import hashlib
from pathlib import Path

# 判据项：
#   key         判据键（稳定标识，前端按此勾选）
#   name        判据中文名
#   defect      命中后归入的缺陷类型 key（对齐 defect_catalog.TYPES）
#   metric      测量量名称
#   unit        量纲
#   op          判定方向：">" 表示测量值 > 阈值即命中；"<" 表示测量值 < 阈值即命中
#   threshold   默认阈值（可在识别请求里按判据覆盖）
#   scale       演示测量值的量级基准（真实内核接入后不再使用）
#   source_tool 将来接真实内核时的 GridStar MCP 工具名（登记用，当前不调用）
#   desc        判据说明（中文，给用户看懂"这条规则在查什么"）
RULES: list[dict] = [
    {"key": "free_edge", "name": "自由边计数", "defect": "leak",
     "metric": "自由边数量", "unit": "条", "op": ">", "threshold": 0, "scale": 6,
     "source_tool": "DealWatertight", "desc": "水密检查后仍存在自由边，说明数模有开口，材料点会漏出。"},
    {"key": "gap_width", "name": "最大缝隙宽度", "defect": "hole",
     "metric": "最大缝隙宽度", "unit": "mm", "op": ">", "threshold": 0.05, "scale": 0.4,
     "source_tool": "GetDealWatertightTolenrance", "desc": "面与面之间的缝隙超过水密公差即判为孔洞/缝隙。"},
    {"key": "dup_face", "name": "重复面/自相交对数", "defect": "overlap",
     "metric": "重叠面对数", "unit": "对", "op": ">", "threshold": 0, "scale": 3,
     "source_tool": "UGDelRedundantDom", "desc": "同一位置存在多张面或面自相交，会产生负体积单元。"},
    {"key": "small_face", "name": "碎面面积占比", "defect": "redun",
     "metric": "小于阈值的碎面数", "unit": "个", "op": ">", "threshold": 0, "scale": 12,
     "source_tool": "UGSurfaceProcessing", "desc": "面积远小于目标网格尺寸的碎面会让局部网格暴增。"},
    {"key": "nonmanifold_edge", "name": "非流形边计数", "defect": "nonmanifold",
     "metric": "非流形边数量", "unit": "条", "op": ">", "threshold": 0, "scale": 2,
     "source_tool": "UGDelRedundantDom", "desc": "一条边被 3 张以上面共用，内外判断混乱。"},
    {"key": "min_angle", "name": "最小面夹角", "defect": "tangent",
     "metric": "相邻面最小夹角", "unit": "°", "op": "<", "threshold": 5.0, "scale": 12.0,
     "source_tool": "ExamineDomain", "desc": "相邻面近似相切（夹角过小）会导致交界处网格过度加密。"},
    {"key": "curve_gap", "name": "曲线断口长度", "defect": "curvegap",
     "metric": "最大曲线断口", "unit": "mm", "op": ">", "threshold": 0.02, "scale": 0.12,
     "source_tool": "GetAllObjectByType", "desc": "曲线未闭合的断口会干扰基于曲线的面操作。"},
    {"key": "degenerate_curve", "name": "退化曲线长度", "defect": "curve",
     "metric": "最短曲线长度", "unit": "mm", "op": "<", "threshold": 0.01, "scale": 0.05,
     "source_tool": "GetAllObjectByType", "desc": "长度趋零的退化曲线属于低优先级缺陷，一般可忽略。"},
    {"key": "face_normal", "name": "法向异常面计数", "defect": "badface",
     "metric": "法向异常面数", "unit": "个", "op": ">", "threshold": 0, "scale": 4,
     "source_tool": "UGDamageRepari", "desc": "法向翻转或无法求值的面在编辑/网格化时会直接报错。"},
    {"key": "edge_deviation", "name": "边贴合偏差", "defect": "inexact",
     "metric": "边最大贴合偏差", "unit": "mm", "op": ">", "threshold": 0.03, "scale": 0.15,
     "source_tool": "UGDamageRepari", "desc": "边与所在曲面偏差过大，网格贴合度差且后续难修改。"},
    {"key": "baffle_thickness", "name": "挡板厚度", "defect": "baffle",
     "metric": "最小挡板厚度", "unit": "mm", "op": "<", "threshold": 0.001, "scale": 0.02,
     "source_tool": "CADIntersect", "desc": "零厚度挡板在重建外壳后会丢失阻挡作用，需嵌入流体域。"},
]

BY_KEY = {r["key"]: r for r in RULES}
RULE_KEYS = [r["key"] for r in RULES]


def catalog() -> list[dict]:
    """前端可直接渲染的判据目录（含默认阈值与说明）。"""
    return [{**r, "default_threshold": r["threshold"]} for r in RULES]


def rule_of(token: str) -> dict | None:
    return BY_KEY.get(token)


def _seed(file_name: str, rule_key: str) -> float:
    """由「文件名 + 判据键」生成 0..1 的确定性种子。
    同一个文件同一条判据每次识别结果一致，便于回归与人工比对；
    真实几何内核接入后本函数不再被使用。"""
    h = hashlib.sha256(f"{file_name}|{rule_key}".encode("utf-8")).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def _measure(file_name: str, rule: dict) -> tuple[float, str]:
    """取测量值。**这是接真实几何内核时唯一需要替换的函数。**

    当前为演示口径：按确定性种子在 0..2×scale 之间取值，
    保证既有命中也有未命中，能完整演示「规则命中 → 处理 → 人工确认」链路。
    """
    s = _seed(file_name, rule["key"])
    val = round(s * rule["scale"] * 2, 4)
    if rule["unit"] in ("条", "个", "对"):
        val = float(int(val))
    return val, "演示测量值（按文件名+判据确定性生成，非真实几何内核读数）"


def _hit(value: float, rule: dict, threshold: float) -> bool:
    return value > threshold if rule["op"] == ">" else value < threshold


def detect(files: list, rules: list[str] | None = None,
           thresholds: dict | None = None) -> dict:
    """对一批数模执行几何规则检查。

    files      文件名或 Path 列表
    rules      要跑的判据 key 列表；None = 全部
    thresholds {判据key: 阈值} 覆盖默认阈值

    返回 {items, summary, checks, hit_count, note}；items 结构与 AI 路的 detections 对齐，
    额外带 route='geometry' / rule / measured / threshold / simulated 字段。
    """
    from . import defect_catalog as dc

    keys = [k for k in (rules or RULE_KEYS) if k in BY_KEY]
    if not keys:
        keys = list(RULE_KEYS)
    th = dict(thresholds or {})
    names = [f if isinstance(f, str) else Path(f).name for f in (files or ["demo.step"])]

    items, checks = [], []
    for name in names:
        for k in keys:
            r = BY_KEY[k]
            limit = float(th.get(k, r["threshold"]))
            val, src = _measure(name, r)
            hit = _hit(val, r, limit)
            checks.append({"file": name, "rule": k, "rule_name": r["name"],
                           "metric": r["metric"], "unit": r["unit"],
                           "measured": val, "threshold": limit, "op": r["op"],
                           "pass": not hit, "simulated": True})
            if not hit:
                continue
            t = dc.BY_KEY[r["defect"]]
            # 计数类判据直接用测量值作为缺陷处数；长度/角度类判据记 1 处
            cnt = int(val) if r["unit"] in ("条", "个", "对") and val >= 1 else 1
            items.append({
                "route": "geometry", "model_id": r["defect"], "model": "几何规则：" + r["name"],
                "defect": t["name"], "type": r["defect"], "file": name,
                "location": f'{r["metric"]} {val}{r["unit"]}',
                "count": cnt, "confidence": 1.0, "impact": t["impact"],
                "rule": k, "rule_name": r["name"], "measured": val, "unit": r["unit"],
                "threshold": limit, "op": r["op"], "measure_source": src,
                "source_tool": r["source_tool"], "sandbox": True, "simulated": True,
            })

    types = sorted({x["type"] for x in items})
    summary = [{"type": k, "name": dc.BY_KEY[k]["name"], "model": "几何规则判定",
                "count": sum(x["count"] for x in items if x["type"] == k),
                "files": sorted({x["file"] for x in items if x["type"] == k}),
                "impact": dc.BY_KEY[k]["impact"], "route": "geometry"} for k in types]
    return {
        "items": items, "summary": summary, "checks": checks,
        "file_count": len(names), "rule_count": len(keys),
        "check_count": len(checks), "hit_count": len(items),
        "defect_count": sum(x["count"] for x in items),
        "trainable": False,
        "note": "几何规则路：按判据+阈值直接判定，无模型、无训练。"
                "当前测量值为演示口径（已逐条标注），接入真实几何内核后只需替换 _measure()。",
    }


def manual_fix_options(defect_key: str) -> list[dict]:
    """某类缺陷可用于「人工修复」的方法清单 —— 直接复用缺陷处理目录，
    不另立一套方法表（用户口径：先用缺陷处理的那几种）。"""
    from . import defect_catalog as dc
    t = dc.BY_KEY.get(defect_key) or dc.TYPES[0]
    return [{"key": m[0], "name": m[1], "default": m[2], "desc": m[3]} for m in t["methods"]]
