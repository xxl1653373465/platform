"""智能体注册表 API（独立路由，不碰既有 /agent/run 等接口）。

权限：读 = 登录即可（对话选择智能体、调度器发现都需要）；
      写 = config 权限（管理员），与工具/Skill 管理同口径。

接口
----
GET    /agents/registry            智能体清单（可按 category 过滤）
GET    /agents/registry/{aid}      单个详情（含挂载展开）
POST   /agents/registry            新增智能体
PATCH  /agents/registry/{aid}      修改（内置可改）
DELETE /agents/registry/{aid}      删除（内置不可删，可停用）
GET    /agents/mountable           可挂载的工具与 Skill 实时清单（建/改智能体时用）
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from ..core import events
from ..core.security import current_user, require
from ..services import agent_registry, capability

router = APIRouter(prefix="/api/v1", tags=["agent-registry"])


@router.get("/agents/registry")
def list_registry(request: Request, category: str = "", all: int = 0):
    current_user(request)
    items = agent_registry.list_agents(category=category, enabled_only=not all)
    return {"items": items, "categories": [
        {"key": k, "label": v} for k, v in agent_registry.CATEGORY_LABELS.items()]}


@router.get("/agents/mountable")
def mountable(request: Request):
    """给「挂载能力」选择器用的实时清单：平台工具 + MCP 远程工具（按客户端分组+只读标记）+ Skill + 知识库。"""
    current_user(request)
    from ..services.agent.tool_exec import is_readonly
    from ..services.knowledge import catalog as kb_catalog
    d = capability.discover(top_tools=10000, top_skills=0, include_remote=True)
    remote_items = [{
        "id": t["tool_id"], "label": t["tool_id"],
        "client_id": t.get("client_id") or "",
        "client": t.get("client_name") or "未命名客户端",
        "readonly": bool(is_readonly(t["tool_id"])),
        "origin": "mcp",
    } for t in d.get("remote_tools") or []]
    # 按 MCP 客户端分组，便于前端一键整包勾选
    clients_map: dict[str, dict] = {}
    for rt in remote_items:
        ck = rt["client_id"] or rt["client"]
        grp = clients_map.setdefault(ck, {"client_id": rt["client_id"], "name": rt["client"], "tools": []})
        grp["tools"].append(rt)
    return {
        "tools": [{"id": t["tool_id"], "label": t.get("label") or t["tool_id"],
                   "domain": t.get("domain") or "",
                   "readonly": bool(is_readonly(t["tool_id"])),
                   "origin": "platform"}
                  for t in d.get("tools") or []],
        "remote_tools": remote_items,
        "mcp_clients": list(clients_map.values()),
        "skills": [{"id": s["skill_id"], "name": s.get("name") or s["skill_id"],
                    "domain": s.get("domain") or "",
                    "file_count": int(s.get("file_count") or 1)}
                   for s in d.get("skills") or []],
        "libraries": [{"id": lib["library_id"], "name": lib["name"],
                       "domain": lib.get("domain") or "",
                       "entries": lib.get("entries", 0),
                       "chunks": lib.get("chunks", 0)}
                      for lib in kb_catalog.library_catalog()],
    }


@router.get("/agents/registry/{aid}")
def get_registry(aid: str, request: Request):
    current_user(request)
    a = agent_registry.get_agent(aid)
    if not a:
        from ..core.errors import err
        raise err("NOT_FOUND", "智能体不存在")
    return a


@router.post("/agents/registry")
def add_registry(body: dict, request: Request):
    require(current_user(request), "config")
    aid = agent_registry.save_agent(body)
    # v3.22 #68：广播注册表变更 → 智能问答页的 Agent 下拉实时刷新，
    # 用户新增完智能体切到问答页就能选（不必手动刷新浏览器）。
    events.publish("agent.registry.changed",
                   {"agent_id": aid, "action": "created"}, producer="AgentRegistry")
    return {"agent_id": aid}


@router.patch("/agents/registry/{aid}")
def edit_registry(aid: str, body: dict, request: Request):
    require(current_user(request), "config")
    agent_registry.save_agent(body, agent_id=aid)
    events.publish("agent.registry.changed",
                   {"agent_id": aid, "action": "updated"}, producer="AgentRegistry")
    return {"ok": True}


@router.delete("/agents/registry/{aid}")
def remove_registry(aid: str, request: Request):
    require(current_user(request), "config")
    agent_registry.delete_agent(aid)
    events.publish("agent.registry.changed",
                   {"agent_id": aid, "action": "deleted"}, producer="AgentRegistry")
    return {"ok": True}
