from __future__ import annotations
import json, re
from fastapi import APIRouter, File, Form, Request, UploadFile
from ..core.security import current_user, require
from ..core.db import uid
from ..core.errors import err
from ..core import events
from ..services import mcp_bridge, llm, skill_pkg
from ..repo import tool_repo

router = APIRouter(prefix="/api/v1", tags=["tools"])


@router.get("/tools")
def tools(domain: str = ""):
    rows = tool_repo.list_tools(domain)
    svc = tool_repo.get_service("gridstar") or {}
    # 统一分类标签（跨模块共用章节），单独字段不覆盖既有 category/tags
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("tool", [r["tool_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["schema"] = json.loads(r.get("schema_json") or "{}")
        r["available"] = bool(r["enabled"]) and svc.get("status") == "connected"
        r["facet_tags"] = ft.get(r["tool_id"], [])
    return {"items": rows}


@router.post("/tools/{tool_id}/enable")
def toggle(tool_id: str, body: dict | None = None, *, request: Request):
    cu = current_user(request)
    require(cu, "config")
    t = tool_repo.get_tool(tool_id)
    if not t:
        raise err("NOT_FOUND", "工具不存在")
    enabled = 0 if t["enabled"] else 1
    if body and "enabled" in body:
        enabled = 1 if body["enabled"] else 0
    tool_repo.set_tool_enabled(tool_id, enabled)
    return {"tool_id": tool_id, "enabled": bool(enabled)}


@router.get("/tools/{tool_id}/schema")
def schema(tool_id: str):
    t = tool_repo.get_tool(tool_id)
    if not t:
        raise err("NOT_FOUND", "工具不存在")
    return {"tool_id": tool_id, "schema": json.loads(t.get("schema_json") or "{}")}


@router.post("/tools")
def create_tool(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    svc = tool_repo.get_mcp_service(body.get("mcp_service_id"))
    if not svc:
        raise err("NOT_FOUND", "MCP 服务不存在")
    if svc["status"] != "published":
        raise err("MCP_NOT_PUBLISHED", "所选 MCP 服务为草稿，发布后才能创建工具")
    tid = body.get("tool_id") or ("tool." + uid()[:6])
    tool_repo.insert_tool(tid, body.get("label", tid), body.get("domain", "mesh"), svc["service_id"],
                          body.get("description", ""), json.dumps(body.get("schema") or {}, ensure_ascii=False))
    # 统一分类：新建时直接选全平台共用章节（tag_ids），不传则不挂
    _apply_tags("tool", tid, body)
    return {"tool_id": tid, "ok": True}


def _apply_tags(etype: str, eid: str, body: dict) -> None:
    """把表单选的统一分类落到关联表。独立 try：分类失败不影响对象本身创建。"""
    ids = body.get("tag_ids")
    if ids is None:
        return
    try:
        from ..services import taxonomy
        taxonomy.set_tags(etype, eid, ids if isinstance(ids, list) else [])
    except Exception:
        pass


@router.post("/tools/ai-write")
def ai_write(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    label = body.get("label", "")
    domain = body.get("domain", "mesh")
    prompt = ("为 CFD 网格平台的新工具生成描述与 JSON Schema。只输出 JSON：{description,schema,notes}。"
              f"工具中文名：{label}；业务域：{domain}；补充：{body.get('description','')}")
    try:
        r = llm.chat([{"role": "user", "content": prompt}], temperature=0.2, max_tokens=700, json_mode=True)
        data = json.loads(r["content"])
        return {"draft": data, "model": r.get("model"), "latency_ms": r.get("latency_ms")}
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"AI 帮写失败：{exc}") from exc


@router.post("/mcp/clients/probe")
def probe_client(body: dict, request: Request):
    """注册前试连探测：输入端口号 / IP:端口 / URL 即可先扫描连通性与工具数，不落库。"""
    cu = current_user(request)
    require(cu, "config")
    r = mcp_bridge.probe_tools(
        body.get("endpoint", ""),
        body.get("transport", "auto"),
        body.get("auth", "none"),
        body.get("token", ""),
    )
    preview = [t.get("name", "") for t in (r.get("tools") or [])[:15] if isinstance(t, dict)]
    return {
        "status": r["status"], "endpoint": r["endpoint"], "transport": r["transport"],
        "tools_count": r["tools_count"], "tools_preview": preview,
        "latency_ms": r["latency_ms"], "error": r["error"],
    }


@router.post("/mcp/clients")
def register_client(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    r = mcp_bridge.register_client(body.get("name", "MCP 客户端"), body.get("endpoint", ""),
                                   body.get("transport", "sse"), body.get("auth", "none"), body.get("token", ""))
    # v3.24 #70 描述与启用开关（原型客户端卡片同款字段）。注册时不启用 = 立刻停用，
    # capability.list_remote_tools 会跳过它，远程工具不进能力清单。
    tool_repo.update_client_register(r["client_id"], body.get("description", ""),
                                     0 if body.get("enabled") in (0, False, "0") else 1)
    _apply_tags("mcp_client", r["client_id"], body)
    events.publish("service.status_changed", {"service_id": "mcp:" + r["client_id"], "status": r["status"]},
                   producer="MCPBridge")
    return r


@router.post("/mcp/clients/import")
def import_clients(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    cfg = body.get("mcpServers") or body
    out = []
    for name, spec in (cfg.items() if isinstance(cfg, dict) else []):
        ep = spec.get("url") or spec.get("endpoint") or spec.get("command") or ""
        transport = "stdio" if spec.get("command") else ("sse" if ep.endswith("/sse") else "http")
        out.append(mcp_bridge.register_client(name, ep, transport, "bearer" if spec.get("headers") else "none",
                                              json.dumps(spec.get("headers") or {})))
    return {"items": out}


@router.get("/mcp/clients")
def clients(request: Request):
    current_user(request)
    rows = tool_repo.list_clients()
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("mcp_client", [r["client_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        # 凭据脱敏：避免前端明文暴露 MCP token（与 llm_provider.api_key 同口径）
        has_tok = bool((r.get("token") or "").strip())
        r["has_token"] = has_tok
        r["token"] = "********" if has_tok else ""
        r["tools"] = json.loads(r.get("discovered_tools_json") or "[]")
        r["facet_tags"] = ft.get(r["client_id"], [])
        # v3.24 #70 卡片要用的真实字段：启用态 + 逐工具停用名单 + 每个工具的 enabled。
        # 老数据无 enabled 列时按启用处理，避免迁移把既有客户端误判成停用。
        if r.get("enabled") is None:
            r["enabled"] = 1
        try:
            off = set(json.loads(r.get("disabled_tools_json") or "[]"))
        except Exception:
            off = set()
        r["disabled_tools"] = sorted(off)
        from ..services.agent.tool_exec import is_readonly
        for t in r["tools"]:
            if isinstance(t, dict):
                t["enabled"] = 0 if t.get("name") in off else 1
                t["readonly"] = bool(is_readonly(t.get("name") or ""))
        r["tools_enabled"] = sum(1 for t in r["tools"] if isinstance(t, dict) and t.get("enabled"))
    return {"items": rows}


@router.post("/mcp/clients/{cid}/test")
def test_client(cid: str, request: Request):
    # 测试连接仅探测并刷新当前客户端状态，不再通过 register_client 重复插入「·测试」脏记录。
    cu = current_user(request)
    require(cu, "config")
    c = tool_repo.get_client(cid)
    if not c:
        raise err("NOT_FOUND", "客户端不存在")
    r = mcp_bridge.probe_tools(c["endpoint"], c["transport"], c.get("auth") or "none", c.get("token") or "")
    tool_repo.update_client_test(cid, r["status"], r["tools_count"],
                                 json.dumps(r["tools"], ensure_ascii=False), r["error"])
    return {**r, "client_id": cid, "name": c["name"]}


@router.post("/mcp/clients/{cid}/stop")
def stop_client(cid: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    tool_repo.stop_client(cid)
    return {"status": "stopped"}


@router.post("/mcp/services")
def create_service(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    sid = uid("svc-")
    tool_repo.insert_service(sid, body.get("name", "MCP 服务"), body.get("endpoint", ""),
                             body.get("domain", "mesh"), body.get("version", "1.0.0"))
    _apply_tags("mcp_service", sid, body)
    return {"service_id": sid, "status": "draft"}


@router.get("/mcp/services")
def mcp_services():
    rows = tool_repo.list_services()
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("mcp_service", [r["service_id"] for r in rows])
    except Exception:
        ft = {}
    # v3.24 #70 卡片要显示「挂了几个工具」，直接按 tool.mcp_service_id 真实统计，
    # 不在前端再算一遍（两套 id 不同名的坑见 tools.js 注释）。
    cnt = {r["mcp_service_id"]: r["n"] for r in tool_repo.count_tools_by_service()}
    for r in rows:
        r["facet_tags"] = ft.get(r["service_id"], [])
        r["tools_count"] = cnt.get(r["service_id"], 0)
    return {"items": rows}


@router.patch("/mcp/clients/{cid}")
def edit_client(cid: str, body: dict, request: Request):
    """改 MCP 客户端：名称 / 描述 / 启用开关 / 统一分类。

    v3.24 #70 补 enabled 与 description（原型客户端卡片同款）。
    enabled=0 时 capability.list_remote_tools 直接跳过该客户端 → 远程工具立刻退出能力清单，
    这是真实生效的开关，不是前端摆设。端点/鉴权改动仍请重新注册（避免半连接态）。
    """
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.client_exists(cid):
        raise err("NOT_FOUND", "客户端不存在")
    fields = {}
    if body.get("name"):
        fields["name"] = body["name"]
    if "description" in body:
        fields["description"] = body.get("description") or ""
    if "enabled" in body:
        fields["enabled"] = 0 if body["enabled"] in (0, False, "0") else 1
    tool_repo.update_client(cid, fields)
    _apply_tags("mcp_client", cid, body)
    return {"ok": True}


@router.post("/mcp/clients/{cid}/tools/toggle")
def toggle_client_tool(cid: str, body: dict, request: Request):
    """单个或批量远程工具启停（兼容单工具 name 与批量 names 数组）。

    停用只写 disabled_tools_json 名单，不动 discovered_tools_json（发现结果保留），
    因此重新启用不需要再连一次服务端。capability.list_remote_tools 按名单剔除，
    智能体下一轮真的发现不到该工具。
    """
    cu = current_user(request)
    require(cu, "config")
    c = tool_repo.get_client(cid)
    if not c:
        raise err("NOT_FOUND", "客户端不存在")
    raw_names = body.get("names")
    if isinstance(raw_names, list) and raw_names:
        names = [str(x).strip() for x in raw_names if str(x).strip()]
    else:
        one_name = (body.get("name") or "").strip()
        names = [one_name] if one_name else []
    if not names:
        raise err("VALIDATION_ERROR", "缺少工具名 name 或 names")
    try:
        off = set(json.loads(c.get("disabled_tools_json") or "[]"))
    except Exception:
        off = set()
    on = body.get("enabled") not in (0, False, "0")
    for nm in names:
        if on:
            off.discard(nm)
        else:
            off.add(nm)
    sorted_off = sorted(off)
    tool_repo.set_client_disabled_tools(cid, json.dumps(sorted_off, ensure_ascii=False))
    events.publish("mcp.client.changed", {"client_id": cid, "action": "tools_toggled"}, producer="MCPBridge")
    return {"ok": True, "name": names[0], "names": names, "enabled": 1 if on else 0,
            "disabled_count": len(sorted_off), "disabled_tools": sorted_off}


@router.delete("/mcp/clients/{cid}")
def remove_client(cid: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.client_exists(cid):
        raise err("NOT_FOUND", "客户端不存在")
    tool_repo.delete_client(cid)
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("mcp_client", cid)
    except Exception:
        pass
    return {"ok": True}


@router.patch("/mcp/services/{sid}")
def edit_mcp_service(sid: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.service_exists(sid):
        raise err("NOT_FOUND", "MCP 服务不存在")
    allowed = {k: v for k, v in body.items() if k in ("name", "endpoint", "domain", "version")}
    tool_repo.update_service(sid, allowed)
    _apply_tags("mcp_service", sid, body)
    return {"ok": True}


@router.delete("/mcp/services/{sid}")
def remove_mcp_service(sid: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.service_exists(sid):
        raise err("NOT_FOUND", "MCP 服务不存在")
    if tool_repo.tool_of_service(sid):
        raise err("VALIDATION_ERROR", "该服务下仍有工具，请先删除或改挂工具")
    tool_repo.delete_service(sid)
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("mcp_service", sid)
    except Exception:
        pass
    return {"ok": True}


@router.post("/mcp/services/{sid}/publish")
def publish(sid: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    tool_repo.publish_service(sid)
    return {"service_id": sid, "status": "published"}


@router.get("/mcp/logs")
def logs(limit: int = 80):
    return {"items": tool_repo.list_logs(limit)}


@router.patch("/tools/{tool_id}")
def edit_tool(tool_id: str, body: dict, request: Request):
    """编辑工具：名称/描述/分类/标签/Schema/启停。改完智能体下一轮即可见。"""
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.tool_exists(tool_id):
        raise err("NOT_FOUND", "工具不存在")
    allowed = {k: v for k, v in body.items()
               if k in ("label", "description", "domain", "category", "remote_name")}
    if "tags" in body:
        allowed["tags"] = json.dumps(body["tags"] or [], ensure_ascii=False)
    if "schema" in body:
        allowed["schema_json"] = json.dumps(body["schema"] or {}, ensure_ascii=False)
    if "enabled" in body:
        allowed["enabled"] = 1 if body["enabled"] else 0
    tool_repo.update_tool(tool_id, allowed)
    _apply_tags("tool", tool_id, body)
    events.publish("tool.updated", {"tool_id": tool_id}, producer="ToolRegistry")
    return {"ok": True, "tool_id": tool_id}


@router.delete("/tools/{tool_id}")
def remove_tool(tool_id: str, request: Request):
    """删除工具。删除后智能体实时发现里立刻消失，不会再被推荐。"""
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.tool_exists(tool_id):
        raise err("NOT_FOUND", "工具不存在")
    tool_repo.delete_tool(tool_id)
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("tool", tool_id)
    except Exception:
        pass
    events.publish("tool.deleted", {"tool_id": tool_id}, producer="ToolRegistry")
    return {"ok": True, "tool_id": tool_id}


@router.get("/tools/categories")
def tool_categories():
    """工具分类清单（含每类工具数），供界面分类管理与按类发现。"""
    return {"items": tool_repo.tool_categories()}


# ------------------------------------------------------------------ Skill 全生命周期
@router.get("/skills")
def skills(domain: str = "", enabled_only: int = 0):
    """Skill 清单。含正文与步骤，供界面预览与智能体加载。"""
    from ..services import capability
    items = capability.list_skills(domain=domain, only_enabled=bool(enabled_only))
    return {"items": items}


@router.get("/skills/{skill_id}")
def skill_detail(skill_id: str):
    from ..services import capability
    s = capability.skill_body(skill_id)
    if not s:
        raise err("NOT_FOUND", "Skill 不存在")
    return s


@router.post("/skills")
def create_skill(body: dict, request: Request):
    """新增 Skill。可直接写正文与步骤，智能体下一轮即可发现并使用。"""
    cu = current_user(request)
    require(cu, "config")
    name = (body.get("name") or "").strip()
    if not name:
        raise err("VALIDATION_ERROR", "Skill 名称不能为空")
    sid = body.get("skill_id") or uid("sk-")
    if tool_repo.skill_exists(sid):
        raise err("CODE_EXISTS", "Skill ID 已存在")
    tool_repo.insert_skill(sid, name, body.get("domain", "mesh"), body.get("trigger", ""),
                           body.get("description", ""), body.get("content", ""),
                           json.dumps(body.get("steps") or [], ensure_ascii=False),
                           body.get("source", "manual"), "",
                           1 if body.get("enabled", True) else 0, body.get("version", "1.0.0"),
                           json.dumps(body.get("tags") or [], ensure_ascii=False))
    _apply_tags("skill", sid, body)
    events.publish("skill.created", {"skill_id": sid, "name": name}, producer="SkillRegistry")
    return {"skill_id": sid, "ok": True}


@router.patch("/skills/{skill_id}")
def edit_skill(skill_id: str, body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    if not tool_repo.skill_exists(skill_id):
        raise err("NOT_FOUND", "Skill 不存在")
    # source_path 仅由服务端 /skills/import 扫描受信任目录写入，禁止客户端任意修改以防资源读穿越
    allowed = {k: v for k, v in body.items()
               if k in ("name", "domain", "trigger", "description", "content", "version")}
    if "steps" in body:
        allowed["steps_json"] = json.dumps(body["steps"] or [], ensure_ascii=False)
    if "tags" in body:
        allowed["tags"] = json.dumps(body["tags"] or [], ensure_ascii=False)
    if "enabled" in body:
        allowed["enabled"] = 1 if body["enabled"] else 0
    tool_repo.update_skill(skill_id, allowed)
    _apply_tags("skill", skill_id, body)
    events.publish("skill.updated", {"skill_id": skill_id}, producer="SkillRegistry")
    return {"ok": True}


@router.delete("/skills/{skill_id}")
def remove_skill(skill_id: str, request: Request):
    cu = current_user(request)
    require(cu, "config")
    meta = tool_repo.get_skill_meta(skill_id)
    if not meta:
        raise err("NOT_FOUND", "Skill 不存在")
    tool_repo.delete_skill(skill_id)
    skill_pkg.cleanup_uploaded_dir(meta.get("source_path"))
    try:
        from ..services import taxonomy
        taxonomy.clear_entity("skill", skill_id)
    except Exception:
        pass
    events.publish("skill.deleted", {"skill_id": skill_id}, producer="SkillRegistry")
    return {"ok": True}


def _parse_json_list(raw: str) -> list[str]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
    except Exception:
        pass
    return [x.strip() for x in raw.splitlines() if x.strip()]


@router.post("/skills/upload")
async def upload_skill(
    request: Request,
    files: list[UploadFile] = File(...),
    rel_paths: str = Form(""),
    name: str = Form(""),
    domain: str = Form("mesh"),
    trigger: str = Form(""),
    description: str = Form(""),
    version: str = Form(""),
    steps: str = Form(""),
    tag_ids: str = Form(""),
):
    """直接上传单文件 / 多文件 / 整个文件夹（带相对路径）/ ZIP 压缩包创建 Skill，完整保留目录层级。"""
    cu = current_user(request)
    require(cu, "config")
    if not files:
        raise err("VALIDATION_ERROR", "请至少选择一个文件或 ZIP 包")
    rels = _parse_json_list(rel_paths)
    raw_items: list[tuple[str, bytes]] = []
    for idx, f in enumerate(files):
        data = await f.read()
        rp = rels[idx] if idx < len(rels) and rels[idx] else (f.filename or f"file_{idx}.md")
        raw_items.append((rp, data))

    sid = uid("sk-")
    pkg = skill_pkg.write_skill_package(sid, raw_items)
    meta = pkg["meta"]
    final_name = (name or "").strip() or (meta.get("name") or "").strip() or f"skill-{sid[-6:]}"
    final_domain = (domain or "").strip() or (meta.get("domain") or "mesh")
    final_trigger = (trigger or "").strip() or (meta.get("trigger") or "")
    final_desc = (description or "").strip() or (meta.get("description") or "")
    final_ver = (version or "").strip() or (meta.get("version") or "1.0.0")
    step_list = _parse_json_list(steps) or (meta.get("steps") or [])
    resources = pkg["resources"]
    steps_json = (
        json.dumps({"steps": step_list, "resources": resources}, ensure_ascii=False)
        if resources else json.dumps(step_list, ensure_ascii=False)
    )
    tags_json = json.dumps(meta.get("tags") or [], ensure_ascii=False)
    tool_repo.insert_skill(
        sid, final_name, final_domain, final_trigger, final_desc,
        pkg["content"], steps_json, "upload", pkg["source_path"],
        1, final_ver, tags_json,
    )
    tids = _parse_json_list(tag_ids)
    if tids:
        _apply_tags("skill", sid, {"tag_ids": tids})
    events.publish("skill.created", {"skill_id": sid, "name": final_name, "files": len(pkg["files"])},
                   producer="SkillRegistry")
    return {
        "ok": True,
        "skill_id": sid,
        "name": final_name,
        "total_files": len(pkg["files"]),
        "resources": resources,
        "tree": pkg["tree"],
    }


@router.post("/skills/{skill_id}/files")
async def upload_skill_files(
    skill_id: str,
    request: Request,
    files: list[UploadFile] = File(...),
    rel_paths: str = Form(""),
):
    """向已有 Skill 包追加/更新文件、文件夹或 ZIP，保留子目录结构并同步资源清单。"""
    cu = current_user(request)
    require(cu, "config")
    row = tool_repo.get_skill(skill_id)
    if not row:
        raise err("NOT_FOUND", "Skill 不存在")
    if not files:
        raise err("VALIDATION_ERROR", "请至少选择一个文件")
    rels = _parse_json_list(rel_paths)
    raw_items: list[tuple[str, bytes]] = []
    for idx, f in enumerate(files):
        data = await f.read()
        rp = rels[idx] if idx < len(rels) and rels[idx] else (f.filename or f"file_{idx}.md")
        raw_items.append((rp, data))

    existing_dir = skill_pkg.resolve_skill_dir(skill_id, row.get("name", ""), row.get("source_path") or "")
    pkg = skill_pkg.write_skill_package(skill_id, raw_items, merge_existing_dir=existing_dir)
    # 保留已有 steps
    old_steps: list = []
    try:
        parsed = json.loads(row.get("steps_json") or "[]")
        old_steps = parsed.get("steps", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    except Exception:
        old_steps = []
    resources = pkg["resources"]
    steps_json = (
        json.dumps({"steps": old_steps, "resources": resources}, ensure_ascii=False)
        if resources else json.dumps(old_steps, ensure_ascii=False)
    )
    fields: dict = {
        "source_path": pkg["source_path"],
        "steps_json": steps_json,
    }
    if pkg["content"]:
        fields["content"] = pkg["content"]
    if row.get("source") == "manual":
        fields["source"] = "upload"
    tool_repo.update_skill(skill_id, fields)
    events.publish("skill.updated", {"skill_id": skill_id, "files": len(pkg["files"])}, producer="SkillRegistry")
    return {
        "ok": True,
        "skill_id": skill_id,
        "uploaded": pkg["uploaded_count"],
        "total_files": len(pkg["files"]),
        "resources": resources,
        "files": pkg["files"],
        "tree": pkg["tree"],
    }


@router.post("/skills/import")
def import_skills(body: dict, request: Request):
    """从磁盘目录**递归**扫描 SKILL.md 并导入，让写在文件里的 Skill 能被发现。

    支持任意深度布局，包括按领域分层的目录：
        <root>/SKILL.md
        <root>/<skill-name>/SKILL.md
        <root>/<domain>/<skill-name>/SKILL.md      ← 如 skills/missile/xxx/SKILL.md
    重复导入按 source_path 幂等更新，不会产生重复条目。

    修复：原实现只 glob 一层（root.glob("*/SKILL.md")），
    扫不到 GridStarAgent / DeepAgent 的 skills/<领域>/<技能>/SKILL.md 两层结构，
    指向这类目录会返回 found=0。改用 rglob 递归。
    """
    cu = current_user(request)
    require(cu, "config")
    import tempfile
    from pathlib import Path
    from ..core.config import DATA_DIR, GS_ROOT, PLATFORM_ROOT
    from ..core.security import ensure_under_any
    root = Path(body.get("dir") or "")
    if not root.exists() or not root.is_dir():
        raise err("NOT_FOUND", f"目录不存在：{root}")
    root = ensure_under_any(root, (PLATFORM_ROOT, GS_ROOT, DATA_DIR, Path(tempfile.gettempdir())), label="Skill 导入目录")
    if len(root.parts) <= 2:
        raise err("VALIDATION_ERROR", "禁止扫描盘符根目录")
    default_domain = body.get("domain") or "mesh"
    limit = min(int(body.get("limit") or 200), 500)
    found, imported, updated = [], 0, 0
    # rglob 递归任意深度；跳过隐藏目录与 __pycache__ 避免噪声
    candidates = [p for p in sorted(root.rglob("SKILL.md"))
                  if not any(part.startswith(".") or part == "__pycache__"
                             for part in p.relative_to(root).parts)]
    for p in candidates[:limit]:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if len(text) > 1_000_000:      # 单文件 1MB 上限，防御异常大文件
            continue
        meta, content = _parse_skill_md(text)
        name = meta.get("name") or p.parent.name
        desc = meta.get("description") or ""
        path_str = str(p)
        # 领域推断：路径里出现 missile/aircraft/common 等目录名时优先采用，
        # 这样一次导入整个 skills 根目录也能自动分域。
        domain = _domain_from_path(p, root) or default_domain
        resources = _skill_resources(p.parent)
        found.append({"name": name, "path": path_str, "chars": len(content),
                      "domain": domain, "resources": len(resources)})
        # tags 保持「字符串数组」契约不变（capability._as_list 与匹配逻辑依赖它）；
        # 资源清单另存 steps_json.resources，不污染 tags。
        tags_json = json.dumps(meta.get("tags") or [], ensure_ascii=False)
        steps_json = json.dumps({"steps": meta.get("steps") or [], "resources": resources},
                                ensure_ascii=False) if resources else \
            json.dumps(meta.get("steps") or [], ensure_ascii=False)
        exist = tool_repo.skill_by_source_path(path_str)
        if exist:
            tool_repo.update_skill_import(exist["skill_id"], name, desc, content, domain,
                                          meta.get("version", "1.0.0"), tags_json, steps_json)
            updated += 1
        else:
            tool_repo.insert_skill(uid("sk-"), name, domain, meta.get("trigger", ""), desc, content,
                                   steps_json, "file", path_str, 1, meta.get("version", "1.0.0"),
                                   tags_json)
            imported += 1
    events.publish("skill.imported", {"dir": str(root), "imported": imported, "updated": updated},
                   producer="SkillRegistry")
    return {"ok": True, "dir": str(root), "found": found, "imported": imported,
            "updated": updated, "scanned": len(candidates)}


_DOMAIN_DIRS = {"missile": "导弹", "aircraft": "飞机", "aerospace": "空天",
                "ship": "船舶", "common": "通用", "rocket": "火箭"}


def _domain_from_path(p, root) -> str:
    """从相对路径的目录名推断领域。取最靠近根的那一层领域目录。"""
    try:
        parts = p.relative_to(root).parts[:-1]      # 去掉 SKILL.md 本身
    except Exception:
        return ""
    for part in parts:
        low = part.lower()
        if low in _DOMAIN_DIRS:
            return low
    return ""


def _skill_resources(skill_dir) -> list[str]:
    """列出技能包内的资源文件相对路径（references/assets/scripts 等）。

    只记路径不入库正文——正文可能很大，按需读取即可（渐进披露）。
    """
    out: list[str] = []
    try:
        for f in sorted(skill_dir.rglob("*")):
            if not f.is_file() or f.name == "SKILL.md":
                continue
            if f.suffix.lower() not in (".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py"):
                continue
            rel = f.relative_to(skill_dir).as_posix()
            if rel.startswith(".") or "__pycache__" in rel:
                continue
            out.append(rel)
            if len(out) >= 50:
                break
    except Exception:
        pass
    return out


@router.get("/skills/{skill_id}/resources")
def skill_resources(skill_id: str):
    """列出 Skill 包内全部文件与层级目录树（渐进披露 + 前端 IDE 树浏览）。"""
    from ..services import capability
    s = tool_repo.get_skill(skill_id)
    if not s:
        raise err("NOT_FOUND", "Skill 不存在")
    sdir = skill_pkg.resolve_skill_dir(skill_id, s.get("name", ""), s.get("source_path") or "")
    if sdir:
        files = skill_pkg.scan_skill_files(sdir)
        resources = [f["path"] for f in files if not f["is_entry"]]
        tree = skill_pkg.build_file_tree(files)
    else:
        resources = capability.skill_resources(skill_id)
        body = s.get("content") or s.get("description") or ""
        files = [{
            "path": "SKILL.md", "name": "SKILL.md", "ext": ".md",
            "size": len(body.encode("utf-8")), "is_entry": True,
        }] if body else []
        tree = skill_pkg.build_file_tree(files)
    return {
        "skill_id": skill_id,
        "name": s["name"],
        "source_path": str(sdir) if sdir else (s.get("source_path") or ""),
        "total_files": len(files),
        "resources": resources,
        "files": files,
        "tree": tree,
    }


@router.get("/skills/{skill_id}/resources/read")
def read_skill_resource(skill_id: str, path: str, request: Request):
    """读取 Skill 包内任意文件（含 SKILL.md 与子目录参考文档），严防目录穿越。"""
    current_user(request)
    return skill_pkg.read_package_file(skill_id, path)


def _parse_skill_md(text: str) -> tuple[dict, str]:
    """解析 SKILL.md 的 YAML frontmatter（只用标准库，避免引入 yaml 依赖）。

    仅取平台关心的几个键；无法解析时退化为「全文即正文」，保证不丢内容。
    """
    meta: dict = {}
    body = text
    m = re.match(r"^﻿?---\s*\n(.*?)\n---\s*\n", text, re.S)
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" not in line or line.startswith(" "):
                continue
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in ("name", "description", "version", "trigger"):
                meta[k] = v
            elif k in ("tags", "keywords"):
                meta["tags"] = [x.strip() for x in re.split(r"[,，]", v) if x.strip()]
    return meta, body.strip()


# ------------------------------------------------------------------ 能力实时发现
@router.get("/capabilities")
def capabilities(q: str = "", domain: str = "", top_tools: int = 12, agent_id: str = ""):
    """智能体/前端统一的能力发现入口：实时返回工具、Skill、分类、知识维度。

    新增/删除工具或 Skill 后，这里下一次调用立刻反映，无需重启。

    agent_id（v3.22 新增，仅「能力自检」弹窗用）：按该智能体的挂载白名单裁剪结果，
    复用 agent_registry.filter_caps —— 与 loop.py 真实执行时的裁剪口径**同一份代码**，
    所以自检看到的就是智能体真能用的。不传 = 全平台能力（原行为完全不变）。
    裁剪前先用较大的 top_tools 发现，否则挂载的工具可能根本没进候选集。
    """
    from ..services import capability
    if not agent_id:
        return capability.discover(q, domain, top_tools=int(top_tools))
    from ..services import agent_registry
    agent = agent_registry.get_agent(agent_id)
    if not agent:
        raise err("NOT_FOUND", f"智能体不存在：{agent_id}")
    caps = capability.discover(q, domain, top_tools=500, top_skills=50)
    out = agent_registry.filter_caps(caps, agent)
    out["agent"] = {"agent_id": agent["agent_id"], "name": agent["name"],
                    "category_label": agent.get("category_label", ""),
                    "mounted_tools": len(agent.get("tools") or []),
                    "mounted_skills": len(agent.get("skills") or []),
                    "is_dispatcher": bool(agent.get("is_dispatcher"))}
    return out


@router.post("/skills/ai-write")
def skill_ai(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "config")
    try:
        r = llm.chat([{"role": "user", "content": f"为 CFD 网格 Skill 写一段触发条件与描述，只输出 JSON {{trigger,description}}。名称：{body.get('name')}，分域：{body.get('domain')}"}],
                     temperature=0.3, max_tokens=400, json_mode=True)
        return {"draft": json.loads(r["content"]), "model": r.get("model")}
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"AI 帮写失败：{exc}") from exc


# 注意：/directories/pick 统一由 models.py 注册（先注册者生效）。
# 此处曾重复注册导致路由遮蔽，已移除；如需目录枚举请调用 models.pick_dir。
