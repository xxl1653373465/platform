from __future__ import annotations

STAGES = [
    {"key": "import", "seq": 1, "name": "CAD 导入", "agent": "CADAgent",
     "tools": ["ImportCADFile"], "gate": "ImportCADFile 明确成功；单位 mm 直用"},
    {"key": "watertight", "seq": 2, "name": "水密与自由边", "agent": "WatertightAgent",
     "tools": ["GetDealWatertightTolenrance", "DealWatertight"], "gate": "free_edge_count=0"},
    {"key": "segment", "seq": 3, "name": "自动分部件", "agent": "SegmentAgent",
     "tools": ["ClassifyMissile", "GetAllSpitAssemblyGroupProperty"], "gate": "nose/fuselage/tail/wing* 分组存在"},
    {"key": "surface", "seq": 4, "name": "表面网格", "agent": "SurfaceMeshAgent",
     "tools": ["GetMissileDimensions", "MissileSurfMeshGenerate"], "gate": "生成成功、最小角>10°"},
    {"key": "aniso", "seq": 5, "name": "各向异性", "agent": "AnisoAgent",
     "tools": ["MissileBodyAnisoProcessBodyAnisotropy", "MissileWingAnisoProcessWingAnisotropy"], "gate": "status=success 2/2"},
    {"key": "volume", "seq": 6, "name": "体网格/外场", "agent": "SurfaceMeshAgent",
     "tools": ["CreateMissileFarFieldBlock"], "gate": "status=success"},
    {"key": "space", "seq": 7, "name": "空间网格", "agent": "AnisoAgent",
     "tools": ["UGUGSp"], "gate": "返回成功、参数 60/1.2/1.0"},
    {"key": "quality", "seq": 8, "name": "质量与 CGNS 导出", "agent": "QualityAgent",
     "tools": ["SetupBorderConditionsFromSplitAssembly", "ExamineDomain", "ExportGrid"], "gate": "8 项质量闸门全过"},
]

STAGE_KEYS = [s["key"] for s in STAGES]


def stage(key: str) -> dict:
    for s in STAGES:
        if s["key"] == key:
            return s
    return {}


def stage_index(key: str) -> int:
    return STAGE_KEYS.index(key) + 1 if key in STAGE_KEYS else 0
