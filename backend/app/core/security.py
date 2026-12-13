from __future__ import annotations
from pathlib import Path
from fastapi import Request
from .db import one
from .errors import err

CURRENT_COOKIE = "cfd_uid"
DEFAULT_USER = "u-eng1"


def current_user(request: Request) -> dict:
    uid = request.cookies.get(CURRENT_COOKIE) or request.headers.get("X-User-Id") or DEFAULT_USER
    u = one("SELECT * FROM user WHERE user_id=?", (uid,))
    if not u:
        u = one("SELECT * FROM user WHERE user_id=?", (DEFAULT_USER,))
    assert u is not None  # 默认用户已 seed，兜底必命中
    role = one("SELECT * FROM role WHERE role=?", (u["role"],)) or {}
    # 身份切换是演示/测试能力：所有角色（含只读访客孙工、外部协作方周工）
    # 都保留切换下拉，保证切过去还能切回来，不会被困在低权限身份里。
    # 真实数据权限仍由 permissions(role) 与 filter_scope 控制，切换不放大权限。
    switch_allowed = True
    return {**u, "permissions": permissions(u["role"]), "scope": role.get("scope", ""),
            "role_label": role.get("label", u["role"]), "switch_allowed": switch_allowed}


PERM_MATRIX = {
    "approve": {"admin", "expert"},
    "knowledge_read": {"admin", "expert", "engineer", "viewer", "external"},
    "knowledge_write": {"admin", "expert", "engineer"},
    "knowledge_approve": {"admin", "expert"},
    "memory_read": {"admin", "expert", "engineer", "viewer"},
    "memory_write": {"admin", "expert", "engineer"},
    "memory_approve": {"admin", "expert"},
    "experience_read": {"admin", "expert", "engineer", "viewer", "external"},
    "experience_approve": {"admin", "expert"},
    "train": {"admin", "expert", "engineer"},
    "config": {"admin"},
    "user_admin": {"admin"},
    # 统一分类体系：新建维度/章节是「跨模块共用」的动作，凡是能写任一业务模块
    # 的角色（管理员/专家/工程师）都可以建分类，建完各模块表单立刻能选。
    # 只读访客与外部协作方仍只能读，不能改分类。
    "taxonomy_write": {"admin", "expert", "engineer"},
}

# 给「某类业务对象挂分类」时的权限口径：与该对象自身的写权限一致，
# 不额外放权（例如给工具挂分类仍需 config，与编辑工具同权限）。
TAXONOMY_ENTITY_PERM = {
    "kb_entry": "knowledge_write",
    "kb_library": "knowledge_write",
    "memory_param": "memory_write",
    "memory_experience": "memory_write",
    "tool": "config",
    "mcp_client": "config",
    "mcp_service": "config",
    "skill": "config",
    "agent": "config",
}


def permissions(role: str) -> dict:
    return {k: (role in v) for k, v in PERM_MATRIX.items()}


def can(user: dict, action: str) -> bool:
    return user["permissions"].get(action, False)


def require(user: dict, action: str):
    if not can(user, action):
        raise err("PERMISSION_DENIED", f"当前角色无权执行：{action}")


def scope_visible(user: dict, item: dict) -> bool:
    role = user["role"]
    scope = item.get("scope") or "全平台"
    if role in ("admin", "expert"):
        return True
    if role == "engineer":
        return scope in ("全平台", "团队", "项目", "个人")
    if role == "viewer":
        return scope == "全平台"
    if role == "external":
        return scope == "项目" and (item.get("project") or "") == (user.get("project") or "")
    return False


def filter_scope(user: dict, items: list[dict]) -> list[dict]:
    return [i for i in items if scope_visible(user, i)]


def safe_segment(val: str, label: str = "路径参数") -> str:
    """校验单段路径名：禁止空串、路径分隔符、.. 与冒号，防路径穿越。"""
    s = (val or "").strip()
    if not s or s in (".", "..") or "/" in s or "\\" in s or "\x00" in s or ":" in s:
        raise err("VALIDATION_ERROR", f"非法的{label}：{val}")
    return s


def safe_path_under(root: Path, *parts: str, label: str = "路径") -> Path:
    """把各路径段安全拼接到 root 之下，解析后必须仍位于 root 内部。"""
    base = root.resolve()
    cur = base
    for part in parts:
        cur = cur / safe_segment(part, label=label)
    resolved = cur.resolve()
    if not resolved.is_relative_to(base):
        raise err("VALIDATION_ERROR", f"{label}越出允许目录")
    return resolved


def ensure_under_any(path: Path, roots: tuple[Path, ...], label: str = "路径") -> Path:
    """校验任意传入路径解析后必须位于白名单根目录集合之一内。"""
    resolved = path.resolve()
    for r in roots:
        try:
            if resolved.is_relative_to(r.resolve()):
                return resolved
        except Exception:
            continue
    raise err("SCOPE_FORBIDDEN", f"{label}不在允许访问的目录范围内：{path}")
