from __future__ import annotations
from fastapi import APIRouter, Request
from ..core.security import current_user, require, filter_scope
from ..core.db import uid
from ..core.errors import err
from ..core import events
from ..services import approvals
from ..repo import memory_repo

router = APIRouter(prefix="/api/v1", tags=["memory"])


@router.get("/memory/params")
def params(scope: str = "", *, request: Request):
    cu = current_user(request)
    require(cu, "memory_read")
    return {"items": _with_tags("memory_param", filter_scope(cu, memory_repo.list_params(scope)), "id")}


def _with_tags(etype: str, rows: list[dict], pk: str) -> list[dict]:
    """给列表补统一分类标签（独立 try：分类层异常不影响记忆读取）。"""
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many(etype, [r[pk] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["facet_tags"] = ft.get(r[pk], [])
    return rows


@router.post("/memory/params")
def add_param(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    pid = uid("mp-")
    memory_repo.add_param(
        pid, key=body.get("key", ""), value=str(body.get("value", "")),
        scope=body.get("scope", "全平台"), source_task=body.get("source_task", ""),
        confidence=float(body.get("confidence", 0.8)),
        domain=body.get("domain", ""), model=body.get("model", ""), part=body.get("part", ""),
        owner=cu["name"], team=cu.get("team", ""), project=cu.get("project", ""))
    # 统一分类：提交时即可选全平台共用章节（与知识库/MCP/Skill/智能体同一套）
    _apply_tags("memory_param", pid, body)
    return {"id": pid, "status": "pending_approval", "uid": approvals.create_pending(
        "memory", title="参数记忆：" + body.get("key", ""), summary=f"{body.get('key')} = {body.get('value')}",
        source="记忆提交", scope=body.get("scope", "全平台"), submitter=cu["name"], rule="新参数需审核后发布",
        type_="param", target=pid, tag_ids=body.get("tag_ids") or [])["uid"]}


def _apply_tags(etype: str, eid: str, body: dict) -> None:
    """把表单选的统一分类落到关联表。独立 try：分类失败不影响记忆本身提交。"""
    ids = body.get("tag_ids")
    if ids is None:
        return
    try:
        from ..services import taxonomy
        taxonomy.set_tags(etype, eid, ids if isinstance(ids, list) else [])
    except Exception:
        pass


@router.patch("/memory/params/{pid}")
def edit_param(pid: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    memory_repo.update_param(pid, body)
    _apply_tags("memory_param", pid, body)
    return {"ok": True}


@router.delete("/memory/params/{pid}")
def forget(pid: str, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    memory_repo.delete_param(pid)
    # 若该参数仍在待审批队列中，同步撤回孤儿待审项，防止治理页残留指向不存在参数的卡片
    try:
        from ..repo import approval_repo
        for ap in approval_repo.list_items("memory", "pending"):
            if ap.get("type") == "param" and ap.get("target") == pid:
                approval_repo.clear_staged(ap["uid"])
                approval_repo.delete_item(ap["uid"])
    except Exception:
        pass
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("memory_param", pid)
    except Exception:
        pass
    events.publish("memory.forgotten", {"id": pid}, producer="MemoryService")
    return {"ok": True}


@router.get("/memory/experiences")
def experiences(request: Request):
    cu = current_user(request)
    require(cu, "memory_read")
    return {"items": _with_tags("memory_experience",
                                filter_scope(cu, memory_repo.list_experiences()), "id")}


@router.post("/memory/experiences")
def add_experience(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    a = approvals.create_pending("memory", title=body.get("title", "新经验"), summary=body.get("statement", ""),
                                 tags=["经验"], source=body.get("evidence", "记忆提交"), scope=body.get("scope", "项目"),
                                 submitter=cu["name"], rule="新经验需审核后发布", type_="experience", target="memory",
                                 domain=body.get("domain", ""), model=body.get("model", ""), part=body.get("part", ""),
                                 tag_ids=body.get("tag_ids") or [])
    return {"status": "pending_approval", "uid": a["uid"]}


@router.patch("/memory/experiences/{eid}")
def edit_experience(eid: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    memory_repo.update_experience(eid, body)
    _apply_tags("memory_experience", eid, body)
    return {"ok": True}


@router.delete("/memory/experiences/{eid}")
def forget_experience(eid: str, request: Request):
    """删除经验记忆（卡片「删除」）。与参数遗忘同口径：清分类关联 + 广播事件，
    智能体下一轮检索立刻看不到它。已升级为知识的经验不受影响（知识是另一份对象）。"""
    cu = current_user(request)
    require(cu, "memory_write")
    row = memory_repo.get_experience(eid)
    if not row:
        raise err("NOT_FOUND", "经验记忆不存在")
    memory_repo.delete_experience(eid)
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("memory_experience", eid)
    except Exception:
        pass
    events.publish("memory.forgotten", {"id": eid, "kind": "experience", "title": row.get("title")},
                   producer="MemoryService")
    return {"ok": True, "id": eid}


@router.post("/memory/experiences/{eid}/promote")
def promote(eid: str, body: dict | None = None, *, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_approve")
    return approvals.promote(eid, bool((body or {}).get("force")), cu["name"])


@router.get("/memory/ledger")
def ledger(request: Request):
    cu = current_user(request)
    require(cu, "memory_read")
    return {"items": filter_scope(cu, memory_repo.list_ledger())}


@router.post("/memory/ledger/{task_id}/experience")
def ledger_experience(task_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "memory_write")
    a = approvals.create_pending("memory", title=body.get("title", "任务台账沉淀"), summary=body.get("lesson", ""),
                                 tags=["台账"], source=f"任务 {task_id}", scope="项目", submitter=cu["name"],
                                 rule="任务结论沉淀需审核", type_="experience", target="memory")
    return {"uid": a["uid"]}
