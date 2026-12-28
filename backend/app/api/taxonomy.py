"""全平台统一分类体系 API（独立路由，不碰任何业务模块的既有接口）。

与 kb_facets.py 的分工
----------------------
- kb_facets.py：知识库专属的分面检索 / 视图库 / 执行期取知识（保持不动）
- 本文件：**跨模块共用**的分类读写。维度与章节的增删改在这里也能做，
  底层转调同一套 facets 服务，因此 05「分类体系」页与本接口看到的是同一份数据。

接口
----
GET    /taxonomy/facets                 维度清单（含跨模块标注数）
POST   /taxonomy/facets                 新建维度（全平台共用）
PATCH  /taxonomy/facets/{fid}           改维度
DELETE /taxonomy/facets/{fid}           删自定义维度
GET    /taxonomy/tags                   章节（tree=1 树 / 0 平铺）
POST   /taxonomy/tags                   新建章节（建完各模块表单立即可选）
PATCH  /taxonomy/tags/{tag_id}          改章节
DELETE /taxonomy/tags/{tag_id}          删章节（只解挂，不删业务对象）
GET    /taxonomy/picker                 表单选择器：一次拿全部维度+章节树
GET    /taxonomy/overview               维度 × 模块 标注矩阵
GET    /taxonomy/{etype}/{eid}/tags     某对象的分类
PUT    /taxonomy/{etype}/{eid}/tags     整体替换（表单保存）
POST   /taxonomy/{etype}/{eid}/tags     增量追加
DELETE /taxonomy/{etype}/{eid}/tags/{tag_id}  解挂一个
GET    /taxonomy/{etype}/{eid}/suggest  规则建议（按文本命中同义词）
GET    /taxonomy/tag/{tag_id}/entities  反查某章节下的对象（跨模块）
POST   /taxonomy/query                  按维度组合跨模块查对象
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core.security import current_user, require, can, scope_visible, TAXONOMY_ENTITY_PERM
from ..core.db import one
from ..core.errors import err
from ..core import events
from ..services import taxonomy
from ..services.knowledge import facets

router = APIRouter(prefix="/api/v1", tags=["taxonomy"])


def _require_entity_write(cu: dict, etype: str):
    """挂分类的权限 = 该业务对象自身的写权限，不额外放权。"""
    perm = TAXONOMY_ENTITY_PERM.get(etype)
    if not perm:
        raise err("VALIDATION_ERROR", f"未知对象类型：{etype}")
    require(cu, perm)


def _check_entity(etype: str, eid: str):
    if etype not in taxonomy.ENTITY_TYPES:
        raise err("VALIDATION_ERROR", f"未知对象类型：{etype}")
    if not taxonomy.entity_exists(etype, eid):
        raise err("NOT_FOUND", f"{taxonomy.ENTITY_TYPES[etype]}不存在：{eid}")


# ------------------------------------------------------------------ 维度
@router.get("/taxonomy/facets")
def get_facets():
    return {"items": taxonomy.list_facets()}


@router.post("/taxonomy/facets")
def add_facet(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "taxonomy_write")
    name = (body.get("name") or "").strip()
    if not name:
        raise err("VALIDATION_ERROR", "维度名称不能为空")
    r = facets.create_facet(name, body.get("description", ""), body.get("color", "#1f5fbf"),
                            bool(body.get("multi", True)))
    events.publish("taxonomy.facet.created", {"facet_id": r["facet_id"], "name": name},
                   producer="TaxonomyService")
    return r


@router.patch("/taxonomy/facets/{fid}")
def patch_facet(fid: str, body: dict, request: Request):
    require(current_user(request), "taxonomy_write")
    if not one("SELECT facet_id FROM kb_facet WHERE facet_id=?", (fid,)):
        raise err("NOT_FOUND", "维度不存在")
    return facets.update_facet(fid, body)


@router.delete("/taxonomy/facets/{fid}")
def del_facet(fid: str, request: Request):
    require(current_user(request), "taxonomy_write")
    # 内置维度同样可删（用户口径「有新增就应该有删除」）；
    # 跨模块关联清理与「重启不复活」的墓碑都在 facets.delete_facet 的事务里完成。
    if not one("SELECT facet_id FROM kb_facet WHERE facet_id=?", (fid,)):
        raise err("NOT_FOUND", "维度不存在")
    r = facets.delete_facet(fid)
    if not r.get("ok"):
        raise err("NOT_FOUND", "维度不存在")
    events.publish("taxonomy.facet.deleted", {"facet_id": fid}, producer="TaxonomyService")
    return r


# ------------------------------------------------------------------ 章节
@router.get("/taxonomy/tags")
def get_tags(facet_id: str = "", tree: int = 1):
    if tree:
        return {"items": facets.tag_tree(facet_id)}
    return {"items": facets.list_tags(facet_id)}


@router.post("/taxonomy/tags")
def add_tag(body: dict, request: Request):
    """新建分类（章节）。建完后知识库/记忆/MCP/Skill/智能体的表单立刻能选到。"""
    cu = current_user(request)
    require(cu, "taxonomy_write")
    fid = body.get("facet_id") or ""
    name = (body.get("name") or "").strip()
    if not fid or not name:
        raise err("VALIDATION_ERROR", "facet_id 与 name 必填")
    r = facets.create_tag(fid, name, body.get("code", ""), body.get("parent_id"),
                          body.get("description", ""), body.get("aliases") or [])
    if not r["ok"]:
        if r["reason"] == "CODE_EXISTS":
            raise err("CODE_EXISTS", f"该维度下已存在同短码章节：{r.get('tag_id')}")
        raise err("NOT_FOUND", "维度不存在")
    events.publish("taxonomy.tag.created", {"tag_id": r["tag_id"], "facet_id": fid, "name": name},
                   producer="TaxonomyService")
    return r


@router.patch("/taxonomy/tags/{tag_id}")
def patch_tag(tag_id: str, body: dict, request: Request):
    require(current_user(request), "taxonomy_write")
    r = facets.update_tag(tag_id, body)
    if not r["ok"]:
        if r["reason"] == "CYCLE":
            raise err("VALIDATION_ERROR", "不能把章节挂到自己或自己的子孙下面")
        raise err("NOT_FOUND", "章节不存在")
    return r


@router.delete("/taxonomy/tags/{tag_id}")
def del_tag(tag_id: str, request: Request):
    """删章节：解除所有模块的关联，业务对象本身保留（不删知识/工具/智能体）。"""
    require(current_user(request), "taxonomy_write")
    # 先确认存在再清关联；delete_tag 连带删子孙章节，按整棵子树清跨模块关联
    if not one("SELECT tag_id FROM kb_tag WHERE tag_id=?", (tag_id,)):
        raise err("NOT_FOUND", "章节不存在")
    for tid in facets.subtree_ids(tag_id):
        taxonomy.clear_tag(tid)
    r = facets.delete_tag(tag_id)
    events.publish("taxonomy.tag.deleted", {"tag_id": tag_id}, producer="TaxonomyService")
    return r


# ------------------------------------------------------------------ 选择器 / 总览
@router.get("/taxonomy/picker")
def picker(facet_id: str = ""):
    """各模块新增/编辑表单的统一分类选择器数据源。"""
    return taxonomy.picker(facet_id)


@router.get("/taxonomy/overview")
def overview():
    return taxonomy.overview()


# ------------------------------------------------------------------ 对象打标
@router.get("/taxonomy/{etype}/{eid}/tags")
def get_entity_tags(etype: str, eid: str):
    if etype not in taxonomy.ENTITY_TYPES:
        raise err("VALIDATION_ERROR", f"未知对象类型：{etype}")
    return {"items": taxonomy.tags_of(etype, eid),
            "entity_type": etype, "type_label": taxonomy.ENTITY_TYPES[etype],
            "entity_id": eid, "name": taxonomy.entity_name(etype, eid)}


@router.put("/taxonomy/{etype}/{eid}/tags")
def put_entity_tags(etype: str, eid: str, body: dict, request: Request):
    cu = current_user(request)
    _require_entity_write(cu, etype)
    _check_entity(etype, eid)
    r = taxonomy.set_tags(etype, eid, body.get("tag_ids") or [])
    events.publish("taxonomy.linked", {"entity_type": etype, "entity_id": eid,
                                       "count": r.get("count", 0)}, producer="TaxonomyService")
    return r


@router.post("/taxonomy/{etype}/{eid}/tags")
def post_entity_tags(etype: str, eid: str, body: dict, request: Request):
    cu = current_user(request)
    _require_entity_write(cu, etype)
    _check_entity(etype, eid)
    return taxonomy.add_tags(etype, eid, body.get("tag_ids") or [], body.get("origin", "manual"))


@router.delete("/taxonomy/{etype}/{eid}/tags/{tag_id}")
def del_entity_tag(etype: str, eid: str, tag_id: str, request: Request):
    cu = current_user(request)
    _require_entity_write(cu, etype)
    return taxonomy.remove_tag(etype, eid, tag_id)


@router.get("/taxonomy/{etype}/{eid}/suggest")
def suggest_entity(etype: str, eid: str, text: str = "", title: str = ""):
    """规则建议：不传 text 时自动取对象的名称/描述作为语料。"""
    if not text:
        text = taxonomy.entity_name(etype, eid)
    return {"items": taxonomy.suggest(text, title or taxonomy.entity_name(etype, eid))}


def _filter_taxonomy_entities(cu: dict, res: dict) -> dict:
    """按当前用户 RBAC 与 scope 过滤跨模块反查结果，防止只读访客/外部协作方经分类树越权窥探私有知识或记忆。"""
    if cu.get("role") in ("admin", "expert"):
        return res
    scoped_tables = {
        "kb_entry": ("knowledge_entry", "entry_id", "knowledge_read"),
        "kb_library": ("knowledge_library", "library_id", "knowledge_read"),
        "memory_param": ("memory_param", "id", "memory_read"),
        "memory_experience": ("memory_experience", "id", "memory_read"),
    }
    kept = []
    for it in (res.get("items") or []):
        et = it.get("entity_type") or ""
        spec = scoped_tables.get(et)
        if not spec:
            kept.append(it)
            continue
        tbl, pk, perm = spec
        if not can(cu, perm):
            continue
        row = one(f"SELECT scope, project FROM {tbl} WHERE {pk}=?", (it.get("entity_id") or "",))
        if not row or scope_visible(cu, row):
            kept.append(it)
    return {**res, "items": kept, "total": len(kept)}


# ------------------------------------------------------------------ 反查 / 组合查询
@router.get("/taxonomy/tag/{tag_id}/entities")
def tag_entities(tag_id: str, request: Request, entity_type: str = "", children: int = 1):
    cu = current_user(request)
    return _filter_taxonomy_entities(cu, taxonomy.entities_of(tag_id, entity_type, bool(children)))


@router.post("/taxonomy/query")
def query_entities(body: dict, request: Request):
    cu = current_user(request)
    res = taxonomy.query_entities(body.get("filters") or {}, body.get("entity_type", ""),
                                  int(body.get("limit", 200)))
    return _filter_taxonomy_entities(cu, res)
