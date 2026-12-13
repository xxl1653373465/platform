"""02A 脏几何 · 缺陷类型与处理方法权威目录。

口径来源：06-交互原型 v3.13.4 `02A-脏几何处理.html` 的 `TYPES` 常量。
实测该常量为 **11 类 / 36 个方法条目 / 13 个默认方法**（33 个去重方法名）。
原型 README 中「44 方法 / 17 默认」的表述与代码不符，本模块以代码为准。

方法名与 GridStar 几何处理菜单一致（Shrink Wrap / Gaps / Missing Faces / Tangency ...）。
平台不提供缺陷识别模型权重，识别接口默认返回 MODEL_MISSING；
本目录只定义「类型 / 可用方法 / 默认方法 / 影响」，供前端选择与方案执行记录使用。

v3.25：每类增加 category 字段（A 水密性 / B 干涉 / C 尺度），
与《几何缺陷与特征定义分类（航空航天流体）》Excel 的分组对齐。
"""
from __future__ import annotations

# 方法项：(method_key, 方法名, 是否默认, 说明)
TYPES: list[dict] = [
    {
        "key": "hole", "category": "A", "name": "孔洞/缝隙", "model": "孔洞/缝隙识别模型",
        "ver": "v1.4", "acc": 94.2, "f1": 0.913, "samples": 1820,
        "impact": "流体域泄漏，体网格无法生成",
        "methods": [
            ("fix_holes", "Fix Holes 补大孔", True, "识别并封补尺寸较大的孔洞"),
            ("shrink_small", "Shrink Wrap 自动封闭小孔", True, "重建外壳时自动封闭小尺寸孔洞"),
            ("leak_threshold", "Define Leakage Threshold 泄漏阈值封堵", True, "按最大泄漏尺寸自动识别并封堵"),
            ("gaps_fill", "Gaps 补缝", False, "逐条修补面与面之间的缝隙"),
            ("missing_faces", "Missing Faces 补面", False, "补齐缺失面片"),
        ],
    },
    {
        "key": "overlap", "category": "B", "name": "面重叠/自相交", "model": "面重叠/自相交识别模型",
        "ver": "v1.2", "acc": 92.6, "f1": 0.889, "samples": 960,
        "impact": "负体积或畸变单元，网格失败",
        "methods": [
            ("shrink_rebuild", "Shrink Wrap 重建外壳", True, "忽略原始重叠或自相交面，重新生成外壳"),
            ("duplicates", "Duplicates 去重", False, "删除重复面"),
            ("clean_intersect", "手动清理相交区", False, "对局部相交面做裁剪或重建"),
        ],
    },
    {
        "key": "redun", "category": "C", "name": "冗余边/碎面", "model": "冗余边/碎面识别模型",
        "ver": "v1.3", "acc": 90.8, "f1": 0.871, "samples": 1240,
        "impact": "局部网格暴增、质量恶化",
        "methods": [
            ("simplify", "Shrink Wrap 自动简化", True, "重建外壳时自动简化冗余边与碎面"),
            ("split_edges", "Split Edges 分割边", False, "按需要拆分过长或错误连接的边"),
            ("extra_edges", "Extra Edges 清理多余边", False, "清理不参与面定义的冗余边"),
            ("small_faces", "Small Faces 移除碎面", False, "移除面积过小的碎片面"),
        ],
    },
    {
        "key": "baffle", "category": "B", "name": "无厚度挡板", "model": "无厚度挡板识别模型",
        "ver": "v1.0", "acc": 88.4, "f1": 0.842, "samples": 420,
        "impact": "重建外壳后挡板失去阻挡作用",
        "methods": [
            ("intersect", "Intersect 嵌入流体域", True, "把挡板面嵌入流体域，恢复阻挡作用"),
            ("keep_baffle", "保留为内部挡板面", False, "保留原始挡板并指定为内部边界"),
        ],
    },
    {
        "key": "curve", "category": "C", "name": "曲线缺陷", "model": "曲线缺陷识别模型",
        "ver": "v1.0", "acc": 86.9, "f1": 0.828, "samples": 380,
        "impact": "影响面操作（优先级低）",
        "methods": [
            ("ignore", "忽略（优先级低）", True, "不影响主体网格时暂不处理"),
            ("small_curves", "Small Curves 清理小曲线", False, "移除过短或退化的曲线"),
            ("dup_curves", "Duplicate Curves 去重", False, "删除重复曲线"),
            ("fit_curves", "Fit Curves 拟合曲线", False, "把偏差曲线重新拟合到面上"),
        ],
    },
    {
        "key": "nonmanifold", "category": "A", "name": "非流形边/点", "model": "非流形边/点识别模型",
        "ver": "v1.1", "acc": 91.3, "f1": 0.877, "samples": 860,
        "impact": "内外判断混乱，可能产生畸形单元",
        "methods": [
            ("shrink_bypass", "Shrink Wrap 自动绕过", True, "重建外壳时绕过非流形边/点"),
            ("extra_clean", "Extra Edges 清理未定义边", False, "清理不定义形状的边"),
            ("delete_faces", "手动删除多余面片", False, "删除引起非流形的多余面片"),
        ],
    },
    {
        "key": "badface", "category": "A", "name": "损坏面/渲染异常面", "model": "损坏面识别模型",
        "ver": "v1.1", "acc": 93.1, "f1": 0.902, "samples": 1040,
        "impact": "编辑或网格化时报错",
        "methods": [
            ("rebuild", "Shrink Wrap 重建外壳", True, "忽略损坏面，重新生成可网格化外壳"),
            ("badface_detect", "Bad Faces 检测", False, "定位损坏面并评估能否修复"),
            ("missing_refill", "Missing Faces 重填", False, "删除坏面后用补面重新填充"),
        ],
    },
    {
        "key": "tangent", "category": "B", "name": "近似相切/角度偏差面", "model": "相切/角度偏差识别模型",
        "ver": "v1.0", "acc": 89.7, "f1": 0.853, "samples": 610,
        "impact": "交界处网格过度加密",
        "methods": [
            ("ignore", "忽略", True, "网格可接受时不做额外处理"),
            ("tangency", "Tangency 校正相切", False, "校正近似相切面"),
            ("straighten", "Straighten 校正角度偏差", False, "拉直角度偏差面"),
        ],
    },
    {
        "key": "curvegap", "category": "A", "name": "曲线间隙/微小曲线", "model": "曲线间隙/微小曲线识别模型",
        "ver": "v1.0", "acc": 87.5, "f1": 0.835, "samples": 540,
        "impact": "干扰基于曲线的面操作",
        "methods": [
            ("ignore", "忽略（仅影响面操作）", True, "不影响主体网格时暂不处理"),
            ("gaps_curve", "Gaps 补曲线间隙", False, "连接断开的曲线间隙"),
            ("small_curves", "Small Curves 移除微小曲线", False, "移除过短的微小曲线"),
            ("dup_curves", "Duplicate Curves 去重", False, "删除重复曲线"),
        ],
    },
    {
        "key": "inexact", "category": "C", "name": "不精确边/松散控制点", "model": "不精确边/控制点识别模型",
        "ver": "v1.0", "acc": 85.9, "f1": 0.816, "samples": 470,
        "impact": "网格贴合度差、后续修改困难",
        "methods": [
            ("rebuild", "Shrink Wrap 重新生成表面", True, "重建表面，规避不精确边"),
            ("inexact_edges", "Inexact Edges 修复不精确边", False, "修正偏差边"),
            ("relax", "Relax 减少控制点", False, "松弛并精简松散控制点"),
        ],
    },
    {
        "key": "leak", "category": "A", "name": "泄漏口（已知/潜在）", "model": "泄漏口识别模型",
        "ver": "v1.2", "acc": 92.0, "f1": 0.884, "samples": 780,
        "impact": "材料点漏出，体网格无法生成",
        "methods": [
            ("leak_threshold", "Define Leakage Threshold 泄漏阈值封堵", True, "按最大泄漏尺寸自动识别并封闭"),
            ("gaps_seal", "Gaps 定位并修补缝隙", False, "定位泄漏缝隙并逐条修补"),
        ],
    },
]

BY_KEY = {t["key"]: t for t in TYPES}
BY_NAME = {t["name"]: t for t in TYPES}

# 回环时新增的缺陷（原型 v3.13.3：不通过 → 轮次 +1 → 回识别 → 新增一处缺陷）
LOOP_FINDINGS = {2: "leak", 3: "tangent", 4: "overlap"}


def type_of(token: str) -> dict:
    """按 key / 中文名 / 模型名 / 旧版中文名 容错匹配。"""
    if token in BY_KEY:
        return BY_KEY[token]
    if token in BY_NAME:
        return BY_NAME[token]
    for t in TYPES:
        if token == t["model"]:
            return t
    legacy = {"破面": "badface", "重复面": "overlap", "狭长面": "redun", "自由边": "leak",
              "缝隙": "hole", "碎面": "redun", "自相交": "overlap", "法向错误": "badface",
              "尖角": "tangent", "重叠体": "overlap", "拓扑错误": "nonmanifold"}
    if token in legacy:
        return BY_KEY[legacy[token]]
    return TYPES[0]


# v3.48：缺陷分类 taxonomy 单一权威源。
# 原先 CATEGORY_NAMES 在本模块与 defect_store 各定义一份，分组全名/kind/color/sort 又在
# defect_store._DEFAULT_GROUPS 与 defect_definitions.GROUPS 各写一份，改名易多处漏改。
# 现收敛到此处唯一一份：GROUPS 存全名 + kind + color + sort；CATEGORY_NAMES 为短名
# （去括号后缀，A-C 同全名），供类型 category_name / 定义 group_name 使用。
# defect_store / defect_definitions 导入派生，不再各写一份。
GROUPS: list[dict] = [
    {"code": "A", "name": "水密性缺陷", "kind": "defect", "color": "#3b82f6", "sort": 0},
    {"code": "B", "name": "干涉缺陷", "kind": "defect", "color": "#f59e0b", "sort": 1},
    {"code": "C", "name": "尺度缺陷", "kind": "defect", "color": "#ef4444", "sort": 2},
    {"code": "D", "name": "保留型特征（物理重要）", "kind": "feature", "color": "#10b981", "sort": 3},
    {"code": "E", "name": "简化型特征（物理无关）", "kind": "feature", "color": "#8b5cf6", "sort": 4},
]
CATEGORY_NAMES = {g["code"]: g["name"].split("（")[0] for g in GROUPS}


def catalog() -> list[dict]:
    """输出前端可直接渲染的目录（含默认方法标记与分类）。
    v3.25：优先从 DB 读取（可编辑），DB 空时 fallback 到 Python 常量。"""
    try:
        from . import defect_store
        return defect_store.list_types()
    except Exception:
        pass
    out = []
    for t in TYPES:
        out.append({
            "key": t["key"], "category": t.get("category", ""),
            "category_name": CATEGORY_NAMES.get(t.get("category", ""), ""),
            "name": t["name"], "model": t["model"], "ver": t["ver"],
            "acc": t["acc"], "f1": t["f1"], "samples": t["samples"], "impact": t["impact"],
            "methods": [{"key": m[0], "name": m[1], "default": m[2], "desc": m[3]} for m in t["methods"]],
            "defaults": [m[1] for m in t["methods"] if m[2]],
        })
    return out


def default_plan(keys: list[str]) -> dict:
    """给定缺陷类型 key 列表，返回默认方法组合（每类取全部默认项）。"""
    plan = {}
    for k in keys:
        t = BY_KEY.get(k)
        if t:
            plan[k] = [m[1] for m in t["methods"] if m[2]]
    return plan


def method_count() -> dict:
    """v3.48：与 catalog() 同源（DB 优先，空则 fallback 静态 TYPES），避免 /defect/methods
    的 items（DB 可编辑）与 counts（原静态 TYPES）在编辑后发散。默认态 DB==TYPES，计数不变。"""
    items = catalog()
    total = sum(len(t["methods"]) for t in items)
    defaults = sum(1 for t in items for m in t["methods"] if m["default"])
    uniq = len({m["name"] for t in items for m in t["methods"]})
    return {"types": len(items), "methods": total, "defaults": defaults, "unique_methods": uniq}
