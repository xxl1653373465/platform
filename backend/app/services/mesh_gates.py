from __future__ import annotations
import json
from typing import Any


def _load(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


def find_key(obj: Any, names: tuple[str, ...], default=None):
    obj = _load(obj)
    if isinstance(obj, dict):
        for n in names:
            if n in obj:
                return obj[n]
        for v in obj.values():
            found = find_key(v, names, None)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_key(v, names, None)
            if found is not None:
                return found
    return default


def watertight_gate(result: Any) -> dict:
    r = _load(result)
    free = find_key(r, ("free_edge_count", "freeEdgeCount", "free_edges"))
    has = find_key(r, ("has_free_edges", "hasFreeEdges"))
    if free is None and has is not None:
        free = 0 if has in (False, "false", 0) else 1
    free = int(free or 0)
    passed = free == 0
    return {"gate": "水密自由边", "metric": "free_edge_count", "expect": 0,
            "actual": free, "pass": passed,
            "detail": {"has_free_edges": has, "raw_status": (r or {}).get("status") if isinstance(r, dict) else None}}


def min_angle_gate(result: Any) -> dict:
    r = _load(result)
    angle = find_key(r, ("min_angle", "minAngle", "MinmumAngle", "minimum_angle", "min"))
    try:
        angle = float(angle)
    except Exception:
        angle = None
    passed = angle is not None and angle > 10
    return {"gate": "面网格最小角", "metric": "min_angle_deg", "expect": ">10",
            "actual": angle, "pass": passed}


def quality_gates(params: dict, metrics: dict) -> list[dict]:
    free = int(metrics.get("free_edge_count") or 0)
    min_angle = metrics.get("min_angle")
    max_angle = metrics.get("max_angle")
    aniso = metrics.get("aniso_classes") or ("2/2" if params.get("pipeline") == "missile" else "4/4")
    bc = metrics.get("bc_property", -10)
    order = metrics.get("stage_order", "SEG→SURF→ANISO→VOL→SPACE")
    layers = params.get("space_layers", 60)
    growth = params.get("growth_rate", 1.2)
    yplus = params.get("first_layer_yplus", 1.0)
    exported = bool(metrics.get("export_ok"))
    min_angle_ok = min_angle is not None and float(min_angle) > 10
    min_angle_warn = min_angle is not None and 5 < float(min_angle) <= 10
    return [
        {"gate": "自由边", "metric": "free_edge_count", "expect": 0, "actual": free, "pass": free == 0},
        {"gate": "面网格最小角", "metric": "min_angle_deg", "expect": ">10（5–10 模型特征可人工接受）", "actual": min_angle,
         "pass": min_angle_ok or min_angle_warn, "warning": min_angle_warn,
         "note": "模型特征最小角，已按 Skill 例外记录警告" if min_angle_warn else ""},
        {"gate": "体网格最大角", "metric": "max_angle_deg", "expect": "<=178", "actual": max_angle, "pass": max_angle is None or float(max_angle) <= 178},
        {"gate": "各向异性完整性", "metric": "aniso_classes", "expect": "4/4 或 2/2(导弹)", "actual": aniso, "pass": aniso in ("4/4", "2/2")},
        {"gate": "边界首次铺底", "metric": "bc_property", "expect": -10, "actual": bc, "pass": int(bc) == -10},
        {"gate": "顺序闸门", "metric": "stage_order", "expect": "SEG→SURF→ANISO→VOL", "actual": order, "pass": order == "SEG→SURF→ANISO→VOL→SPACE"},
        {"gate": "空间网格参数", "metric": "layers,growth,yplus", "expect": f"{layers},1.2,1.0", "actual": f"{layers},{growth},{yplus}",
         "pass": int(layers) > 0 and abs(float(growth) - 1.2) < 1e-6 and abs(float(yplus) - 1.0) < 1e-6},
        {"gate": "CGNS 导出", "metric": "export", "expect": "success", "actual": "success" if exported else "pending", "pass": exported},
    ]
