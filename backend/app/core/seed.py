from __future__ import annotations
import json
from .db import execute, one, now

ROLES = [
    ("admin", "平台管理员", 1, 1, 1, 1, 1, "全平台"),
    ("expert", "领域专家", 1, 1, 1, 0, 1, "全平台"),
    ("engineer", "工程师", 0, 1, 1, 0, 1, "全平台/团队/项目/个人"),
    ("viewer", "只读访客", 0, 0, 0, 0, 1, "全平台"),
    ("external", "外部协作方", 0, 0, 0, 0, 0, "仅项目"),
]

USERS = [
    ("u-admin", "陈工", "admin", "平台组", "全平台", "北京", "陈"),
    ("u-expert", "李工", "expert", "气动组", "导弹 Ma6", "北京", "李"),
    ("u-eng1", "王工", "engineer", "网格组", "导弹 Ma6", "西安", "王"),
    ("u-eng2", "赵工", "engineer", "网格组", "飞机 F6", "西安", "赵"),
    ("u-viewer", "孙工", "viewer", "评审组", "全平台", "上海", "孙"),
    ("u-ext", "周工", "external", "外协单位", "导弹 Ma6", "成都", "周"),
]


def _exists(table: str, key_col: str, val) -> bool:
    return one(f"SELECT 1 FROM {table} WHERE {key_col}=?", (val,)) is not None


def seed_all() -> None:
    for r in ROLES:
        execute("INSERT OR IGNORE INTO role(role,label,approve,write,train,config,memory_read,scope) VALUES(?,?,?,?,?,?,?,?)", r)
    for u in USERS:
        execute("INSERT OR IGNORE INTO user(user_id,name,role,team,project,status,location,avatar,last_active_at) VALUES(?,?,?,?,?,'active',?,?,?)",
                (u[0], u[1], u[2], u[3], u[4], u[5], u[6], now()))
    execute("UPDATE user SET project='导弹 Ma6' WHERE user_id IN ('u-expert','u-eng1','u-ext')")
    execute("UPDATE user SET project='飞机 F6' WHERE user_id='u-eng2'")

    services = [
        ("geom", "CAD 几何处理", "GeometryCAD", "geometry", "", "not_implemented", 0),
        ("gridstar", "GridStar 网格", "GridStar 2026R1", "mesh", "http://127.0.0.1:1313", "stopped", 1),
        ("solver", "求解计算（规划）", "CFDSolver", "solver", "", "not_implemented", 0),
    ]
    for sid, name, sw, domain, ep, status, integ in services:
        execute("INSERT OR IGNORE INTO service(service_id,name,software,domain,endpoint,status,integrated,port,version) VALUES(?,?,?,?,?,?,?,?,?)",
                (sid, name, sw, domain, ep, status, integ, {"geom": 1314, "gridstar": 1313, "solver": 1315}[sid], "2026R1"))

    cats = [("c1", "型号与参考量", None), ("c2", "几何与部件", None), ("c3", "网格策略", None),
            ("c4", "各向异性与体网格", None), ("c5", "质量与导出", None), ("c6", "故障案例", None)]
    for c in cats:
        execute("INSERT OR IGNORE INTO knowledge_category(id,name,parent_id) VALUES(?,?,?)", c)

    libs = [
        ("lib-mesh", "导弹气动网格库", "导弹 Ma6 全流程参数、水密与质量闸门经验", "全平台", "#0d7d84", "vector"),
        ("lib-tools", "GridStar 工具参数库", "MCP 工具默认参数、返回口径与失败排查", "全平台", "#1f5fbf", "vector"),
    ]
    for lid, name, desc, scope, color, mode in libs:
        execute("INSERT OR IGNORE INTO knowledge_library(library_id,name,description,scope,color,mode,updated_at,owner) VALUES(?,?,?,?,?,?,?,?)",
                (lid, name, desc, scope, color, mode, now(), "李工"))

    entries = [
        ("e-water", "lib-mesh", "导弹水密处理：自由边必须清零", "DealWatertight 返回 result.free_edge_count 必须为 0；外层 status=success 不能作为放行依据。公差 ×5 重试，导弹流程最多 15 次；非半模线自由边未消除时转人工修复。", "水密,自由边,DealWatertight", "导弹 Ma6", "水密"),
        ("e-param", "lib-mesh", "空间网格默认参数", "首层 y+=1.0，空间层数 60，增长率 1.2，扩散系数 0.5/0.8/0.98，四面体单元；外场形状按导弹使用弓形。", "参数,空间网格,y+", "导弹 Ma6", "空间网格"),
        ("e-aniso", "lib-mesh", "各向异性顺序：先弹身后弹翼", "MissileBodyAnisoProcessBodyAnisotropy 必须先于 MissileWingAnisoProcessWingAnisotropy；两者均返回 status=success 即结束，不做返回后核验。", "各向异性,弹身,弹翼", "导弹 Ma6", "各向异性"),
        ("e-quality", "lib-mesh", "面网格最小角质量闸门", "ExamineDomain 的 MinmumAngle 必须 >10°；各向异性单元不计入。体网格最大角仅通用流程检查，导弹流程不调用 ExamineBlock。", "质量,最小角,闸门", "导弹 Ma6", "质量"),
        ("e-cad", "lib-tools", "ImportCADFile 单位与角度", "ImportCADFile 单位 mm 直用，禁止 ×1000；导入角度默认 10°；导入前先用 GetAllObjectByType 三层查询避免重复导入。", "CAD,导入,单位", "GridStar", "CAD 导入"),
        ("e-fail", "lib-tools", "WATERTIGHT_FREE_EDGE 排查", "自由边>0 时：检查半模线位置、公差是否按 ×5 递增、是否存在未缝合缝隙；重试从 watertight 阶段续跑，已完成阶段不重做。", "故障,WATERTIGHT_FREE_EDGE,重试", "GridStar", "水密"),
        ("e-seg", "lib-mesh", "导弹分部件子组命名", "后端只产出 nose/fuselage/tail 与 wingLeadingEdgeN/wingSideSurfaceN/wingTrailingEdgeN/wingTipN 子组，不存在 wing 主组；wingTipN 缺失表示三角翼。", "分部件,分组,导弹", "导弹 Ma6", "分部件"),
        ("e-cgns", "lib-tools", "CGNS 导出与质量报告", "CGNS 导出前必须 8 项质量闸门全过；产物写入 projects/<project_id>/03_mesh/vN/，同时生成 quality.json 与 mesh-report.md，并记录 sha256。", "CGNS,导出,产物", "GridStar", "导出"),
    ]
    for e in entries:
        execute("INSERT OR IGNORE INTO knowledge_entry(entry_id,library_id,title,summary,tags,source,scope,owner,team,project,domain,model,part,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e[0], e[1], e[2], e[3], e[4], "初始知识", "全平台", "李工", "气动组", e[5].replace(" Ma6", ""), e[5], e[5], e[6], now()))
    for lid in ("lib-mesh", "lib-tools"):
        docs = (one("SELECT COUNT(*) c FROM knowledge_entry WHERE library_id=?", (lid,)) or {"c": 0})["c"]
        execute("UPDATE knowledge_library SET docs=?,vectors=? WHERE library_id=?", (docs, docs * 3, lid))

    params = [
        ("mp-1", "target_size", "0.05", "全平台", "T-45217", 0.93, "导弹 Ma6", "弹身"),
        ("mp-2", "space_layers", "60", "全平台", "T-45217", 0.95, "导弹 Ma6", "空间网格"),
        ("mp-3", "growth_rate", "1.2", "项目", "T-45217", 0.9, "导弹 Ma6", "空间网格"),
        ("mp-4", "first_layer_yplus", "1.0", "项目", "T-45217", 0.88, "导弹 Ma6", "附面层"),
        ("mp-5", "import_angle", "10", "团队", "T-45190", 0.8, "导弹 Ma6", "CAD 导入"),
    ]
    for x in params:
        execute("INSERT OR IGNORE INTO memory_param(id,key,value,scope,source_task,confidence,status,updated_at,model,part,owner,team,project) VALUES(?,?,?,?,?,?,'published',?,?,?,?,?,?)",
                (x[0], x[1], x[2], x[3], x[4], x[5], now(), x[6], x[7], "王工", "网格组", "导弹 Ma6"))

    exps = [
        ("EX-1", "导弹 Ma6 加密一档结论", "弹身结合处用 0.8× 目标尺寸局部加密，弹翼后缘固定做各向异性。", "T-45217 质量闸门全过", "项目", 3),
        ("EX-2", "水密失败先查半模线", "自由边集中在半模线时可接受；其余位置必须修复后再进表面网格。", "T-45188 重试 3 次", "全平台", 5),
        ("EX-3", "分部件识别低置信度处理", "置信度 <0.6 的部件转人工标注，不直接用 ClassifyMissile 结果。", "02A/02 识别记录", "团队", 2),
    ]
    for e in exps:
        execute("INSERT OR IGNORE INTO memory_experience(id,title,statement,evidence,scope,status,frequency,updated_at,model,part,owner,team,project) VALUES(?,?,?,?,?,'published',?,?,'导弹 Ma6','分部件','李工','气动组','导弹 Ma6')",
                (e[0], e[1], e[2], e[3], e[4], e[5], now()))

    ledger = [
        ("T-45217", "质量闸门 8/8 通过", "加密一档对弹翼后缘有效", "target_size=0.05;space_layers=60", "mesh.v1.cgns;quality.json", "全平台", "导弹 Ma6"),
        ("T-45190", "水密重试 3 次后通过", "公差 ×5 策略有效", "import_angle=10", "quality.json", "团队", "导弹 Ma6"),
    ]
    for row in ledger:
        execute("INSERT OR IGNORE INTO memory_ledger(task_id,result,lesson,reusable_params,artifacts,updated_at,scope,project) VALUES(?,?,?,?,?,?,?,?)",
                (row[0], row[1], row[2], row[3], row[4], now(), row[5], row[6]))

    # 识别体系只有两个：缺陷识别（DF-*，11 类，含几何规则路 + AI 路）与部件识别（M-SEG-*，4 领域）。
    # M-SEG 是部件识别体系的「通用基线」（本地 numpy softmax 真跑训练用），不是独立识别点位。
    # 历史的 M-DIRTY（几何脏面）/ M-REFINE（加密区域）为早期文档臆造，已按用户口径移除。
    models = [
        ("M-SEG", "部件分割通用基线", "segmentation", "seg-v2.3", 0.94, 0.89, 3100),
    ]
    for m in models:
        execute("INSERT OR IGNORE INTO base_model(model_id,name,point,version,metric,baseline_score,train_samples,updated_at,enabled) VALUES(?,?,?,?,?,?,?,?,1)",
                (m[0], m[1], m[2], m[3], m[4], m[5], m[6], now()))
        execute("INSERT OR IGNORE INTO model_version(version,base_model,train_type,dataset_version,sample_count,corrected_count,baseline_version,acc,f1,trained_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,'active')",
                (m[3], m[0], "incremental", "v1.9", m[6], 120, "", m[4], m[5], now()))

    # 02A 脏几何：11 类专用识别模型登记进真实模型库（版本管理/增量训练接真库）。
    # 权重未提供 → enabled=0；精度/样本为登记口径，真实识别仍返回 MODEL_MISSING。
    from ..services import defect_catalog as dc
    for t in dc.TYPES:
        mid = "DF-" + t["key"]
        execute("""INSERT OR IGNORE INTO base_model(model_id,name,point,version,metric,baseline_score,train_samples,updated_at,enabled)
                   VALUES(?,?,?,?,?,?,?,?,0)""",
                (mid, t["model"], "defect", t["ver"], t["acc"] / 100, t["f1"], t["samples"], now()))
        # 版本历史：当前版 + 两个归档版（与原型 seedVersions 口径一致）
        parts = t["ver"].lstrip("v").split(".")
        mj, mn = int(parts[0]), int(parts[1])
        vers = [(t["ver"], t["acc"], t["f1"], t["samples"], "active", "2026-11-20T09:00:00+08:00")]
        for i in (1, 2):
            mn -= 1
            if mn < 0:
                mj -= 1; mn = 9
            vers.append((f"v{mj}.{mn}", round(t["acc"] - 0.7 * i - 0.5, 1), round(t["f1"] - 0.008 * i, 3),
                         max(120, t["samples"] - 140 * i), "history",
                         "2026-10-28T09:00:00+08:00" if i == 1 else "2026-10-05T09:00:00+08:00"))
        for v in vers:
            execute("""INSERT OR IGNORE INTO model_version(version,base_model,train_type,dataset_version,sample_count,
                       corrected_count,baseline_version,acc,f1,trained_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (f"{mid}:{v[0]}", mid, "incremental", "defect-v1", v[3], 0, "", v[1] / 100, v[2], v[5], v[4]))

    # 02 分部件：4 个领域分割模型登记进真实模型库（版本管理/增量训练接真库）。
    # 与 02A 同口径：model_version.version = "<model_id>:<短版本>"，base_model.version 存短版本。
    seg_models = [
        ("M-SEG-MS", "导弹分部件识别模型", "v2.1", 94.2, 0.912, 1820, 1),
        ("M-SEG-AIR", "飞机分部件识别模型", "v1.8", 93.5, 0.905, 1460, 1),
        ("M-SEG-AERO", "空天飞机分部件识别模型", "v1.4", 91.8, 0.884, 980, 1),
        ("M-SEG-ROCKET", "火箭分部件识别模型", "v1.2", 92.4, 0.891, 760, 1),
    ]
    for mid, name, ver, acc, f1, samples, en in seg_models:
        execute("""INSERT OR IGNORE INTO base_model(model_id,name,point,version,metric,baseline_score,train_samples,updated_at,enabled)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (mid, name, "segmentation", ver, acc / 100, f1, samples, now(), en))
        mj, mn = (int(x) for x in ver.lstrip("v").split("."))
        hist = [(ver, acc, f1, samples, "active", "2026-11-24T09:00:00+08:00")]
        for i in (1, 2):
            mn -= 1
            if mn < 0:
                mj -= 1; mn = 9
            hist.append((f"v{mj}.{mn}", round(acc - 0.6 * i, 1), round(f1 - 0.007 * i, 3),
                         max(100, samples - 60 * i), "history",
                         "2026-11-18T09:00:00+08:00" if i == 1 else "2026-11-11T09:00:00+08:00"))
        for v in hist:
            execute("""INSERT OR IGNORE INTO model_version(version,base_model,train_type,dataset_version,sample_count,
                       corrected_count,baseline_version,acc,f1,trained_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (f"{mid}:{v[0]}", mid, "incremental", "parts-v1", v[3], 0, "", v[1] / 100, v[2], v[5], v[4]))

    tools = [
        ("mesh.import", "CAD 导入", "mesh", "svc-gridstar", "ImportCADFile", "导入 IGES/STEP 并设置单位与角度"),
        ("mesh.watertight", "水密处理", "mesh", "svc-gridstar", "DealWatertight", "缝隙填充与自由边检查"),
        ("mesh.segment", "分部件识别", "mesh", "svc-gridstar", "ClassifyMissile", "导弹 AI 分部件"),
        ("mesh.surface", "表面网格", "mesh", "svc-gridstar", "MissileSurfMeshGenerate", "导弹表面网格生成"),
        ("mesh.aniso", "各向异性", "mesh", "svc-gridstar", "MissileBodyAnisoProcessBodyAnisotropy", "弹身/弹翼各向异性"),
        ("mesh.volume", "体网格与外场", "mesh", "svc-gridstar", "CreateMissileFarFieldBlock", "弓形外场与体块"),
        ("mesh.space", "空间网格", "mesh", "svc-gridstar", "UGUGSp", "附面层与空间网格"),
        ("mesh.quality", "质量检查", "mesh", "svc-gridstar", "ExamineDomain", "面网格最小角检查"),
        ("mesh.export", "CGNS 导出", "mesh", "svc-gridstar", "ExportGrid", "导出 CGNS 与质量报告"),
        ("geom.repair", "脏面修复", "geometry", "svc-gridstar", "UGDamageRepari", "破面/重复面修复"),
    ]
    for t in tools:
        execute("INSERT OR IGNORE INTO tool(tool_id,label,domain,mcp_service_id,description,schema_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (t[0], t[1], t[2], t[3], t[4] + " · " + t[5], json.dumps({"type": "object", "properties": {"path": {"type": "string"}, "angle": {"type": "number", "default": 10}}}, ensure_ascii=False), now()))
    execute("INSERT OR IGNORE INTO mcp_service(service_id,name,endpoint,domain,version,status,created_at) VALUES('svc-gridstar','GridStar MCP','http://127.0.0.1:5656','mesh','1.0.0','published',?)", (now(),))

    skills = [
        ("sk-1", "missile-cfd-meshing-workflow", "mesh", "提到导弹/弹翼/水密/各向异性", "导弹 CFD 非结构网格全流程路由"),
        ("sk-2", "cfd-meshing-workflow", "mesh", "通用飞行器网格", "通用 8 阶段网格工作流"),
        ("sk-3", "skill-creator", "platform", "新建 Skill", "Skill 模板与参数骨架生成"),
    ]
    for s in skills:
        execute("INSERT OR IGNORE INTO skill(skill_id,name,domain,trigger,description,created_at) VALUES(?,?,?,?,?,?)",
                (s[0], s[1], s[2], s[3], s[4], now()))

    execute("INSERT OR IGNORE INTO approval_item(uid,module,source,type,target,title,summary,tags,submitter,scope,status,created_at,rule,domain,model,part) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?)",
            ("ap-seed-1", "knowledge", "智能问答对话沉淀", "knowledge", "lib-mesh", "导弹 Ma6 加密档位是否通用",
             "对话中讨论“加密一档”可能只对当前型号有效，适用范围尚未确认。", json.dumps(["加密", "Ma6"], ensure_ascii=False),
             "王工", "项目", now(), "模糊难判 → 默认进入待审批，由人裁决", "网格生成", "导弹 Ma6", "表面网格"))
    execute("INSERT OR IGNORE INTO approval_item(uid,module,source,type,target,title,summary,tags,submitter,scope,status,created_at,rule,domain,model,part) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?)",
            ("ap-seed-2", "memory", "任务台账沉淀", "experience", "memory", "本项目 y+ 目标保持 1.0",
             "T-45217 使用 y+=1.0 通过质量闸门，结论绑定本项目。", json.dumps(["y+", "项目约定"], ensure_ascii=False),
             "李工", "项目", now(), "绑定项目与型号的结论 → 记忆", "网格生成", "导弹 Ma6", "附面层"))

    _seed_pending_demo()

    execute("INSERT OR IGNORE INTO flow_context(id,v,updated_at) VALUES(1,1,?)", (now(),))

    # 标注样本不再播种假数据：缺陷识别样本由 /defect/correct 真实回流，
    # 部件识别样本由 /mesh/parts/correct（GridStar 标注后回填）真实回流。
    # 历史的 60 条 domain='geometry' 演示样本（脏面/重复面/狭长面）已随假体系一并清除。

    execute("INSERT OR IGNORE INTO mcp_log(ts,level,message) VALUES(?,?,?)", (now(), "info", "平台启动：等待注册 MCP 客户端"))


# ---------------------------------------------------------------------------
# v3.23 #66 待审记忆「示意数据」
#
# 用户口径：「包括记忆里的整理待审记忆先存一些数据进去做示意」。
# 原来待审记忆页里全是自动化测试残留（reg_xxxxxx = 1 / probe_param / API验收），
# 点开看不出「一条待审记忆到底长什么样、为什么被判成待审」。
# 这里播种一批**真实 CFD 语义**的待审项，覆盖参数/经验两种类型与四种可见范围，
# 每条都带：判定理由(rule) + 统一分类(taxonomy_link) + 来源任务 + 提交人。
#
# 幂等：uid 固定为 ap-demo-*，INSERT OR IGNORE，重启不会重复堆积。
# 参数型待审同时建 memory_param(status='pending') 行并把 target 指向它，
# 这样「批准」走 approvals.approve 的参数分支（只改状态），不会多插一条经验。
# ---------------------------------------------------------------------------

# (uid后缀, 参数key, 值, scope, 来源任务, 置信度, 领域, 型号, 部件, 提交人, 判定理由, 分类codes)
_DEMO_PENDING_PARAMS = [
    ("p1", "aniso_body_size_ratio", "0.8", "项目", "T-45217", 0.72, "导弹", "P-01", "弹身",
     "王工", "数值来自单次任务，尚未在第二个型号上复现 → 先入待审，由领域专家确认适用范围",
     ["missile", "P-01", "stage-aniso", "param"]),
    ("p2", "watertight_tol_retry_max", "15", "团队", "T-45190", 0.66, "导弹", "P-01", "弹身/弹翼",
     "王工", "重试上限属团队约定而非通用规范，且与既有 5 次口径冲突 → 需人工裁决",
     ["missile", "stage-watertight", "gate"]),
    ("p3", "wing_te_min_angle", "12", "全平台", "T-45233", 0.58, "导弹", "P-02", "弹翼",
     "赵工", "置信度 0.58 低于 0.6 阈值，且判据严于平台闸门（>10°）→ 模糊难判，默认待审",
     ["missile", "P-02", "stage-surface", "gate"]),
    ("p4", "farfield_bow_ratio", "12", "个人", "T-45241", 0.61, "导弹", "P-03", "外场",
     "赵工", "个人草稿：弓形外场倍比只在当前构型验证过，未提交团队评审",
     ["missile", "P-03", "stage-volume", "param"]),
]

# (uid后缀, 标题, 正文, scope, 领域, 型号, 部件, 提交人, 来源, 判定理由, 分类codes)
_DEMO_PENDING_EXPS = [
    ("e1", "弹翼后缘各向异性可省略的边界条件",
     "当弹翼后缘厚度 < 0.4 mm 且下游无分离区时，后缘各向异性可省略，直接用 0.8× 目标尺寸各向同性加密；"
     "T-45233 与 T-45236 两次任务的最小角均 >12°，体网格最大偏斜未恶化。"
     "但厚度 >=0.6 mm 的构型仍必须做各向异性，否则尾迹区 y+ 失控。",
     "团队", "导弹", "P-02", "弹翼", "赵工", "任务台账沉淀 T-45233 / T-45236",
     "两次任务复现，但给出的是放宽既有规则的结论 → 必须领域专家确认后才可发布",
     ["missile", "P-02", "stage-aniso", "success"]),
    ("e2", "半模线自由边可接受的判定前提",
     "自由边全部落在半模线（对称面）上时可接受，不必修复即可进表面网格；"
     "判定前提是先用 GetAllObjectByType 确认对称面分组存在，且 free_edge_count 与半模线节点数一致。"
     "T-45188 曾因未核对分组，把真实缝隙误判成半模线自由边，导致体网格阶段返工。",
     "全平台", "导弹", "P-01", "弹身", "王工", "智能问答对话沉淀",
     "结论会放宽水密闸门，属高风险经验 → 进入待审并要求补充反例证据",
     ["missile", "stage-watertight", "failure", "gate"]),
    ("e3", "分部件识别置信度低时的人工标注顺序",
     "ClassifyMissile 置信度 <0.6 的部件转 GridStar 人工标注时，建议按弹身 → 弹翼 → 尾翼顺序处理："
     "先确定弹身基准面，弹翼的根部归属判定才有参照；反序标注在 T-45251 出现 3 处根部误归属。",
     "项目", "导弹", "P-01", "分部件", "王工", "02 分部件判定回流",
     "仅一次任务观察，样本量不足以泛化 → 待审，建议再积累两次任务后复评",
     ["missile", "P-01", "stage-part", "method"]),
    ("e4", "CGNS 导出前质量报告缺项的处理",
     "ExportGrid 生成的 quality.json 若缺少 max_skewness 字段，不要直接放行："
     "该字段缺失通常意味着 ExamineDomain 未覆盖全部域，需回到质量检查阶段补跑，"
     "而不是手工补一个默认值。T-45260 因此拦截过一次不合格产物。",
     "团队", "导弹", "P-04", "导出", "李工", "任务台账沉淀 T-45260",
     "属新增闸门判据（原 8 项闸门未含字段完整性）→ 需审批后纳入团队规范",
     ["missile", "P-04", "stage-export", "gate"]),
    ("e5", "跨型号沿用加密档位的风险",
     "P-01 上验证有效的加密一档直接套到 P-03 时，弹身结合处最小角从 14° 掉到 8°，未过闸门。"
     "初步判断与两型号弹身长细比差异有关，加密档位不应跨型号直接沿用。",
     "项目", "导弹", "P-03", "弹身", "赵工", "智能问答对话沉淀",
     "失败教训但归因尚未确认（长细比只是推测）→ 待审，标注为待验证结论",
     ["missile", "P-03", "stage-surface", "failure"]),
]


def _seed_pending_demo() -> None:
    """播种待审记忆示意数据（幂等）。只写 approval_item / memory_param，不动已发布数据。"""
    tag_id = {}
    try:
        from .db import query
        for r in query("SELECT tag_id,code FROM kb_tag"):
            tag_id[r["code"]] = r["tag_id"]
    except Exception:
        pass

    def link(item_uid, codes):
        for c in codes:
            tid = tag_id.get(c)
            if tid:
                execute("""INSERT OR IGNORE INTO taxonomy_link(entity_type,entity_id,tag_id,origin,created_at)
                           VALUES('approval',?,?, 'manual', ?)""", (item_uid, tid, now()))

    for sfx, key, val, scope, task, conf, dom, mdl, part, who, rule, codes in _DEMO_PENDING_PARAMS:
        pid, aid = "mp-demo-" + sfx, "ap-demo-" + sfx
        execute("""INSERT OR IGNORE INTO memory_param(id,key,value,scope,source_task,confidence,status,
                   updated_at,domain,model,part,owner,team,project) VALUES(?,?,?,?,?,?,'pending',?,?,?,?,?,?,?)""",
                (pid, key, val, scope, task, conf, now(), dom, mdl, part, who, "网格组", mdl))
        # 全占位符写法：列与值一一对应，避免「字面量插在中间导致后续列整体错位」
        # （v3.23 踩过：scope 值被写进 status 列，页面一条都查不出来）
        execute("""INSERT OR IGNORE INTO approval_item(uid,module,source,type,target,title,summary,tags,
                   submitter,scope,status,created_at,rule,domain,model,part)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (aid, "memory", "参数记忆提交 · " + task, "param", pid, "参数记忆：" + key,
                 key + " = " + val + "（来源 " + task + "，置信度 " + str(conf) + "）",
                 json.dumps([key, part], ensure_ascii=False), who, scope, "pending", now(), rule, dom, mdl, part))
        link(aid, codes)

    for sfx, title, stmt, scope, dom, mdl, part, who, src, rule, codes in _DEMO_PENDING_EXPS:
        aid = "ap-demo-" + sfx
        execute("""INSERT OR IGNORE INTO approval_item(uid,module,source,type,target,title,summary,tags,
                   submitter,scope,status,created_at,rule,domain,model,part)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (aid, "memory", src, "experience", "memory", title, stmt,
                 json.dumps([part, mdl], ensure_ascii=False),
                 who, scope, "pending", now(), rule, dom, mdl, part))
        link(aid, codes)
