"""全平台统一分类体系（跨模块共用同一套维度与章节）。

用户需求（2026-12-01）
--------------------
    「知识库的分类，记忆的分类，MCP 的分类、Skill 的分类、智能体的分类都可以
      共用同一个分类体系，以后直接新建分类，其他的无论是知识库新增还是 MCP、
      Skill、智能体等的新增都可以直接选择就行，全都解耦了。」

设计要点（解耦）
----------------
1. **唯一分类源**：维度(facet)与章节(tag)只存在 kb_facet / kb_tag 两张表里，
   由 services/knowledge/facets.py 负责增删改。本模块**不复制**任何维度数据，
   只转调 facets 的读函数 —— 在 05「分类体系」页新建一个章节，
   06 记忆 / 07 工具与服务 / 智能体的表单立刻就能选到它。
2. **通用关联表** taxonomy_link(entity_type, entity_id, tag_id)：
   任意业务对象都能挂章节。业务模块只需在保存时多调一次 set_tags()，
   自身的检索/执行/审批逻辑一行都不用改。
3. **旧字段是投影不是权威**：tool.domain / skill.domain / agent_def.category
   等历史单值列继续保留（老代码按它们过滤），本模块提供 sync_legacy()
   把统一标签投影回去，任何时候都可重算。
4. **知识条目双写**：entity_type='kb_entry' 时同时写 kb_entry_tag，
   保证 05 的分面检索/视图库/执行期取知识不受影响。
"""
from __future__ import annotations

import json

from ..core.db import now, transaction
from ..repo import facet_repo, taxonomy_repo
from .knowledge import facets

# 允许挂分类的业务对象类型 → 中文名（界面显示用）
ENTITY_TYPES = {
    "kb_entry": "知识条目",
    "kb_library": "知识库",
    "memory_param": "参数记忆",
    "memory_experience": "经验记忆",
    "tool": "工具",
    "mcp_client": "MCP 客户端",
    "mcp_service": "MCP 服务",
    "skill": "Skill",
    "agent": "智能体",
}

# 各业务对象所在的表与主键列（供 exists / 删除时清理 / 反查名称）
ENTITY_TABLE = {
    "kb_entry": ("knowledge_entry", "entry_id", "title"),
    "kb_library": ("knowledge_library", "library_id", "name"),
    "memory_param": ("memory_param", "id", "key"),
    "memory_experience": ("memory_experience", "id", "title"),
    "tool": ("tool", "tool_id", "label"),
    "mcp_client": ("mcp_client", "client_id", "name"),
    "mcp_service": ("mcp_service", "service_id", "name"),
    "skill": ("skill", "skill_id", "name"),
    "agent": ("agent_def", "agent_id", "name"),
}


def entity_exists(entity_type: str, entity_id: str) -> bool:
    t = ENTITY_TABLE.get(entity_type)
    if not t:
        return False
    table, pk, _ = t
    return bool(taxonomy_repo.entity_exists_row(table, pk, entity_id))


def entity_name(entity_type: str, entity_id: str) -> str:
    t = ENTITY_TABLE.get(entity_type)
    if not t:
        return entity_id
    table, pk, name_col = t
    r = taxonomy_repo.entity_name_row(table, pk, name_col, entity_id)
    return (r or {}).get("n") or entity_id


# ---------------------------------------------------------------- 分类源（只读转调）
def list_facets() -> list[dict]:
    """维度清单 + 每维的章节数与**全平台**已标注对象数（跨模块合计）。"""
    rows = facets.list_facets()
    for r in rows:
        # 统计只算正式业务对象，排除 'approval' 待审临时载体
        r["linked_count"] = taxonomy_repo.linked_count(r["facet_id"], list(ENTITY_TYPES))
        # 按模块拆分，界面可显示「知识 12 / 工具 3 / 智能体 2」
        r["by_type"] = {x["entity_type"]: x["c"] for x in
                        taxonomy_repo.linked_by_type(r["facet_id"], list(ENTITY_TYPES))}
    return rows


def picker(facet_id: str = "") -> dict:
    """给各模块「新增/编辑」表单用的统一选择器数据。

    一次请求拿到全部维度 + 章节树，前端不必为每个维度各发一次请求。
    """
    fs = list_facets()
    if facet_id:
        fs = [f for f in fs if f["facet_id"] == facet_id]
    for f in fs:
        f["tags"] = facets.tag_tree(f["facet_id"])
    return {"facets": fs, "entity_types": [{"key": k, "label": v} for k, v in ENTITY_TYPES.items()]}


# ---------------------------------------------------------------- 关联读写
def tags_of(entity_type: str, entity_id: str) -> list[dict]:
    """某对象已挂的章节（含维度信息，界面直接渲染彩色标签）。"""
    return taxonomy_repo.tags_of(entity_type, entity_id)


def tags_of_many(entity_type: str, ids: list[str]) -> dict[str, list[dict]]:
    """批量取标签，避免列表页 N+1。返回 {entity_id: [tag…]}。"""
    out: dict[str, list[dict]] = {i: [] for i in ids}
    if not ids:
        return out
    rows = taxonomy_repo.tags_of_many(entity_type, ids)
    for r in rows:
        out.setdefault(r["entity_id"], []).append(r)
    return out


def set_tags(entity_type: str, entity_id: str, tag_ids: list[str], origin: str = "manual") -> dict:
    """整体替换某对象的分类（表单保存用）。

    - 单选维度（multi=0）只保留最后一个，避免自相矛盾；
    - 不存在的 tag_id 静默跳过（章节可能刚被删）；
    - kb_entry 双写 kb_entry_tag，保证分面检索与视图库同步。
    """
    if entity_type not in ENTITY_TYPES:
        return {"ok": False, "reason": "BAD_ENTITY_TYPE"}
    valid, seen_single = [], {}
    for tid in dict.fromkeys(tag_ids or []):
        g = facet_repo.get_tag_with_multi(tid)
        if not g:
            continue
        if not g["multi"]:
            seen_single[g["facet_id"]] = tid
        valid.append((tid, g["facet_id"], g["multi"]))
    keep = [tid for tid, fid, multi in valid if multi or seen_single.get(fid) == tid]
    ts = now()
    with transaction():
        taxonomy_repo.delete_entity_links(entity_type, entity_id)
        for tid in keep:
            taxonomy_repo.insert_link(entity_type, entity_id, tid, origin, ts)
        if entity_type == "kb_entry":
            facets.set_entry_tags(entity_id, keep, origin=origin)
    sync_legacy(entity_type, entity_id)
    return {"ok": True, "count": len(keep), "tag_ids": keep}


def add_tags(entity_type: str, entity_id: str, tag_ids: list[str], origin: str = "auto") -> dict:
    """增量挂分类（自动建议采纳用），不覆盖多选维已有分类；单选维度（multi=0）自动替换同维旧分类。"""
    if entity_type not in ENTITY_TYPES:
        return {"ok": False, "reason": "BAD_ENTITY_TYPE"}
    ts = now()
    n = 0
    existing_by_facet: dict[str, list[str]] = {}
    for et in tags_of(entity_type, entity_id):
        existing_by_facet.setdefault(et["facet_id"], []).append(et["tag_id"])
    valid_added: list[str] = []
    with transaction():
        for tid in dict.fromkeys(tag_ids or []):
            g = facet_repo.get_tag_with_multi(tid)
            if not g:
                continue
            if not g["multi"]:
                for old_tid in existing_by_facet.get(g["facet_id"], []):
                    if old_tid != tid:
                        taxonomy_repo.delete_link(entity_type, entity_id, old_tid)
                existing_by_facet[g["facet_id"]] = [tid]
            taxonomy_repo.insert_link(entity_type, entity_id, tid, origin, ts)
            valid_added.append(tid)
            n += 1
        if entity_type == "kb_entry" and valid_added:
            facets.add_entry_tags(entity_id, valid_added, origin=origin)
    sync_legacy(entity_type, entity_id)
    return {"ok": True, "added": n}


def remove_tag(entity_type: str, entity_id: str, tag_id: str) -> dict:
    taxonomy_repo.delete_link(entity_type, entity_id, tag_id)
    if entity_type == "kb_entry":
        facets.remove_entry_tag(entity_id, tag_id)
    sync_legacy(entity_type, entity_id)
    return {"ok": True}


def clear_entity(entity_type: str, entity_id: str) -> None:
    """对象被删除时清掉它的分类关联（不删章节本身）。"""
    taxonomy_repo.delete_entity_links(entity_type, entity_id)


def clear_tag(tag_id: str) -> None:
    """章节被删除时清掉所有模块的关联（facets.delete_tag 已清 kb_entry_tag）。"""
    taxonomy_repo.clear_tag(tag_id)


def entities_of(tag_id: str, entity_type: str = "", include_children: bool = True) -> dict:
    """反查：某章节下挂了哪些对象（跨模块）。默认含子章节。"""
    if include_children:
        ids = facet_repo.subtree_ids(tag_id)
    else:
        ids = [tag_id]
    if not ids:
        return {"items": [], "total": 0}
    # 只返回正式业务对象：'approval' 是待审项的临时载体，不该出现在跨模块清单里
    rows = taxonomy_repo.entities_by_tags(ids, list(ENTITY_TYPES), entity_type)
    items = []
    for r in rows:
        items.append({"entity_type": r["entity_type"],
                      "type_label": ENTITY_TYPES.get(r["entity_type"], r["entity_type"]),
                      "entity_id": r["entity_id"],
                      "name": entity_name(r["entity_type"], r["entity_id"]),
                      "tags": tags_of(r["entity_type"], r["entity_id"])})
    return {"items": items, "total": len(items)}


def query_entities(filters: dict, entity_type: str = "", limit: int = 200) -> dict:
    """按维度组合跨模块查对象：同维 OR、跨维 AND（与知识库视图同口径）。

    filters 形如 {"domain":["missile"],"nature":["failure"]}。
    """
    filters = {k: v for k, v in (filters or {}).items() if v}
    if not filters:
        rows = taxonomy_repo.all_entities(list(ENTITY_TYPES), entity_type, limit)
    else:
        sets = []
        for fid, codes in filters.items():
            ids = facets._expand_codes(fid, codes if isinstance(codes, list) else [codes])
            if not ids:
                return {"items": [], "total": 0}
            sets.append({(r["entity_type"], r["entity_id"]) for r in
                         taxonomy_repo.entities_by_tags(ids, list(ENTITY_TYPES), entity_type)})
        inter = set.intersection(*sets) if sets else set()
        rows = [{"entity_type": a, "entity_id": b} for a, b in list(inter)[:limit]]
    items = [{"entity_type": r["entity_type"],
              "type_label": ENTITY_TYPES.get(r["entity_type"], r["entity_type"]),
              "entity_id": r["entity_id"],
              "name": entity_name(r["entity_type"], r["entity_id"]),
              "tags": tags_of(r["entity_type"], r["entity_id"])} for r in rows]
    return {"items": items, "total": len(items)}


def overview() -> dict:
    """统一分类总览：每个维度 × 每个模块的标注数量矩阵（05 页「共用情况」表）。"""
    facets_rows = facets.list_facets()
    types = list(ENTITY_TYPES.keys())
    grid = []
    for f in facets_rows:
        counts = {x["entity_type"]: x["c"] for x in taxonomy_repo.overview_counts(f["facet_id"])}
        counts = {k: v for k, v in counts.items() if k in ENTITY_TYPES}
        grid.append({"facet_id": f["facet_id"], "name": f["name"], "color": f["color"],
                     "tag_count": f["tag_count"],
                     "cells": [{"entity_type": t, "label": ENTITY_TYPES[t], "count": counts.get(t, 0)}
                               for t in types],
                     "total": sum(counts.values())})
    return {"rows": grid, "cols": [{"key": t, "label": ENTITY_TYPES[t]} for t in types]}


# ---------------------------------------------------------------- 旧字段投影
def sync_legacy(entity_type: str, entity_id: str) -> None:
    """把统一标签投影回各模块的历史单值列，老代码不改也能按分类过滤。

    权威来源始终是 taxonomy_link；这里只是冗余投影，可随时重算。
    投影失败绝不影响主流程（独立 try 由调用方保证）。
    """
    tags = tags_of(entity_type, entity_id)

    def codes(fid: str) -> list[str]:
        return [t["code"] for t in tags if t["facet_id"] == fid]

    def names(fid: str) -> list[str]:
        return [t["name"] for t in tags if t["facet_id"] == fid]

    dom_name = names("domain")
    try:
        if entity_type == "tool":
            # tool.domain 是业务分域（mesh/geometry），不能拿应用领域覆盖；
            # 只把统一分类写进 category / tags 两个可编辑列。
            taxonomy_repo.project_tool(entity_id, ",".join(dom_name) or None,
                                       json.dumps([t["name"] for t in tags], ensure_ascii=False), now())
        elif entity_type == "skill":
            taxonomy_repo.project_skill(entity_id, json.dumps([t["name"] for t in tags], ensure_ascii=False), now())
        elif entity_type in ("memory_param", "memory_experience"):
            taxonomy_repo.project_memory(entity_type, entity_id, ",".join(dom_name),
                                       ",".join(codes("model")), ",".join(codes("object")), now())
        elif entity_type == "kb_library":
            taxonomy_repo.project_library(entity_id, dom_name[0] if dom_name else "", now())
        elif entity_type == "kb_entry":
            taxonomy_repo.project_entry(entity_id, ",".join(dom_name),
                                      ",".join(codes("model")), ",".join(codes("object")))
    except Exception:
        # 投影列缺失/表结构差异时静默跳过：统一分类本身已写入成功
        pass


def suggest(text: str, title: str = "") -> list[dict]:
    """规则建议分类（复用知识库的同义词命中，纯规则、离线、可解释）。"""
    return facets.suggest_tags(text, title)


def migrate_legacy() -> dict:
    """一次性把历史单值分类迁进统一体系（幂等，启动时调用）。

    只补空：对象已经有统一标签就不动，避免覆盖用户手工调整。
    """
    n = 0
    # 知识库：domain 名称 → domain 维度章节
    dom_tags = {t["name"]: t["tag_id"] for t in facets.list_tags("domain")}
    dom_tags.update({t["code"]: t["tag_id"] for t in facets.list_tags("domain")})
    for lib in taxonomy_repo.libraries_with_domain():
        # 粒度是「domain 维度」而非「整个库」：库可能已有其它维度关联但缺 domain
        # （历史误清场景），此时仍要按投影列把 domain 补回；已有 domain 关联则不动。
        if any(t["facet_id"] == "domain" for t in tags_of("kb_library", lib["library_id"])):
            continue
        tid = dom_tags.get(lib["domain"])
        if tid:
            add_tags("kb_library", lib["library_id"], [tid], origin="inherit"); n += 1
    # 知识条目：已有 kb_entry_tag 的同步进 taxonomy_link（保持两处一致）
    for r in taxonomy_repo.kb_entry_tags_missing_link():
        taxonomy_repo.insert_kb_entry_link(r["entry_id"], r["tag_id"], r["origin"])
        n += 1
    # 记忆：domain 文本 → 章节（同样按 domain 维度粒度补空）
    for table, et in (("memory_param", "memory_param"), ("memory_experience", "memory_experience")):
        for r in taxonomy_repo.memory_with_domain(table):
            if any(t["facet_id"] == "domain" for t in tags_of(et, r["id"])):
                continue
            tid = dom_tags.get(r["domain"])
            if tid:
                add_tags(et, r["id"], [tid], origin="inherit"); n += 1
    return {"migrated": n}


# 内置工具 / MCP 服务 / Skill / 智能体的默认归类（与原型 core.js 的 SEED 同口径）。
# 只给「认识的业务对象」补默认分类；用户自建对象不猜，留「未分类」由用户自己选。
DEFAULT_TAGS: dict[str, dict[str, list[str]]] = {
    "tool": {
        "geom.repair": ["domain:general", "discipline:geometry", "object:stage-import"],
        "mesh.import": ["domain:missile", "discipline:geometry", "object:stage-import"],
        "mesh.watertight": ["domain:missile", "discipline:mesh", "object:stage-watertight"],
        "mesh.segment": ["domain:missile", "discipline:geometry", "object:stage-part"],
        "mesh.surface": ["domain:missile", "discipline:mesh", "object:stage-surface"],
        "mesh.aniso": ["domain:missile", "discipline:mesh", "object:stage-aniso"],
        "mesh.volume": ["domain:missile", "discipline:mesh", "object:stage-volume"],
        "mesh.space": ["domain:missile", "discipline:mesh", "object:stage-volume"],
        "mesh.quality": ["domain:general", "discipline:mesh", "nature:gate"],
        "mesh.export": ["domain:general", "discipline:mesh", "object:stage-export"],
    },
    "mcp_service": {
        "svc-gridstar": ["domain:missile", "discipline:mesh", "object:stage-surface"],
    },
    "skill": {
        "sk-1": ["domain:missile", "discipline:mesh", "nature:method", "object:stage-volume"],
        "sk-2": ["domain:aircraft", "discipline:mesh", "nature:method"],
        "sk-3": ["domain:general", "nature:method"],
    },
    "agent": {
        "ag-dispatcher": ["domain:general"],
        "ag-missile": ["domain:missile", "discipline:mesh", "object:stage-volume"],
        "ag-knowledge": ["domain:general", "nature:method"],
    },
}


def seed_default_tags() -> dict:
    """给内置业务对象补默认统一分类（幂等，启动时调用）。

    补空粒度是「整个对象」：只要该对象已经挂过任何统一分类就不再动，
    避免覆盖用户手工调整。章节不存在的 tag_id 自动跳过（不同环境章节码可能不同）。
    """
    n = 0
    for et, mapping in DEFAULT_TAGS.items():
        table = ENTITY_TABLE.get(et)
        if not table:
            continue
        tbl, pk, _ = table
        for eid, tids in mapping.items():
            if not taxonomy_repo.entity_exists_row(tbl, pk, eid):
                continue
            if tags_of(et, eid):
                continue
            valid = [t for t in tids if facet_repo.tag_exists(t)]
            if valid:
                add_tags(et, eid, valid, origin="seed"); n += 1
    return {"seeded": n}
