"""02A 脏几何 · 航空航天流体「几何缺陷与特征定义分类」权威目录。

数据来源：用户提供的《几何缺陷与特征定义分类（航空航天流体）.xlsx》
          工作表 `01_航空流体_缺陷特征`，18 条有效记录（第 2–19 行）。

v3.25 用户口径：「你看着把缺陷类别和名称加进去嘛，还有对应的处理方法。缺陷也要分类。」
本目录保留完整字段：
  1. name       缺陷/特征名称（中文）
  2. group      分组（A 水密性 / B 干涉 / C 尺度 / D 保留型 / E 简化型）
  3. definition 定义（一句话）
  4. criteria   判据（参数等级）
  5. cause      产生原因
  6. impact     对网格/求解的影响机理
  7. family     处理技术族
  8. tools      代表工具 / 命令
  9. maps_to    对应到平台 defect_catalog 的哪一类缺陷（决定「平台能不能识别」）

「能不能识别」的口径必须诚实：
  - maps_to 非空 → 平台已有该缺陷类型的识别与处理方法（covered=True）
  - maps_to 为空 → 平台尚未接入（covered=False），页面标「待接入」
  D 组（前缘/后缘、进气道唇口）属于必须保留的物理特征，不是缺陷。
"""
from __future__ import annotations

# v3.48：分组 taxonomy 单一权威源在 defect_catalog.GROUPS，本模块导入派生（不再各写一份）。
from .defect_catalog import GROUPS as _CAT_GROUPS

# (key, 分组code, 名称, 定义, 判据, 产生原因, 影响机理, 处理技术族, 代表工具/命令, 映射key)
_ROWS: list[tuple] = [
    # ---- A 水密性缺陷（6）----
    ("tol_gap", "A", "容差不贴合缝隙",
     "本应重合的两条面边界在空间上分离；两侧面拓扑互不连通，但边界走向平行或近似平行。",
     "缝隙宽度满足 τ_cad < d < h。τ_cad 为 CAD 建模或转换公差，h 为模型包围盒对角线长度的千分之一",
     "数据兼容（公差标准不一致）；CAD 原罪（布尔近似、剪裁误差）",
     "缝两侧表面网格独立生成、各自留下自由边；体网格穿缝进入实体内部，或包面沿缝泄漏、把缝夹成薄腔，导致网格量激增或流体域不封闭。",
     "虚几何缝合",
     "CADfix: Stitch/Sew；SpaceClaim: Stitch；STAR-CCM+: Stitch Free Edges；ANSA: Fix>Stitch；HyperMesh: edge replace",
     "hole"),
    ("misalign_gap", "A", "结构错位缝隙",
     "装配或建模使两个本应贴合的面整体错开，错位同时含法向分离与切向滑移，沿缝分布不均。",
     "缝隙宽度满足 d > h。τ_cad 为 CAD 建模或转换公差，h 为模型包围盒对角线长度的千分之一",
     "装配约束缺失、零件定位错；数据兼容（装配关系传输丢失）",
     "投影对齐后仍残留曲率台阶，边界层网格在台阶处尺寸跳变，影响壁面切应力与分离点预测。",
     "虚几何缝合",
     "SpaceClaim: Align；CADfix: Geometry>Align；ANSA",
     "hole"),
    ("tear_slit", "A", "撕裂裂隙（狭缝）",
     "面被压扁成近似零宽的裂缝，两侧面视觉贴合但拓扑未连通；或曲面局部翻折形成夹层。",
     "缝隙宽度满足 d < τ_cad。τ_cad 为 CAD 建模或转换公差",
     "布尔失败、面压印；数据兼容；NURBS裁剪",
     "表面网格出现零面积或折叠单元，体网格必失败；包面会把裂缝判成薄壁而放大网格量。",
     "虚几何缝合/局部重建",
     "CADfix；ANSA: Fix>Collapse；SpaceClaim",
     "overlap"),
    ("micro_hole", "A", "微孔",
     "面上存在边界环围合但无面的区域。",
     "面邻接数量=1",
     "布尔失败；数据兼容（丢面）",
     "自由边导致体网格泄漏；若靠包面兜底，小孔被填平会改变局部外形与压力分布。",
     "局部补面/包面兜底",
     "SpaceClaim: Fill；CADfix: Close；STAR-CCM+: Fill Holes；ANSA: Fix>Hole",
     "hole"),
    ("missing_face", "A", "缺面",
     "整张面缺失，缺口边界由相邻面边界构成并闭合。",
     "面邻接数量>1",
     "数据兼容（STEP/IGES 丢面）；上游设计删面",
     "局部外形严重缺失，网格无法逼近真实外形；包面把凹陷填平，阻力与压力分布失真。",
     "局部补面/包面",
     "CADfix；SpaceClaim；Geomagic Design X",
     "hole"),
    ("unsplit_edge", "A", "未分割边（T 型连接）",
     "一个面的边落在另一面内部或沿其边界延伸，但未在对面上被分割，两侧网格节点无法对应。",
     "边到面的距离沿边 < τ_cad，但两面无共享拓扑；交点参数未成为顶点。",
     "多体建模、patch 拼接、布尔操作",
     "非协调界面，体网格不识别为同一界面，生成内部面或隐性缝隙；边界层在此中断。",
     "虚几何缝合",
     "CADfix: Imprint；ANSA；SpaceClaim",
     "nonmanifold"),
    # ---- B 干涉缺陷（6）----
    ("full_pierce", "B", "完全穿透",
     "两个实体的面互相穿过，交线闭合且完整包围被穿透区域。",
     "交线闭合；穿透深度 δ > 交线到被穿透面边界的最大距离",
     "装配干涉、零件位置错；CAE 匹配（多体未合并）",
     "CFD 中形成虚假内壁与封闭空腔，湿表面不唯一；交线附近体网格质量恶化。",
     "虚几何/包面/网格容错",
     "SpaceClaim: Combine；CADfix；STAR-CCM+: pierced faces",
     "overlap"),
    ("cross_pierce", "B", "跨面穿透",
     "穿透交线跨越多个面边界，由若干段组成并经过中间顶点。",
     "交线跨越面数 n_f ≥ 2",
     "装配干涉；数据兼容（面过度分割使穿透关系复杂化）",
     "交线穿过面边界，单面局部修补会留下残段，形成残余自由边。",
     "包面/虚几何",
     "SpaceClaim: Combine；CADfix；ANSA",
     "overlap"),
    ("partial_fit", "B", "部分贴合",
     "两面大部分贴合但局部未吻合，未贴合部分最远距离显著小于网格尺度。",
     "穿透深度 δ > 交线到被穿透面边界的最大距离，但未贴合部分最远距离 d_max > 穿透深度 δ",
     "建模精度、装配偏差",
     "贴合区与未贴合区交界产生零厚度薄片，体网格生成零体积单元。",
     "虚几何",
     "SpaceClaim；CADfix；STAR-CCM+",
     "tangent"),
    ("surface_sep", "B", "曲面分离",
     "两面接近但未相交，间距落在 CAD 公差与网格尺度之间的中间带。",
     "穿透深度 δ < 交线到被穿透面边界的最大距离",
     "CAE 匹配（本应贴合但留缝）",
     "该带最易被包面误合并：真实流道被堵死，或本应封闭的腔体被打开。",
     "包面/虚几何",
     "STAR-CCM+: Wrapper 泄漏控制；CADfix；ANSA",
     "leak"),
    ("full_cover", "B", "完全覆盖",
     "一面完全覆盖另一面，重叠面积接近 100%，两面间距小于公差。",
     "重叠面积比 r > 99%；平均间距 d̄ < τ_cad",
     "重复建面、装配贴合",
     "重复面导致表面网格重叠、法向冲突，体网格出现零厚度夹层。",
     "虚几何",
     "CADfix: Remove Duplicate；SpaceClaim",
     "overlap"),
    ("partial_cover", "B", "部分覆盖",
     "一面只覆盖另一面的局部区域，两面间距大于公差。",
     "重叠面积比 r < 70%；平均间距 d̄ > τ_cad",
     "重复建面、装配贴合",
     "重复面导致表面网格重叠、法向冲突，体网格出现零厚度夹层。",
     "虚几何",
     "CADfix: Remove Duplicate；SpaceClaim",
     "overlap"),
    # ---- C 尺度缺陷（3）----
    ("short_edge", "C", "短边",
     "Edge 长度远小于目标网格尺度，强制网格在此生成极小单元。",
     "l/h < 0.1；并判断是否位于特征边界上（决定能否塌缩）。l 为边长度，h 为目标网格尺寸",
     "布尔操作；数据兼容",
     "单元尺寸被单点污染并沿推进波前外扩，整片区域单元数激增；边界层首层高度失控。",
     "虚几何/网格层",
     "SpaceClaim；CADfix: Short Edge；ANSA: Fix>Short edge；HyperMesh",
     "redun"),
    ("tiny_face", "C", "微小面",
     "面积远小于周围曲面平均面积的面。",
     "A/∆A < 0.01。A 为当前面面积，∆A 是周围曲面的平均面积",
     "数据兼容（碎片）",
     "网格数量级增长、局部质量差，是前处理耗时的主要来源之一。",
     "特征抑制/碎面合并",
     "CADfix；SpaceClaim；ANSA",
     "redun"),
    ("face_fragments", "C", "碎片面群",
     "同一平滑区域被大量切向边分割为多个小面（圆角碎片、气动面 patch 拼接），切向边并不表达真实几何折线。",
     "相邻面法向夹角 > 150°；A/∆A < 0.01；最小宽度 w/h < 0.1。h 为目标网格尺寸",
     "CAD数据转换、CATIA 曲面 patch 拼接机制",
     "面网格被迫在碎片边界布点，单元尺寸不可控；边界层无法跨越碎片边界，是航空外形清理最大耗时项。",
     "虚拓扑/碎面合并",
     "ANSA: Topo；HyperMesh: virtual topology；CADfix；STAR-CCM+ 合并",
     "redun"),
    # ---- D 保留型特征（2）：物理重要，必须保留，不是缺陷 ----
    ("lead_trail_edge", "D", "前缘/后缘",
     "机翼、尾翼、短舱唇口处曲率极大或为尖边的边界，是边界层起始、激波与分离的敏感位置。",
     "边界处曲率半径 ρ/h < 0.05；或二面角接近 0（尖后缘）；沿展向连续长度",
     "设计意图（气动外形）",
     "若被简化或圆化，前缘吸力峰与激波位置直接偏移，升阻特性失真。",
     "特征保留（尺寸场）",
     "Pointwise 尺寸场；ICEM；ANSA",
     ""),
    ("inlet_lip", "D", "进气道唇口/尾喷口",
     "进气道前缘唇口与喷口出口，是内外流耦合边界，通常为锐边或小半径圆角。",
     "唇口半径 ρ；开口面积 A；内外流道夹角",
     "设计意图",
     "包面会封死进气道入口，整条内流道消失；唇口圆化会改变溢流与唇口分离。",
     "特征保留",
     "Pointwise；ICEM；STAR-CCM+",
     ""),
    # ---- E 简化型特征（1）：物理无关，可抑制 ----
    ("nameplate", "E", "铭牌/刻字/标识",
     "表面上的文字、标识、铭牌凹槽。",
     "特征深度/高度 < 0.02h，h 为目标网格尺寸",
     "设计意图（标识）",
     "纯粹制造网格碎片与短边，对流动无实质影响。",
     "特征抑制",
     "CADfix；SpaceClaim",
     "redun"),
]

# v3.48：由 defect_catalog.GROUPS 单一权威源派生（本模块只需 code/name/kind）。
GROUPS: list[dict] = [{"code": g["code"], "name": g["name"], "kind": g["kind"]} for g in _CAT_GROUPS]
GROUP_BY_CODE = {g["code"]: g for g in GROUPS}


def items() -> list[dict]:
    """展开成前端可直接渲染的列表；methods 从 defect_catalog 真实取，不另立方法表。
    v3.25：优先从 DB 读取（可编辑），DB 空时 fallback 到 Python 常量。"""
    try:
        from . import defect_store
        return defect_store.list_definitions()
    except Exception:
        pass
    from . import defect_catalog as dc

    out: list[dict] = []
    for key, grp, name, definition, criteria, cause, impact, family, tools, maps in _ROWS:
        g = GROUP_BY_CODE[grp]
        t = dc.BY_KEY.get(maps) if maps else None
        out.append({
            "key": key,
            "group": grp,
            "group_name": g["name"],
            "kind": g["kind"],                 # defect / feature
            "name": name,
            "definition": definition,          # 一句话定义
            "criteria": criteria,              # 判据（参数等级）
            "cause": cause,                    # 产生原因
            "impact": impact,                  # 对网格/求解的影响机理
            "family": family,                  # 处理技术族
            "tools": [x.strip() for x in tools.replace("；", ";").split(";") if x.strip()],
            "tools_text": tools,
            "maps_to": maps,                   # 平台缺陷类型 key，空 = 未接入
            "covered": bool(t),                # 平台是否已能识别 + 有处理方法
            "platform_type": t["name"] if t else "",
            "platform_model": t["model"] if t else "",
            # 平台侧真实可用的处理方法（默认项带 default=True），来源 defect_catalog
            "methods": ([{"key": m[0], "name": m[1], "default": m[2], "desc": m[3]} for m in t["methods"]]
                        if t else []),
        })
    return out


def summary() -> dict:
    its = items()
    return {
        "total": len(its),
        "covered": sum(1 for x in its if x["covered"]),
        "pending": sum(1 for x in its if not x["covered"]),
        "defects": sum(1 for x in its if x["kind"] == "defect"),
        "features": sum(1 for x in its if x["kind"] == "feature"),
        "families": len({x["family"] for x in its}),
        "groups": [{"code": g["code"], "name": g["name"], "kind": g["kind"],
                    "count": sum(1 for x in its if x["group"] == g["code"]),
                    "covered": sum(1 for x in its if x["group"] == g["code"] and x["covered"])}
                   for g in GROUPS],
    }


SOURCE = "几何缺陷与特征定义分类（航空航天流体）· 01_航空流体_缺陷特征"
