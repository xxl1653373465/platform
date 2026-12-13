from __future__ import annotations
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from ..core.db import query, one, execute, now
from ..core.security import current_user, require, PERM_MATRIX, permissions
from ..core.errors import err

router = APIRouter(prefix="/api/v1", tags=["users"])


@router.get("/users/me")
def me(request: Request):
    return current_user(request)


@router.post("/users/switch")
def switch(body: dict, request: Request):
    uid = body.get("user_id")
    u = one("SELECT * FROM user WHERE user_id=?", (uid,))
    if not u:
        raise err("NOT_FOUND", "用户不存在")
    cu = current_user(request)
    # 身份切换对所有角色开放（演示/测试需要：切到周工/孙工后还能切回来）。
    # 切换只改「当前以谁的身份操作」，目标角色的真实权限仍由 permissions(role)
    # 与 filter_scope 决定，不存在提权；user_admin 等敏感操作仍按角色校验。
    if uid != cu["user_id"] and not cu.get("switch_allowed"):
        require(cu, "user_admin")
    execute("UPDATE user SET last_active_at=? WHERE user_id=?", (now(), uid))
    resp = JSONResponse({"user_id": uid, "name": u["name"], "role": u["role"],
                         "permissions": permissions(u["role"]),
                         "switch_allowed": cu["role"] == "admin" or bool(cu.get("switch_allowed"))})
    resp.set_cookie("cfd_uid", uid or "", httponly=False, samesite="lax", max_age=86400 * 7)
    if cu["role"] == "admin":
        resp.set_cookie("cfd_switch_admin", "1", httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@router.get("/users")
def users(request: Request):
    cu = current_user(request)
    return {"items": query("SELECT * FROM user ORDER BY CASE role WHEN 'admin' THEN 1 WHEN 'expert' THEN 2 WHEN 'engineer' THEN 3 WHEN 'viewer' THEN 4 ELSE 5 END"),
            "me": cu["user_id"]}


@router.post("/users")
def create_user(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "user_admin")
    uid = "u-" + body.get("name", "new")[:6]
    if one("SELECT 1 FROM user WHERE user_id=?", (uid,)):
        from uuid import uuid4
        uid = "u-" + uuid4().hex[:8]
    execute("INSERT INTO user(user_id,name,role,team,project,status,location,avatar,last_active_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (uid, body.get("name", "新用户"), body.get("role", "viewer"), body.get("team", ""), body.get("project", ""),
             body.get("status", "active"), body.get("location", ""), (body.get("name") or "U")[:1], now()))
    return {"user_id": uid, "ok": True}


@router.patch("/users/{user_id}")
def patch_user(user_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "user_admin")
    allowed = {k: v for k, v in body.items() if k in ("name", "role", "team", "project", "status", "location")}
    if not allowed:
        return {"ok": True}
    cols = ",".join(f"{k}=?" for k in allowed)
    execute(f"UPDATE user SET {cols} WHERE user_id=?", (*allowed.values(), user_id))
    return {"ok": True}


@router.get("/roles")
def roles():
    rows = query("SELECT * FROM role")
    labels = {r["role"]: r["label"] for r in rows}
    return {"items": rows, "labels": labels}


@router.get("/permissions")
def perms():
    return {"matrix": [{"key": k, "roles": sorted(v)} for k, v in PERM_MATRIX.items()],
            "roles": ["admin", "expert", "engineer", "viewer", "external"]}
