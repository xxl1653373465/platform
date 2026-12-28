"""知识库多维分面（faceted taxonomy）服务层。

为什么要有这一层
----------------
原来知识库只有「库 → 条目」两层，分类靠 knowledge_category 单树，
无法同时表达「这是航天领域的 / 这是结构学科的 / 这是一条失败教训」。
本模块把分类拆成多个**正交维度**，条目通过多对多挂标签：

    维度(facet)  →  标签树(tag)  →  条目(entry)  多对多

于是「航天领域库」「结构学科库」「失败教训库」都是**同一批条目的视图**，
文件只存一份，不会重复入库、不会出现多副本不一致。

解耦约定
--------
- 本模块只读写 kb_facet / kb_tag / kb_entry_tag / kb_view 四张新表，
  外加 knowledge_entry 的几个冗余投影列；**不修改任何既有检索/入库逻辑**。
- 新增一个维度 = 往 kb_facet 插一行；新增章节 = 往 kb_tag 插一行。
  业务代码（02/02A/编排）一律按 code 寻址，不需要改代码。
- 对外只暴露纯函数，API 层与执行层都调这里，避免 SQL 散落。
"""
from __future__ import annotations

import json

from ...core.db import now, uid, transaction
from ...repo import facet_repo, knowledge_repo, taxonomy_repo

# ---------------------------------------------------------------- 内置维度
# builtin=1 的维度不可删除（业务代码按 code 寻址依赖它们），但标签可自由增删。
# 用户可在界面上新增任意自定义维度（builtin=0），例如「密级」「来源单位」。
BUILTIN_FACETS = [
    ('domain', '应用领域', '导弹 / 飞机 / 空天 / 火箭 / 航天 / 船舶等工程领域', '#1f5fbf', 1, 10),
    ('discipline', '学科方向', '气动 / 结构 / 流体 / 热 / 网格 / 控制等学科视角', '#0d7d84', 1, 20),
    ('nature', '知识性质', '成功经验 / 失败教训 / 参考规范 / 处理方法 / 参数基线', '#b4690e', 1, 30),
    ('object', '作用对象', '部件 / 缺陷种类 / 流程阶段等具体作用对象', '#6b3fa0', 1, 40),
    ('model', '数模型号', 'P-01~P-05 等具体数模，便于按型号取经验', '#8a5a00', 1, 50),
]

# 内置标签：(facet_id, code, 名称, 父 code, 同义词)
# 同义词用于「自动打标」——上传文件正文命中同义词即建议挂该标签。
BUILTIN_TAGS = [
    ('domain', 'missile', '导弹', None, ['导弹', '弹身', '弹翼', 'Ma6']),
    ('domain', 'aircraft', '飞机', None, ['飞机', '机翼', '进气道', '尾翼']),
    ('domain', 'aerospace', '空天飞机', None, ['空天飞机', '空天', '高超声速飞行器']),
    ('domain', 'rocket', '火箭', None, ['火箭', '运载器', '助推']),
    ('domain', 'space', '航天', None, ['航天', '卫星', '返回舱', '再入']),
    ('domain', 'ship', '船舶', None, ['船舶', '船体', '水动力', '螺旋桨']),
    ('domain', 'general', '通用', None, ['通用', '跨领域']),
    ('discipline', 'aero', '气动', None, ['气动', '气动力', '升阻', '马赫']),
    ('discipline', 'structure', '结构', None, ['结构', '强度', '刚度', '变形']),
    ('discipline', 'fluid', '流体', None, ['流体', '流场', '湍流', '边界层', '附面层']),
    ('discipline', 'thermal', '热', None, ['热', '气动热', '温度', '传热']),
    ('discipline', 'mesh', '网格', None, ['网格', '划分', '水密', '各向异性', '单元']),
    ('discipline', 'geometry', '几何', None, ['几何', 'CAD', '数模', '拓扑', '缝合']),
    ('discipline', 'control', '控制', None, ['控制', '舵', '配平']),
    ('nature', 'success', '成功经验', None, ['成功经验', '成功', '通过', '最佳实践', '可复用']),
    ('nature', 'failure', '失败教训', None, ['失败教训', '失败', '教训', '踩坑', '报错', '故障']),
    ('nature', 'reference', '参考规范', None, ['参考', '规范', '标准', '手册', '规程', '口径']),
    ('nature', 'method', '处理方法', None, ['处理方法', '方法', '修复', '处置', '步骤', '方案']),
    ('nature', 'param', '参数基线', None, ['参数', '基线', '默认值', '阈值', 'y+']),
    ('nature', 'gate', '闸门判据', None, ['闸门', '判据', '放行', '质量门', '验收']),
    ('object', 'stage-import', 'CAD 导入', None, ['ImportCADFile', '导入']),
    ('object', 'stage-watertight', '水密处理', None, ['DealWatertight', '水密', '自由边']),
    ('object', 'stage-surface', '面网格', None, ['面网格', 'ExamineDomain', '最小角']),
    ('object', 'stage-aniso', '各向异性', None, ['各向异性', 'Anisotropy']),
    ('object', 'stage-volume', '体网格', None, ['体网格', 'ExamineBlock', '空间网格']),
    ('object', 'stage-export', '导出产物', None, ['CGNS', '导出', '产物']),
    ('object', 'stage-defect', '缺陷处理', None, ['缺陷', '脏几何', '破面', '孔洞']),
    ('object', 'stage-part', '分部件识别', None, ['分部件', 'ClassifyMissile', '部件识别']),
    ('model', 'P-01', 'P-01', None, []),
    ('model', 'P-02', 'P-02', None, []),
    ('model', 'P-03', 'P-03', None, []),
    ('model', 'P-04', 'P-04', None, []),
    ('model', 'P-05', 'P-05', None, []),
]

# 内置视图库：同一批条目的不同切片，用户可照样自建。
BUILTIN_VIEWS = [
    ('v-success', '成功经验库', '已验证有效、可直接复用的做法', '#1a7f37', {'nature': ['success']}, 10),
    ('v-failure', '失败教训库', '踩过的坑与根因，用于避免重复失败', '#c0392b', {'nature': ['failure']}, 20),
    ('v-reference', '参考规范库', '标准、手册、口径类依据', '#1f5fbf', {'nature': ['reference']}, 30),
    ('v-method', '处理方法库', '按缺陷/阶段可直接调用的处置方法', '#6b3fa0', {'nature': ['method', 'gate']}, 40),
    ('v-param', '参数基线库', '默认参数与阈值基线', '#b4690e', {'nature': ['param']}, 50),
    ('v-mesh', '网格学科库', '网格划分相关的全部知识', '#0d7d84', {'discipline': ['mesh', 'geometry']}, 60),
    ('v-structure', '结构学科库', '结构强度视角的知识', '#8a5a00', {'discipline': ['structure']}, 70),
    ('v-fluid', '流体学科库', '流场/边界层相关知识', '#0b6b8f', {'discipline': ['fluid', 'aero']}, 80),
]


def ensure_seed() -> None:
    """幂等初始化内置维度/标签/视图。启动时调一次，重复调用无副作用。

    用 INSERT OR IGNORE，因此用户改过的名称不会被覆盖回去。
    """
    ts = now()
    removed = set(facet_repo.removed_facet_ids())
    for fid, name, desc, color, multi, sort in BUILTIN_FACETS:
        if fid in removed:
            continue
        facet_repo.seed_facet(fid, name, desc, color, multi, sort, ts)
    for fid, code, name, parent, aliases in BUILTIN_TAGS:
        if fid in removed:
            continue
        pid = f"{fid}:{parent}" if parent else None
        facet_repo.seed_tag(f"{fid}:{code}", fid, pid, name, code,
                            json.dumps(aliases, ensure_ascii=False), 0, ts)
    for vid, name, desc, color, filters, sort in BUILTIN_VIEWS:
        if any(k in removed for k in (filters or {})):
            continue
        facet_repo.seed_view(vid, name, desc, color, json.dumps(filters, ensure_ascii=False), sort, ts)


# ---------------------------------------------------------------- 维度 / 标签
def list_facets() -> list[dict]:
    """列出全部维度，并附带每个维度的标签数与已标注条目数（供界面显示徽标）。"""
    rows = facet_repo.list_facet_rows()
    for r in rows:
        r["tag_count"] = facet_repo.count_tags(r["facet_id"])
        # 同样 JOIN knowledge_entry 排除孤儿关联，维度徽标与点进去的实际条数一致
        r["entry_count"] = facet_repo.count_facet_entries(r["facet_id"])
    return rows


def create_facet(name: str, description: str = "", color: str = "#1f5fbf", multi: bool = True) -> dict:
    fid = uid("f-")
    mx = facet_repo.max_facet_sort()
    facet_repo.insert_facet(fid, name, description, color, 1 if multi else 0, mx + 10, now())
    return {"facet_id": fid}


def update_facet(fid: str, patch: dict) -> dict:
    allowed = {k: v for k, v in patch.items() if k in ("name", "description", "color", "sort")}
    if "multi" in patch:
        allowed["multi"] = 1 if patch["multi"] else 0
    facet_repo.update_facet(fid, allowed)
    return {"ok": True}


def delete_facet(fid: str) -> dict:
    """删除维度（**含内置**）：连带删章节、条目分类与跨模块关联。

    用户口径「有新增就应该有删除」：应用领域 / 学科方向这类内置维度同样可删。
    内置维度删掉后写一行墓碑，ensure_seed 不再补种，重启不会「删了又长回来」。
    业务侧按 code 寻址处（taxonomy.set_tags / lib_seed）对不存在的标签一律静默
    跳过，所以删维度不会让入库/打标报错，只是对象不再带这个分类。
    """
    f = facet_repo.get_facet(fid)
    if not f:
        return {"ok": False, "reason": "NOT_FOUND"}
    tids = facet_repo.list_tag_ids_by_facet(fid)
    with transaction():
        if tids:
            facet_repo.delete_entry_tags_by_tag_ids(tids)
            taxonomy_repo.delete_links_by_tag_ids(tids)
        facet_repo.delete_tags_by_facet(fid)
        facet_repo.delete_facet_row(fid)
        for v in facet_repo.list_view_filters():
            try:
                fl = json.loads(v["filters_json"] or "{}")
            except Exception:
                continue
            if not isinstance(fl, dict):
                continue
            if fid not in fl:
                continue
            fl.pop(fid, None)
            facet_repo.update_view_filters(v["view_id"], json.dumps(fl, ensure_ascii=False), now())
        if f["builtin"]:
            facet_repo.insert_removed_facet(fid, f["name"], now())
    return {"ok": True, "removed_tags": len(tids)}


def _facet_subtree_entry_sets(rows: list[dict], pairs: list[dict]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """基于一次性拉取的标签表与有效 (tag_id, entry_id) 关联，在内存中计算各节点直连与含子孙去重条目集。"""
    direct: dict[str, set[str]] = {}
    for p in pairs:
        direct.setdefault(p["tag_id"], set()).add(p["entry_id"])
    children: dict[str, list[str]] = {}
    for r in rows:
        pid = r.get("parent_id")
        if pid:
            children.setdefault(pid, []).append(r["tag_id"])
    memo: dict[str, set[str]] = {}

    def collect(tid: str, visiting: set[str]) -> set[str]:
        if tid in memo:
            return memo[tid]
        if tid in visiting:
            return set(direct.get(tid, ()))
        visiting.add(tid)
        acc = set(direct.get(tid, ()))
        for cid in children.get(tid, ()):
            acc |= collect(cid, visiting)
        visiting.remove(tid)
        memo[tid] = acc
        return acc

    for r in rows:
        collect(r["tag_id"], set())
    return direct, memo


def list_tags(facet_id: str = "") -> list[dict]:
    """按维度取平铺标签列表；通过 2 次 SQL 批量聚合 entry_count 与 subtree_count，消除 2N 次查询。"""
    rows = facet_repo.list_tag_rows(facet_id)
    pairs = facet_repo.tag_entry_pairs(facet_id)
    direct, sub_sets = _facet_subtree_entry_sets(rows, pairs)
    for r in rows:
        r["aliases"] = json.loads(r.get("aliases") or "[]")
        tid = r["tag_id"]
        # 只统计**条目仍存在**的关联（tag_entry_pairs 已 JOIN knowledge_entry），与 /kb/query 口径一致
        r["entry_count"] = len(direct.get(tid, ()))
        # 平铺接口也给 subtree_count：分类详情卡用它显示「含子章节」的覆盖数
        r["subtree_count"] = len(sub_sets.get(tid, ()))
    return rows


def tag_tree(facet_id: str = "") -> list[dict]:
    """把平铺标签组装成章节树（children 递归）。界面左侧章节树直接用这个结构。"""
    flat = list_tags(facet_id)
    by_parent: dict = {}
    for t in flat:
        by_parent.setdefault(t.get("parent_id") or "", []).append(t)

    def build(pid: str) -> list[dict]:
        out = []
        for t in by_parent.get(pid, []):
            t["children"] = build(t["tag_id"])
            # list_tags() 已算好 subtree_count，直接复用，不再重复跑 N 次递归 CTE
            out.append(t)
        return out

    return build("")


def _subtree_count(tag_id: str) -> int:
    """统计某章节及其所有子孙覆盖的去重条目数。

    标签层级不深（一般 2~3 层），这里用递归 CTE 一次查完，避免 N+1。
    """
    # JOIN knowledge_entry：排除条目已删但关联残留的孤儿行，与 /kb/query 口径一致
    return facet_repo.subtree_count(tag_id)


def create_tag(facet_id: str, name: str, code: str = "", parent_id: str | None = None,
               description: str = "", aliases: list | None = None) -> dict:
    f = facet_repo.get_facet(facet_id)
    if not f:
        return {"ok": False, "reason": "FACET_NOT_FOUND"}
    # code 是机器寻址用的短码：没给就按名称生成一个稳定短码。
    # 中文名称转拼音成本高，这里用「维度前缀 + 序号」保证唯一且可读。
    if not code:
        seq = facet_repo.count_tags(facet_id) + 1
        while facet_repo.tag_exists(f"{facet_id}:c{seq}"):
            seq += 1
        code = f"c{seq}"
    tid = f"{facet_id}:{code}"
    if facet_repo.tag_exists(tid):
        return {"ok": False, "reason": "CODE_EXISTS", "tag_id": tid}
    mx = facet_repo.max_tag_sort(facet_id)
    facet_repo.insert_tag(tid, facet_id, parent_id, name, code, description,
                          json.dumps(aliases or [], ensure_ascii=False), mx + 10, 0, now())
    return {"ok": True, "tag_id": tid}


def update_tag(tag_id: str, patch: dict) -> dict:
    allowed = {k: v for k, v in patch.items() if k in ("name", "description", "parent_id", "sort")}
    if "aliases" in patch:
        allowed["aliases"] = json.dumps(patch["aliases"] or [], ensure_ascii=False)
    # 防成环：父节点不能是自己或自己的子孙
    if allowed.get("parent_id"):
        pid = allowed["parent_id"]
        if pid == tag_id:
            return {"ok": False, "reason": "CYCLE"}
        cur = pid
        for _ in range(32):
            row = facet_repo.get_tag_parent(cur)
            if not row or not row.get("parent_id"):
                break
            if row["parent_id"] == tag_id:
                return {"ok": False, "reason": "CYCLE"}
            cur = row["parent_id"]
    facet_repo.update_tag(tag_id, allowed)
    return {"ok": True}


def subtree_ids(tag_id: str) -> list[str]:
    """章节自身 + 全部子孙的 tag_id。

    删除章节前，API 层要先按这份清单清掉**所有模块**的跨模块关联
    （taxonomy_link），否则 delete_tag 把子孙章节删了、关联却留着，
    会形成指向已删章节的孤儿数据。章节不存在时返回空列表。
    """
    return facet_repo.subtree_ids(tag_id)


def delete_tag(tag_id: str) -> dict:
    """删除章节：子孙章节一并删除，条目本身保留（只解挂标签，不删知识）。"""
    if not facet_repo.tag_exists(tag_id):
        return {"ok": False, "reason": "NOT_FOUND"}
    ids = subtree_ids(tag_id)
    facet_repo.delete_entry_tags_by_tag_ids(ids)
    facet_repo.delete_tags_by_ids(ids)
    return {"ok": True, "removed_tags": len(ids)}


# ---------------------------------------------------------------- 条目打标
def entry_tags(entry_id: str) -> list[dict]:
    # 注意：name 必须直接叫 name（不是 tag_name）——
    # 下游 resolve_for/score 与前端都按 t["name"] 读，改名会引发 KeyError。
    # tag_name 作为兼容别名一并保留。
    return facet_repo.entry_tags(entry_id)


def set_entry_tags(entry_id: str, tag_ids: list[str], origin: str = "manual") -> dict:
    """整体替换某条目的标签集合（界面「编辑分类」用）。

    单选维度（multi=0）只保留最后一个，避免数据自相矛盾。
    """
    valid = []
    seen_single: dict = {}
    for tid in tag_ids:
        g = facet_repo.get_tag_with_multi(tid)
        if not g:
            continue
        if not g["multi"]:
            seen_single[g["facet_id"]] = tid
        valid.append((tid, g["facet_id"], g["multi"]))
    keep = [tid for tid, fid, multi in valid if multi or seen_single.get(fid) == tid]
    facet_repo.delete_entry_tags(entry_id)
    ts = now()
    for tid in dict.fromkeys(keep):
        facet_repo.insert_entry_tag(entry_id, tid, origin, 1.0, ts)
    _sync_projection(entry_id)
    return {"ok": True, "count": len(set(keep))}


def add_entry_tags(entry_id: str, tag_ids: list[str], origin: str = "auto", confidence: float = 1.0) -> dict:
    """增量挂标签（自动打标用），不覆盖多选维度已有标签；单选维度（multi=0）自动替换同维旧标签防冲突。"""
    ts = now()
    n = 0
    existing_by_facet: dict[str, list[str]] = {}
    for et in entry_tags(entry_id):
        existing_by_facet.setdefault(et["facet_id"], []).append(et["tag_id"])
    for tid in dict.fromkeys(tag_ids):
        g = facet_repo.get_tag_with_multi(tid)
        if not g:
            continue
        if not g["multi"]:
            for old_tid in existing_by_facet.get(g["facet_id"], []):
                if old_tid != tid:
                    facet_repo.delete_entry_tag(entry_id, old_tid)
            existing_by_facet[g["facet_id"]] = [tid]
        facet_repo.insert_entry_tag(entry_id, tid, origin, confidence, ts)
        n += 1
    _sync_projection(entry_id)
    return {"ok": True, "added": n}


def remove_entry_tag(entry_id: str, tag_id: str) -> dict:
    facet_repo.delete_entry_tag(entry_id, tag_id)
    _sync_projection(entry_id)
    return {"ok": True}


def _sync_projection(entry_id: str) -> None:
    """把标签同步到 knowledge_entry 的冗余列，方便旧列表页不 JOIN 也能显示。

    权威来源始终是 kb_entry_tag；这里只是投影，任何时候都可重算。
    """
    tags = entry_tags(entry_id)
    def pick(fid: str) -> str:
        return ",".join(t["code"] for t in tags if t["facet_id"] == fid)
    knowledge_repo.update_entry_projection(entry_id, pick("nature"), pick("discipline"),
                                           pick("object"), pick("model"))


def suggest_tags(text: str, title: str = "") -> list[dict]:
    """规则自动打标：按标签名/同义词在正文中命中来建议分类。

    遵循「优先规则引擎、LLM 兜底」：这里纯规则、可离线、可解释，
    命中即给出证据词，用户可在界面上一键采纳或忽略。
    """
    hay = f"{title}\n{text or ''}".lower()
    out = []
    for g in facet_repo.all_tags_ordered():
        words = [g["name"]] + json.loads(g.get("aliases") or "[]")
        hits = [w for w in words if w and w.lower() in hay]
        if hits:
            out.append({"tag_id": g["tag_id"], "facet_id": g["facet_id"], "name": g["name"],
                        "code": g["code"], "evidence": hits[:4],
                        "confidence": round(min(1.0, 0.55 + 0.15 * len(hits)), 2)})
    # 同一维度内按置信度排序，界面默认勾选前若干个
    out.sort(key=lambda x: (x["facet_id"], -x["confidence"]))
    return out


# ---------------------------------------------------------------- 视图库
def list_views() -> list[dict]:
    rows = facet_repo.list_view_rows()
    for r in rows:
        r["filters"] = json.loads(r.get("filters_json") or "{}")
        r["count"] = len(_view_entry_ids(r["filters"], limit=100000))
    return rows


def create_view(name: str, filters: dict, description: str = "", color: str = "#1f5fbf") -> dict:
    vid = uid("v-")
    mx = facet_repo.max_view_sort()
    facet_repo.insert_view(vid, name, description, color,
                           json.dumps(filters or {}, ensure_ascii=False), mx + 10, now())
    return {"view_id": vid}


def update_view(vid: str, patch: dict) -> dict:
    allowed = {k: v for k, v in patch.items() if k in ("name", "description", "color", "sort", "scope")}
    if "filters" in patch:
        allowed["filters_json"] = json.dumps(patch["filters"] or {}, ensure_ascii=False)
    facet_repo.update_view(vid, allowed)
    return {"ok": True}


def delete_view(vid: str) -> dict:
    facet_repo.delete_view(vid)
    return {"ok": True}


def _expand_codes(facet_id: str, codes: list[str]) -> list[str]:
    """把 code 展开成 tag_id 列表，并**含所有子孙章节**。

    这样选「导弹」章节能自动包含其下「弹身/弹翼」等子章节的条目。
    """
    ids = []
    for c in codes:
        tid = c if ":" in c else f"{facet_id}:{c}"
        if not facet_repo.tag_exists(tid):
            continue
        ids += facet_repo.subtree_ids(tid)
    return list(dict.fromkeys(ids))


def _view_entry_ids(filters: dict, limit: int = 500) -> list[str]:
    """按分面条件求条目 id：同维度 OR、跨维度 AND。

    filters 形如 {"domain":["missile"],"nature":["failure"]}。
    空 filters 表示全部条目。
    """
    filters = {k: v for k, v in (filters or {}).items() if v}
    if not filters:
        return knowledge_repo.list_entry_ids(limit)
    sets = []
    for fid, codes in filters.items():
        ids = _expand_codes(fid, codes if isinstance(codes, list) else [codes])
        if not ids:
            return []
        sets.append(set(facet_repo.entry_ids_by_tags(ids)))
    inter = set.intersection(*sets) if sets else set()
    if not inter:
        return []
    return knowledge_repo.entry_ids_ordered(list(inter), limit)


def view_entries(vid: str, search: str = "", limit: int = 200) -> dict:
    v = facet_repo.get_view(vid)
    if not v:
        return {"items": [], "total": 0}
    filters = json.loads(v.get("filters_json") or "{}")
    ids = _view_entry_ids(filters, limit=limit)
    if not ids:
        return {"view": v, "items": [], "total": 0}
    if search:
        items = knowledge_repo.search_entries_by_ids(ids, f"%{search}%")
    else:
        items = knowledge_repo.entries_by_ids(ids, order_updated=True)
    tags_map = facet_repo.entry_tags_of_many([e["entry_id"] for e in items])
    for e in items:
        e["facets"] = tags_map.get(e["entry_id"], [])
    return {"view": {**v, "filters": filters}, "items": items, "total": len(items)}


def facet_matrix() -> dict:
    """交叉统计矩阵：任意两个维度的条目分布，供界面「分类总览」热力表。

    默认给 领域 × 性质，复用 4 次批量 SQL 在内存做子树归并并求交集，消除嵌套 N+1。
    """
    dom_rows = facet_repo.list_tag_rows("domain")
    nat_rows = facet_repo.list_tag_rows("nature")
    _, dom_sets = _facet_subtree_entry_sets(dom_rows, facet_repo.tag_entry_pairs("domain"))
    _, nat_sets = _facet_subtree_entry_sets(nat_rows, facet_repo.tag_entry_pairs("nature"))
    rows_a = [r for r in dom_rows if not r.get("parent_id")]
    rows_b = [r for r in nat_rows if not r.get("parent_id")]
    grid = []
    for a in rows_a:
        ia = dom_sets.get(a["tag_id"], set())
        row = {"code": a["code"], "name": a["name"], "cells": [
            {"code": b["code"], "name": b["name"], "count": len(ia & nat_sets.get(b["tag_id"], set()))}
            for b in rows_b
        ]}
        grid.append(row)
    return {"rows": grid, "cols": [{"code": b["code"], "name": b["name"]} for b in rows_b]}


# ---------------------------------------------------------------- 执行期检索
def resolve_for(domain: str = "", model: str = "", part: str = "", defect: str = "",
                stage: str = "", nature: list[str] | None = None, limit: int = 8,
                query_text: str = "", library_ids: list[str] | None = None) -> dict:
    """给执行流程（02A 处理单子 / 02 数模 / 编排节点）取「该场景该用什么知识」。

    这是知识与执行打通的**唯一入口**：执行层不写 SQL、不认标签 id，
    只传业务语义（领域/数模/部件/缺陷/阶段），由这里翻译成标签筛选。

    返回分好类的四组：方法(method)、经验(success/failure)、参数(param)、判据(gate)，
    执行层可直接把 method 塞进处理计划、把 param 塞进参数注入节点。
    """
    filters: dict = {}
    target_dom = ""
    if domain:
        target_dom = _norm_domain(domain)
        # 领域过滤同时包容 general 通用条目，避免通用质量闸门/通用方法在具体领域下被硬过滤漏掉
        filters["domain"] = [target_dom, "general"] if target_dom != "general" else ["general"]
    if model:
        filters["model"] = [model]
    if nature:
        filters["nature"] = nature
    ids = _view_entry_ids(filters, limit=400)
    items = []
    if ids:
        items = knowledge_repo.entries_by_ids(ids, order_updated=True)
    if library_ids:
        keep = set(library_ids)
        items = [e for e in items if e.get("library_id") in keep]
    # 对象维（部件/缺陷/阶段）做**加分排序**而不是硬过滤：
    # 早期知识往往没打全对象标签，硬过滤会把有用知识全部滤掉。
    keys = [k for k in (part, defect, stage) if k]
    # v3.50：query_text 分词参与评分（长词 4 分、双字词 1 分），零分条目剔除。
    q_terms = []
    if query_text:
        from .retrieve import _terms
        q_terms = [t.lower() for t in _terms(query_text)]
    q_strong = [t for t in q_terms if len(t) >= 3]
    q_weak = [t for t in q_terms if len(t) == 2]

    # 一次批量拉取全部候选条目的分面标签，消除 score + 分组双轮循环中最高 800 次 N+1 SQL
    tags_map = facet_repo.entry_tags_of_many([e["entry_id"] for e in items])

    def score(e: dict) -> int:
        blob = f"{e.get('title','')} {e.get('summary','')} {e.get('tags','')} {e.get('part','')}".lower()
        s = sum(2 for k in keys if k.lower() in blob)
        tags = tags_map.get(e["entry_id"], [])
        s += sum(3 for t in tags if t["facet_id"] == "object" and any(k.lower() in (t["name"] + t["code"]).lower() for k in keys))
        if q_terms:
            s += sum(4 for t in q_strong if t in blob)
            s += sum(1 for t in q_weak if t in blob)
        # 精确领域命中排在通用条目之前（仅在已有相关度或无 query_text 时加分，避免无关条目凭领域蹭分）
        if target_dom and target_dom != "general" and (s > 0 or not q_terms):
            if any(t["facet_id"] == "domain" and t["code"] == target_dom for t in tags):
                s += 2
        return s
    scores = {e["entry_id"]: score(e) for e in items}
    items.sort(key=lambda e: -scores[e["entry_id"]])
    if q_terms:
        # 有查询词时只保留相关条目，避免把全库无关知识塞进执行上下文。
        items = [e for e in items if scores[e["entry_id"]] > 0]
    # 先分组再各组截断：若先 items[:limit] 再分组，命中最多的一类会把配额吃光，
    # 导致「方法 8 条、经验 0 条、参数 0 条」——执行层就拿不到参数与教训了。
    # 这里每类各自保留 limit 条，保证四类都能注入。
    grouped: dict = {"method": [], "experience": [], "param": [], "gate": [], "reference": []}
    for e in items:
        tags = tags_map.get(e["entry_id"], [])
        e["facets"] = tags
        e["match_score"] = scores.get(e["entry_id"], 0)
        nats = {t["code"] for t in tags if t["facet_id"] == "nature"}
        if "method" in nats:
            bucket = "method"
        elif nats & {"success", "failure"}:
            bucket = "experience"
        elif "param" in nats:
            bucket = "param"
        elif "gate" in nats:
            bucket = "gate"
        else:
            bucket = "reference"
        if len(grouped[bucket]) < limit:
            grouped[bucket].append(e)
    total = sum(len(v) for v in grouped.values())
    return {"filters": filters, "keys": keys, "groups": grouped, "total": total}


def _norm_domain(domain: str) -> str:
    """把业务里五花八门的领域写法归一到标签 code。

    02 里领域是「导弹 Ma6」这类带工况的字符串，M-SEG-MS 是模型代号，
    这里统一映射，避免执行层各自写一套 if-else。
    """
    d = (domain or "").lower()
    table = [
        (("导弹", "missile", "m-seg-ms"), "missile"),
        (("飞机", "aircraft", "m-seg-air"), "aircraft"),
        (("空天", "aerospace", "m-seg-aero"), "aerospace"),
        (("火箭", "rocket", "m-seg-rocket"), "rocket"),
        (("航天", "space", "卫星", "返回"), "space"),
        (("船", "ship", "水动力"), "ship"),
    ]
    for words, code in table:
        if any(w in d for w in words):
            return code
    return "general"
