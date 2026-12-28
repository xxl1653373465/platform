from __future__ import annotations
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from ..core.security import current_user, require, filter_scope, can, err
from ..services import approvals as svc
from ..repo import approval_repo

router = APIRouter(prefix="/api/v1", tags=["approvals"])


def _perm_for_module(mod: str | None) -> str:
    return {
        "knowledge": "knowledge_approve",
        "experience": "experience_approve",
        "memory": "memory_approve",
    }.get(mod or "", "memory_approve")


def _out(a: dict) -> dict:
    return {**a, "tags": svc.parse_tags_safe(a.get("tags")), "movedFrom": a.get("moved_from"),
            "convert": ({"from": a["convert_from"], "entryId": a.get("convert_entry_id"),
                         "experienceId": a.get("convert_experience_id")} if a.get("convert_from") else None)}


@router.get("/approvals")
def list_approvals(module: str | None = None, status: str = "pending", *, request: Request):
    cu = current_user(request)
    return {"items": [_out(a) for a in filter_scope(cu, approval_repo.list_items(module, status))]}


@router.get("/approvals/stats")
def stats():
    return svc.stats()


@router.post("/approvals")
def create(body: dict, request: Request):
    cu = current_user(request)
    module = body.get("module") or ("knowledge" if body.get("type") != "memory" else "memory")
    require(cu, "knowledge_write" if module == "knowledge" else "memory_write")
    target = body.get("target") or ("lib-mesh" if module == "knowledge" else "memory")
    r = svc.create_pending(module, title=body.get("title", "对话沉淀"),
                           summary=body.get("summary", ""), tags=body.get("tags") or [],
                           source=body.get("source", "智能问答对话沉淀"), scope=body.get("scope", "全平台"),
                           submitter=cu["name"], rule=body.get("rule", ""), domain=body.get("domain", ""),
                           model=body.get("model", ""), part=body.get("part", ""), target=target,
                           type_="experience" if module == "memory" else "knowledge")
    if body.get("card_id"):
        approval_repo.mark_card_pending(body["card_id"])
    return r


@router.post("/approvals/{uid}/approve")
def approve(uid: str, request: Request):
    cu = current_user(request)
    require(cu, _perm_for_module(approval_repo.get_module(uid)))
    return svc.approve(uid, cu["name"])


@router.post("/approvals/{uid}/reject")
def reject(uid: str, body: dict, request: Request):
    cu = current_user(request)
    mod = approval_repo.get_module(uid)
    require(cu, _perm_for_module(mod))
    return svc.reject(uid, body.get("reason", ""), cu["name"])


@router.delete("/approvals/{uid}")
def delete(uid: str, request: Request):
    """删除待审卡片（用户口径：「待审知识卡片应该可以删除」）。

    与「驳回」不同：驳回保留记录并要求理由，删除是把这条待审项彻底移除
    （用于清理误采集 / 无价值的卡片）。仅允许删除仍在待审的项，已批准/已驳回
    的历史记录不可删，避免破坏审计链。权限与批准同口径。
    """
    cu = current_user(request)
    a = approval_repo.get_item(uid)
    if not a:
        raise err("NOT_FOUND", "待审项不存在")
    perm = {"knowledge": "knowledge_approve", "memory": "memory_approve",
            "experience": "experience_approve"}.get(a["module"], "approve")
    # 审批人可删任意待审项；**提交人可撤回自己提交的那条**。
    # 工程师没有 *_approve 权限，但对话沉淀 / 记忆提交都是他自己发起的，
    # 只认审批权就会出现「看得到卡片却删不掉」。
    sub = a.get("submitter") or ""
    mine = bool(sub) and sub in (cu.get("name"), cu.get("user_id"))
    if not (can(cu, perm) or mine):
        raise err("PERMISSION_DENIED", "只有审批人或该卡片的提交人可以删除待审项")
    r = svc.delete_pending(uid, cu["name"])
    if not r.get("ok"):
        raise err(r.get("reason", "VALIDATION_ERROR"), r.get("message", "删除失败"))
    return r


@router.post("/approvals/{uid}/edit")
def edit(uid: str, body: dict, request: Request):
    cu = current_user(request)
    mod = approval_repo.get_module(uid)
    require(cu, _perm_for_module(mod))
    return svc.edit(uid, body)


@router.post("/approvals/{uid}/transfer")
def transfer(uid: str, body: dict, request: Request):
    cu = current_user(request)
    mod = approval_repo.get_module(uid)
    require(cu, _perm_for_module(mod))
    res = svc.transfer(uid, body.get("target_module", "memory"), bool(body.get("force")), cu["name"])
    if not res.get("ok"):
        return JSONResponse({**res, "error": {"code": res.get("code", "DUPLICATE_FOUND"), "message": "目标模块存在相似条目"}},
                            status_code=409)
    return res


@router.post("/dedup/check")
def dedup(body: dict):
    dups = svc.dedup(body.get("module", "knowledge"), body.get("title", ""), body.get("text", ""), body.get("exclude_id"))
    return {"duplicates": dups, "threshold": 0.55}


@router.get("/capture/cards")
def capture_cards(session_id: str = ""):
    return {"items": approval_repo.list_cards(session_id)}
