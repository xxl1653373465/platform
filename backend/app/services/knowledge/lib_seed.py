"""知识库「库列表 + 分类」与交互原型对齐（需求 #36）。

为什么单独一个文件
------------------
用户反馈：「工程里的知识库分类和原型里不一样，知识库也不一样」。
根因有两条：
  1. 平台只 seed 了 2 个库（lib-mesh / lib-tools），原型有 10 个业务库；
  2. 平台的 knowledge_library.domain 一直是空的，导致「按应用领域筛选」
     和图谱的领域过滤都失效 —— 看起来就像「分类不一样」。

本模块只做两件事，且都是**幂等补空**，绝不覆盖用户改过的数据：
  A. 按原型补齐 10 个业务库（已存在的库只补 domain 等空字段，不改名字/描述）；
  B. 给库和条目挂上统一分类（taxonomy_link），让 05 分类体系页、
     06 记忆、07 工具与服务看到的是同一套章节。

解耦约定
--------
- 不改任何检索 / 入库 / 审批逻辑，只写 knowledge_library、knowledge_entry
  与分类关联表。
- 全部包在调用方的 try 里：本模块失败不影响平台启动。
- 删除本文件或不调用它，平台其余功能完全不受影响。
"""
from __future__ import annotations


from ...core.db import now
from ...repo import facet_repo, knowledge_repo, taxonomy_repo

# 原型 assets/core.js → knowledge.libraries 的 10 个库。
# 字段：(library_id, 名称, 描述, scope, 颜色, 模式, 应用领域标签 code, 文件夹)
# 领域用统一分类的 domain 维度 code（导弹/飞机/通用…），不再自造一套领域名。
PROTO_LIBS = [
    ("kb-model", "型号知识库", "型号、总体参数、相似算例", "全平台", "#1f5fbf", "vector", "missile", ""),
    ("kb-part", "部件知识库", "弹头/弹身/弹翼/尾段与内腔", "全平台", "#0d7d84", "vector", "missile", ""),
    ("kb-fault", "故障案例库", "水密、网格、各向异性、导出失败", "项目", "#c0392b", "vector", "missile", ""),
    ("kb-tool", "工具参数库", "工具 Schema、参数默认值与来源", "团队", "#6b3fa0", "vector", "general", ""),
    ("kb-general", "通用规范库", "单位、命名、评审与安全", "全平台", "#5b6b7f", "vector", "general", ""),
    ("kb-personal", "我的速查", "个人常用命令与检查清单", "个人", "#b4690e", "vector", "general", ""),
    ("kb-grid-manual", "网格工具手册", "ImportCADFile / DealWatertight / UGUGSp 参数与示例",
     "团队", "#6b3fa0", "vector", "general", ""),
    ("kb-missile-spec", "导弹型号规范", "导弹全流程阶段口径与闸门判据", "项目", "#1f5fbf", "vector", "missile", ""),
    ("kb-aircraft", "飞机气动资料库", "机翼/尾翼/进气道各向异性与附面层控制", "团队", "#0d7d84", "vector", "aircraft", ""),
    ("kb-direct-engine", "导弹发动机资料库", "喷管型面、燃烧室与热防护资料；服务器共享盘直读",
     "项目", "#b4690e", "direct", "missile", r"\\cfd-fs01\knowledge\missile-engine"),
]

# 历史库 → 原型库的对应关系：老 id 保留（大量代码按 lib-mesh 寻址），
# 只把名称/描述/领域对齐到原型口径，避免「同一份知识两个名字」。
LEGACY_RENAME = {
    "lib-mesh": ("导弹气动网格库", "导弹 Ma6 全流程参数、水密与质量闸门经验", "missile"),
    "lib-tools": ("GridStar 工具参数库", "MCP 工具默认参数、返回口径与失败排查", "general"),
}

# 原型 assets/core.js → knowledge.entries 的示例条目（补齐原型有、平台缺的部分）。
# (entry_id, library_id, 标题, 摘要, 标签, 领域 code, 型号, 部件, scope)
PROTO_ENTRIES = [
    ("e-model-ref", "kb-model", "Ma6 基准模型与参考量",
     "弹径 160 mm、参考长度 160 mm；MAC 与特征长度以 GetMissileDimensions 返回值为准，禁止按旧版估算。",
     "Ma6,参考长度", "missile", "导弹 Ma6", "全机", "全平台"),
    ("e-part-wing", "kb-part", "弹翼-弹身连接区的网格处理",
     "连接区先做局部加密，再检查最小角；不要等到体网格阶段才补。",
     "弹翼,局部加密", "missile", "导弹 Ma6", "弹翼", "全平台"),
    ("e-fault-minangle", "kb-fault", "网格最小角偏低的三步处理",
     "先定位面组 → 局部加密 → 重跑 ExamineDomain；仍失败则降网格尺度。",
     "网格,最小角,返工", "missile", "GridStar", "表面网格", "项目"),
    ("e-fault-aniso4", "kb-fault", "各向异性四类必须齐全",
     "机翼 → 吊舱 → 尾翼 → 其余面顺序固定；每类前置分组存在即必做，不得只做机翼一类。",
     "各向异性,顺序", "missile", "导弹 Ma6", "弹身/弹翼", "项目"),
    ("e-tool-tol", "kb-tool", "水密公差 0.004 的适用场景",
     "首次公差失败后 ×5 重试，最多 2 次；契约必须写 tolerance_source。",
     "DealWatertight,公差", "general", "GridStar", "水密", "团队"),
    ("e-tool-cgns", "kb-tool", "CGNS 导出前检查清单",
     "自由边 0、面网格最小角 >10°、体网格最大角 ≤178°、首次边界铺底 property=-10。",
     "ExportCGNS,检查", "general", "GridStar", "导出", "团队"),
    ("e-gen-report", "kb-general", "网格质量报告模板",
     "阶段、参数、产物、闸门四项齐全；图注必须带单位，CGNS 文件名默认取模型名。",
     "报告,评审", "general", "全平台", "报告", "全平台"),
    ("e-personal-cmd", "kb-personal", "我常用的网格检查命令",
     "gridstar quality --mesh mesh.vN.cgns --min-angle 10 --json",
     "命令,速查", "general", "全平台", "检查清单", "个人"),
    ("e-manual-ugugsp", "kb-grid-manual", "UGUGSp 附面层默认值",
     "y+ = 1、Re = 1.5e7、增长率 1.2、层数 60、扩散因子 0.8、四面体单元。",
     "UGUGSp,附面层", "general", "GridStar", "空间网格", "团队"),
    ("e-spec-aniso2", "kb-missile-spec", "导弹各向异性两个入口",
     "先 MissileBodyAnisoProcessBodyAnisotropy（弹身），后 MissileWingAnisoProcessWingAnisotropy（弹翼）；顺序不可颠倒。",
     "导弹,各向异性", "missile", "导弹 Ma6", "弹身/弹翼", "项目"),
    ("e-air-wing", "kb-aircraft", "飞机机翼各向异性与附面层控制",
     "机翼前缘沿弦向加密、展向放粗；y+ ≈ 1，首层厚度按巡航 Re 估算，机翼-机身连接区单独做局部加密。",
     "飞机,机翼,各向异性", "aircraft", "飞机巡航构型", "机翼/尾翼", "团队"),
    ("e-engine-nozzle", "kb-direct-engine", "导弹发动机喷管型面与网格要求",
     "收敛段保持 2 mm 面网格、扩张段沿流向渐变到 6 mm；不做嵌入，由大模型直读服务器共享目录中的 PDF 与 Markdown。",
     "发动机,喷管,直读", "missile", "导弹发动机", "喷管/燃烧室", "项目"),
]

# 库 → 统一分类（跨模块共用的章节）。domain 用上面的 code，
# 其余维度按库的用途给一个合理的默认归类，用户可在界面上随时改。
LIB_TAGS = {
    "kb-model": ["domain:missile", "discipline:aero", "nature:reference"],
    "kb-part": ["domain:missile", "discipline:geometry", "nature:method"],
    "kb-fault": ["domain:missile", "discipline:mesh", "nature:failure"],
    "kb-tool": ["domain:general", "discipline:mesh", "nature:param"],
    "kb-general": ["domain:general", "nature:reference"],
    "kb-personal": ["domain:general", "nature:method"],
    "kb-grid-manual": ["domain:general", "discipline:mesh", "nature:reference"],
    "kb-missile-spec": ["domain:missile", "discipline:mesh", "nature:gate"],
    "kb-aircraft": ["domain:aircraft", "discipline:aero", "nature:method"],
    "kb-direct-engine": ["domain:missile", "discipline:thermal", "nature:reference"],
    "lib-mesh": ["domain:missile", "discipline:mesh", "nature:param"],
    "lib-tools": ["domain:general", "discipline:mesh", "nature:param"],
}


def _domain_name(code: str) -> str:
    r = facet_repo.get_tag(f"domain:{code}")
    return (r or {}).get("name") or code


def ensure_proto_libraries() -> dict:
    """幂等补齐原型库与分类。返回统计，便于启动日志与冒烟测试断言。"""
    ts = now()
    added_libs = 0
    filled_domain = 0

    # 1) 老库：只补空领域 + 对齐名称（名称已是用户自定义的就不动）
    for lid, (_name, _desc, code) in LEGACY_RENAME.items():
        row = knowledge_repo.get_library(lid)
        if not row:
            continue
        if not (row.get("domain") or "").strip():
            knowledge_repo.fill_library_domain(lid, _domain_name(code))
            filled_domain += 1

    # 2) 原型 10 库：不存在则建；存在只补空 domain / folder，不覆盖用户改动
    for lid, name, desc, scope, color, mode, code, folder in PROTO_LIBS:
        row = knowledge_repo.get_library(lid)
        if not row:
            knowledge_repo.seed_library(lid, name, desc, scope, ts, color, mode, folder,
                                        "李工", _domain_name(code), "local-bge")
            added_libs += 1
        elif not (row.get("domain") or "").strip():
            knowledge_repo.fill_library_domain(lid, _domain_name(code))
            filled_domain += 1

    # 3) 原型示例条目：缺的补上（只补，不改已有条目）
    added_entries = 0
    for eid, lid, title, summary, tags, code, model, part, scope in PROTO_ENTRIES:
        if knowledge_repo.entry_exists(eid):
            continue
        if not knowledge_repo.library_exists(lid):
            continue
        knowledge_repo.seed_entry(eid, lid, title, summary, tags, "原型对齐种子", scope,
                                  "李工", "气动组", "", _domain_name(code), model, part, ts)
        added_entries += 1

    # 4) 文档/向量计数按真实条目数与真实分块数回填（不再伪造 docs*3 锁死无向量库切换 embed_model）
    for r in knowledge_repo.library_id_mode_rows():
        docs = knowledge_repo.count_entries(r["library_id"])
        chunks = knowledge_repo.count_chunks(r["library_id"])
        vec = 0 if r.get("mode") == "direct" else chunks
        knowledge_repo.backfill_library_counts(r["library_id"], docs, vec)

    # 5) 统一分类：库挂共用章节。
    #    补挂粒度是「维度」而不是「整个库」：库已有 discipline/nature 关联但
    #    缺 domain 关联时（例如历史上被误清过），只把缺的 domain 章节补回去，
    #    不动用户手动调过的其它维度。add_tags 是增量追加，天然幂等。
    linked = 0
    try:
        from .. import taxonomy
        for lid, tids in LIB_TAGS.items():
            if not knowledge_repo.library_exists(lid):
                continue
            existing = {r["tag_id"] for r in taxonomy_repo.link_tag_ids("kb_library", lid)}
            existing_facets = {t.split(":", 1)[0] for t in existing}
            # 只补「整个维度都缺关联」的章节；该维度已有任何章节（用户改过）就不动
            missing = [t for t in tids
                       if t.split(":", 1)[0] not in existing_facets
                       and facet_repo.tag_exists(t)]
            if missing:
                taxonomy.add_tags("kb_library", lid, missing, origin="seed")
                linked += 1
        # 条目：没有分面标签的按规则自动归类（纯规则、离线、可解释）
        from . import facets
        for e in knowledge_repo.entries_without_tags():
            sug = facets.suggest_tags(e.get("summary") or "", e.get("title") or "")
            if sug:
                taxonomy.add_tags("kb_entry", e["entry_id"], [s["tag_id"] for s in sug], origin="auto")
    except Exception:
        pass

    return {"added_libraries": added_libs, "filled_domain": filled_domain,
            "added_entries": added_entries, "libraries_linked": linked,
            "total_libraries": knowledge_repo.count_libraries()}
