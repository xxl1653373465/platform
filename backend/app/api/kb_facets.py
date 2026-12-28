"""知识库多维分面 API。

独立路由文件，与既有 knowledge.py 并存、互不影响：
- knowledge.py 继续负责「库 / 条目 / 入库 / 检索」
- 本文件只负责「维度 / 章节 / 打标 / 视图库 / 执行期取知识」

这样改动分类体系时不需要碰入库与检索代码，满足解耦要求。
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core.security import current_user, require, filter_scope
from ..core.db import one, query
from ..core.errors import err
from ..core import events
from ..services.knowledge import facets

router = APIRouter(prefix="/api/v1", tags=["kb-facets"])


# ------------------------------------------------------------------ 维度
@router.get("/kb/facets")
def get_facets():
    """全部维度 + 每维标签数/条目数。界面顶部维度切换条用。"""
    return {"items": facets.list_facets()}


@router.post("/kb/facets")
def add_facet(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    name = (body.get("name") or "").strip()
    if not name:
        raise err("VALIDATION_ERROR", "维度名称不能为空")
    r = facets.create_facet(name, body.get("description", ""), body.get("color", "#1f5fbf"),
                            bool(body.get("multi", True)))
    events.publish("knowledge.facet.created", {"facet_id": r["facet_id"], "name": name},
                   producer="KnowledgeService")
    return r


@router.patch("/kb/facets/{fid}")
def patch_facet(fid: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    if not one("SELECT facet_id FROM kb_facet WHERE facet_id=?", (fid,)):
        raise err("NOT_FOUND", "维度不存在")
    return facets.update_facet(fid, body)


@router.delete("/kb/facets/{fid}")
def remove_facet(fid: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    # 用户口径「有新增就应该有删除」：内置维度（应用领域/学科方向…）同样可删。
    # 跨模块关联与墓碑由 facets.delete_facet 在同一事务里一并处理。
    if not one("SELECT facet_id FROM kb_facet WHERE facet_id=?", (fid,)):
        raise err("NOT_FOUND", "维度不存在")
    r = facets.delete_facet(fid)
    if not r.get("ok"):
        raise err("NOT_FOUND", "维度不存在")
    return r


# ------------------------------------------------------------------ 章节（标签）
@router.get("/kb/tags")
def get_tags(facet_id: str = "", tree: int = 1):
    """tree=1 返回章节树（含子树条目数），tree=0 返回平铺列表。"""
    if tree:
        return {"items": facets.tag_tree(facet_id)}
    return {"items": facets.list_tags(facet_id)}


@router.post("/kb/tags")
def add_tag(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    fid = body.get("facet_id") or ""
    name = (body.get("name") or "").strip()
    if not fid or not name:
        raise err("VALIDATION_ERROR", "facet_id 与 name 必填")
    r = facets.create_tag(fid, name, body.get("code", ""), body.get("parent_id"),
                          body.get("description", ""), body.get("aliases") or [])
    if not r["ok"]:
        if r["reason"] == "CODE_EXISTS":
            raise err("CODE_EXISTS", f"该维度下已存在同名短码：{body.get('code')}")
        raise err("NOT_FOUND", "维度不存在")
    return r


@router.patch("/kb/tags/{tag_id}")
def patch_tag(tag_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    r = facets.update_tag(tag_id, body)
    if not r["ok"]:
        if r["reason"] == "CYCLE":
            raise err("VALIDATION_ERROR", "不能把章节挂到自己或自己的子孙下面")
        raise err("NOT_FOUND", "章节不存在")
    return r


@router.delete("/kb/tags/{tag_id}")
def remove_tag(tag_id: str, request: Request):
    """删章节只解挂标签，知识条目本身保留，不会误删知识。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    # 先确认章节存在，再清关联（避免对不存在的 id 白清一遍）
    if not one("SELECT tag_id FROM kb_tag WHERE tag_id=?", (tag_id,)):
        raise err("NOT_FOUND", "章节不存在")
    # 同一套章节被多个模块共用，删章节要解除全部模块的关联（对象本身保留）。
    # delete_tag 会连带删子孙章节，所以按整棵子树清，不能只清父章节。
    from ..services import taxonomy
    for tid in facets.subtree_ids(tag_id):
        taxonomy.clear_tag(tid)
    return facets.delete_tag(tag_id)


# ------------------------------------------------------------------ 条目打标
@router.get("/kb/entries/{entry_id}/tags")
def get_entry_tags(entry_id: str):
    return {"items": facets.entry_tags(entry_id)}


@router.put("/kb/entries/{entry_id}/tags")
def put_entry_tags(entry_id: str, body: dict, request: Request):
    """整体替换条目的分类（界面「编辑分类」保存）。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    if not one("SELECT entry_id FROM knowledge_entry WHERE entry_id=?", (entry_id,)):
        raise err("NOT_FOUND", "条目不存在")
    # 走统一分类入口：同时写 kb_entry_tag（分面检索）与 taxonomy_link（跨模块反查）
    from ..services import taxonomy
    return taxonomy.set_tags("kb_entry", entry_id, body.get("tag_ids") or [])


@router.post("/kb/entries/{entry_id}/tags")
def post_entry_tags(entry_id: str, body: dict, request: Request):
    """增量追加分类（自动打标采纳）：统一走 taxonomy 同步双表。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    from ..services import taxonomy
    return taxonomy.add_tags("kb_entry", entry_id, body.get("tag_ids") or [], body.get("origin", "manual"))


@router.delete("/kb/entries/{entry_id}/tags/{tag_id}")
def del_entry_tag(entry_id: str, tag_id: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    from ..services import taxonomy
    return taxonomy.remove_tag("kb_entry", entry_id, tag_id)


@router.post("/kb/suggest")
def suggest(body: dict, request: Request):
    """规则自动打标建议：传文本返回命中的标签与证据词。

    纯规则、可离线、可解释；不消耗 LLM。
    """
    current_user(request)
    return {"items": facets.suggest_tags(body.get("text", ""), body.get("title", ""))}


@router.post("/kb/entries/{entry_id}/auto-tag")
def auto_tag(entry_id: str, body: dict | None = None, *, request: Request):
    """对已入库条目跑一次自动打标。

    body.apply=true 直接落标签；否则只返回建议供人工确认（默认，符合 HITL）。
    """
    cu = current_user(request)
    require(cu, "knowledge_write")
    e = one("SELECT * FROM knowledge_entry WHERE entry_id=?", (entry_id,))
    if not e:
        raise err("NOT_FOUND", "条目不存在")
    # 优先按条目绑定的 file_id 查该文件首块，避免多文件库拿错第一个文件的正文
    chunk: dict = {}
    if e.get("file_id"):
        chunk = one("SELECT text FROM kb_chunk WHERE file_id=? ORDER BY seq LIMIT 1", (e["file_id"],)) or {}
    elif (e.get("source") or "").startswith("上传文件："):
        fname = (e.get("source") or "")[len("上传文件："):].strip()
        chunk = one("""SELECT c.text FROM kb_chunk c JOIN ingest_file f ON f.file_id=c.file_id
                       WHERE f.library_id=? AND f.file_name=? AND c.seq=0 LIMIT 1""",
                    (e["library_id"], fname)) or {}
    sug = facets.suggest_tags(chunk.get("text", "") or e.get("summary", ""), e.get("title", ""))
    if (body or {}).get("apply"):
        from ..services import taxonomy
        taxonomy.add_tags("kb_entry", entry_id, [s["tag_id"] for s in sug], origin="auto")
    return {"items": sug, "applied": bool((body or {}).get("apply"))}


# ------------------------------------------------------------------ 视图库
@router.get("/kb/views")
def get_views():
    """视图库列表（成功经验库 / 失败教训库 / 学科库 …），含实时条目数。"""
    return {"items": facets.list_views()}


@router.post("/kb/views")
def add_view(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    name = (body.get("name") or "").strip()
    if not name:
        raise err("VALIDATION_ERROR", "视图名称不能为空")
    return facets.create_view(name, body.get("filters") or {}, body.get("description", ""),
                              body.get("color", "#1f5fbf"))


@router.patch("/kb/views/{vid}")
def patch_view(vid: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    if not one("SELECT view_id FROM kb_view WHERE view_id=?", (vid,)):
        raise err("NOT_FOUND", "视图不存在")
    return facets.update_view(vid, body)


@router.delete("/kb/views/{vid}")
def del_view(vid: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    return facets.delete_view(vid)


@router.get("/kb/views/{vid}/entries")
def view_items(vid: str, request: Request, search: str = "", limit: int = 200):
    cu = current_user(request)
    require(cu, "knowledge_read")
    res = facets.view_entries(vid, search, limit)
    vis = filter_scope(cu, res.get("items") or [])
    return {**res, "items": vis, "total": len(vis)}


@router.post("/kb/query")
def query_by_facets(body: dict, request: Request):
    """按任意维度组合查条目（同维 OR、跨维 AND），不依赖预建视图。"""
    cu = current_user(request)
    require(cu, "knowledge_read")
    ids = facets._view_entry_ids(body.get("filters") or {}, limit=int(body.get("limit", 200)))
    if not ids:
        return {"items": [], "total": 0}
    ph = ",".join("?" * len(ids))
    items = filter_scope(cu, query(f"SELECT * FROM knowledge_entry WHERE entry_id IN ({ph}) ORDER BY updated_at DESC", ids))
    for e in items:
        e["facets"] = facets.entry_tags(e["entry_id"])
    return {"items": items, "total": len(items)}


@router.get("/kb/matrix")
def matrix():
    """领域 × 性质 交叉统计，供「分类总览」看哪个领域缺哪类知识。"""
    return facets.facet_matrix()


# ------------------------------------------------------------------ 执行期入口
@router.post("/kb/resolve")
def resolve(body: dict, request: Request):
    """执行期取知识：按 领域/数模/部件/缺陷/阶段 返回分组好的方法/经验/参数/判据。

    02A 处理单子、02 数模流程、编排的「知识注入」节点统一调这个接口，
    执行层不需要理解标签体系。
    """
    cu = current_user(request)
    require(cu, "knowledge_read")
    q_txt = body.get("query_text") or body.get("query") or ""
    lib_ids = body.get("library_ids") or None
    res = facets.resolve_for(
        body.get("domain", ""),
        body.get("model", ""),
        body.get("part", ""),
        body.get("defect", ""),
        body.get("stage", ""),
        body.get("nature"),
        int(body.get("limit", 8)),
        query_text=q_txt,
        library_ids=lib_ids,
    )
    if cu.get("role") not in ("admin", "expert"):
        groups = {k: filter_scope(cu, v) for k, v in (res.get("groups") or {}).items()}
        res = {**res, "groups": groups, "total": sum(len(v) for v in groups.values())}
    return res
