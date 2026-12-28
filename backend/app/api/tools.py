from __future__ import annotations
import json, re
from fastapi import APIRouter, File, Form, Request, UploadFile
from ..core.security import current_user, require

from ..core.db import uid
from ..core.errors import err
from ..core import events
from ..services import mcp_bridge, llm, skill_pkg, skill_lint
from ..repo import tool_repo

router = APIRouter(prefix="/api/v1", tags=["tools"])


def _endpoint_reachable(endpoint: str) -> bool:
    """检查服务端点（支持端口号 / http://host:port/...）当前 TCP 端口是否可达。"""
    from urllib.parse import urlparse
    from ..services import services_mgr
    ep = (endpoint or "").strip()
    if not ep:
        return False
    if ep.isdigit() and 1 <= int(ep) <= 65535:
        return services_mgr.port_open(int(ep), "127.0.0.1")
    if "://" not in ep and ":" in ep:
        ep = "http://" + ep
    p = urlparse(ep)
    if not p.hostname:
        return False
    port = p.port or (443 if p.scheme == "https" else 80)
    return services_mgr.port_open(port, p.hostname)


@router.get("/tools")
def tools(domain: str = ""):
    rows = tool_repo.list_tools(domain)
    svc_default = tool_repo.get_service("gridstar") or {}
    svc_map = {s["service_id"]: s for s in tool_repo.list_services()}
    reach_cache: dict[str, bool] = {}
    # 统一分类标签（跨模块共用章节），单独字段不覆盖既有 category/tags
    try:
        from ..services import taxonomy
        ft = taxonomy.tags_of_many("tool", [r["tool_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["schema"] = json.loads(r.get("schema_json") or "{}")
        ms = svc_map.get(r.get("mcp_service_id") or "")
        if ms and ms.get("endpoint"):
            sid = ms["service_id"]
            if sid not in reach_cache:
                reach_cache[sid] = _endpoint_reachable(ms["endpoint"])
            svc_ok = reach_cache[sid]
            r["service_name"] = ms.get("name") or sid
            r["service_endpoint"] = ms.get("endpoint") or ""
            r["service_protocol"] = ms.get("protocol") or "mcp"
        else:
            svc_ok = svc_default.get("status") == "connected"
            r["service_name"] = ""
            r["service_endpoint"] = ""
            r["service_protocol"] = "mcp"
        r["available"] = bool(r["enabled"]) and svc_ok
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


@router.post("/tools/{tool_id}/test")
async def test_platform_tool(tool_id: str, body: dict | None = None, *, request: Request):
    """在线测试单个已登记平台工具：按所属服务的协议直调 HTTP-RPC（如 :1314）或 MCP 转发（如 :5656）。"""
    cu = current_user(request)
    require(cu, "config")
    t = tool_repo.get_tool(tool_id)
    if not t:
        raise err("NOT_FOUND", "工具不存在")
    fn = (t.get("gs_function") or "").strip() or tool_id
    svc = tool_repo.get_mcp_service(t.get("mcp_service_id") or "") or {}
    proto = (svc.get("protocol") or "mcp").strip().lower()
    ep = (svc.get("endpoint") or "").strip()
    args = (body or {}).get("args") if isinstance(body, dict) else {}
    if not isinstance(args, dict):
        raise err("VALIDATION_ERROR", "args 必须是 JSON 对象")
    if proto == "http-rpc":
        return await mcp_bridge.acall_http_rpc(fn, args, endpoint=ep, timeout_ms=30000)
    return await mcp_bridge.acall_tool("CallGridStarFunction", {"function": fn, "param": args},
                                       endpoint=ep or None, timeout_ms=30000)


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
    # 直注：默认以 tool_id 为后端函数名，执行经 CallGridStarFunction 通用转发，
    # 发往所属服务的端点——主后端与新增后端（如 :1314）一视同仁，无需新增封装代码。
    # 显式传 gs_function 可覆盖；传空串则仅作目录登记、不可直调。
    gs_fn = body.get("gs_function")
    if gs_fn is None:
        gs_fn = tid
    tool_repo.insert_tool(tid, body.get("label", tid), body.get("domain", "mesh"), svc["service_id"],
                          body.get("description", ""), json.dumps(body.get("schema") or {}, ensure_ascii=False),
                          gs_function=str(gs_fn or "").strip())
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
    tid = (body.get("tool_id") or "").strip()
    label = (body.get("label") or "").strip()
    domain = (body.get("domain") or "mesh").strip()
    prompt = ("为 CFD 网格/几何平台的新工具生成描述与标准 JSON Schema（每个参数必须带中文 description）。"
              "只输出 JSON：{\"description\":\"...\",\"schema\":{\"type\":\"object\",\"properties\":{...},\"required\":[...]},\"notes\":\"...\"}。"
              f"函数名/工具ID：{tid or '未指定'}；工具中文名：{label or '未指定'}；业务域：{domain}；补充说明：{body.get('description','')}")
    try:
        r = llm.chat([{"role": "user", "content": prompt}], temperature=0.2, max_tokens=900, json_mode=True)
        data = json.loads(r["content"])
        if isinstance(data, dict):
            data["schema"] = _normalize_tool_schema(data)
        return {"draft": data, "model": r.get("model"), "latency_ms": r.get("latency_ms")}
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"AI 帮写失败：{exc}") from exc


def _normalize_tool_schema(item: dict) -> dict:
    """将标准 JSON Schema 或简写 params 列表/字典统一规范化为标准 JSON Schema。"""
    raw_sc = (item.get("schema") or item.get("inputSchema")
              or item.get("input_schema") or item.get("parameters"))
    if isinstance(raw_sc, str):
        try:
            raw_sc = json.loads(raw_sc)
        except Exception:
            raw_sc = None
    if isinstance(raw_sc, dict) and raw_sc.get("properties") is not None:
        raw_props = raw_sc.get("properties")
        raw_req = raw_sc.get("required")
        sc_props = raw_props if isinstance(raw_props, dict) else {}
        sc_req = [str(x) for x in raw_req if str(x)] if isinstance(raw_req, list) else []
        out: dict = {"type": "object", "properties": sc_props, "required": sc_req}
        if "additionalProperties" in raw_sc:
            out["additionalProperties"] = raw_sc["additionalProperties"]
        return out

    params = item.get("params")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except Exception:
            params = None
    props: dict[str, dict] = {}
    req: list[str] = []
    valid_types = {"string", "number", "integer", "boolean", "array", "object"}
    if isinstance(params, list):
        for p in params:
            if not isinstance(p, dict):
                continue
            pname = str(p.get("name") or p.get("key") or "").strip()
            if not pname:
                continue
            ptype = str(p.get("type") or "string").strip().lower()
            if ptype in ("float", "double"):
                ptype = "number"
            elif ptype in ("int", "long"):
                ptype = "integer"
            elif ptype in ("bool",):
                ptype = "boolean"
            elif ptype in ("list",):
                ptype = "array"
            elif ptype in ("dict", "map", "json"):
                ptype = "object"
            elif ptype not in valid_types:
                ptype = "string"
            spec: dict = {"type": ptype}
            pdesc = str(p.get("description") or p.get("desc") or "").strip()
            if pdesc:
                spec["description"] = pdesc
            if "default" in p and p["default"] is not None and p["default"] != "":
                spec["default"] = p["default"]
            if isinstance(p.get("enum"), list) and p["enum"]:
                spec["enum"] = p["enum"]
            props[pname] = spec
            if p.get("required") in (True, 1, "true", "1"):
                req.append(pname)
    elif isinstance(params, dict):
        for pname, pv in params.items():
            pn = str(pname).strip()
            if not pn:
                continue
            if isinstance(pv, dict):
                ptype = str(pv.get("type") or "string").strip().lower()
                if ptype not in valid_types:
                    ptype = "string"
                spec = {"type": ptype}
                if pv.get("description") or pv.get("desc"):
                    spec["description"] = str(pv.get("description") or pv.get("desc")).strip()
                if "default" in pv and pv["default"] is not None and pv["default"] != "":
                    spec["default"] = pv["default"]
                props[pn] = spec
                if pv.get("required") in (True, 1, "true", "1"):
                    req.append(pn)
            else:
                props[pn] = {"type": "string", "description": str(pv)}
    return {"type": "object", "properties": props, "required": req}


def _normalize_batch_item(raw: dict, default_domain: str = "mesh") -> dict | None:
    if not isinstance(raw, dict):
        return None
    tid = str(raw.get("tool_id") or raw.get("name") or raw.get("function") or "").strip()
    if not tid:
        return None
    gs_fn = str(raw.get("gs_function") or raw.get("function") or raw.get("name") or tid).strip()
    label = str(raw.get("label") or raw.get("title") or tid).strip()
    domain = str(raw.get("domain") or default_domain or "mesh").strip() or "mesh"
    desc = str(raw.get("description") or raw.get("desc") or raw.get("summary") or "").strip()
    sc = _normalize_tool_schema(raw)
    return {
        "tool_id": tid,
        "gs_function": gs_fn,
        "label": label,
        "domain": domain,
        "description": desc,
        "schema": sc,
        "param_count": len((sc.get("properties") or {})),
    }


def _upsert_batch_tools(items: list[dict], svc: dict, default_domain: str = "mesh",
                        mode: str = "upsert", tag_ids: list | None = None) -> dict:
    sid = svc["service_id"]
    sid_tail = re.sub(r"[^A-Za-z0-9_-]", "", sid)[-6:] or "svc"
    created, updated, skipped = 0, 0, 0
    errors: list[dict] = []
    saved: list[dict] = []
    for idx, raw in enumerate(items):
        norm = _normalize_batch_item(raw, default_domain=default_domain)
        if not norm:
            errors.append({"index": idx, "error": "缺少有效 tool_id / name"})
            continue
        tid = norm["tool_id"]
        fn = norm["gs_function"]
        existing = tool_repo.get_tool(tid)
        if existing and existing.get("mcp_service_id") != sid:
            # 跨服务同名函数自动命名空间共存，不抢占原服务工具，gs_function 保持真实函数名
            tid = f"{tid}__{sid_tail}"
            existing = tool_repo.get_tool(tid)
        schema_str = json.dumps(norm["schema"], ensure_ascii=False)
        if existing:
            if mode == "skip_existing":
                skipped += 1
                saved.append({"tool_id": tid, "action": "skipped", "gs_function": fn})
                continue
            fields: dict = {
                "domain": norm["domain"],
                "schema_json": schema_str,
                "gs_function": fn,
            }
            if norm["label"] and norm["label"] != norm["tool_id"]:
                fields["label"] = norm["label"]
            elif not existing.get("label"):
                fields["label"] = norm["label"]
            if norm["description"]:
                fields["description"] = norm["description"]
            tool_repo.update_tool(tid, fields)
            if tag_ids is not None:
                _apply_tags("tool", tid, {"tag_ids": tag_ids})
            updated += 1
            saved.append({"tool_id": tid, "action": "updated", "gs_function": fn})
        else:
            tool_repo.insert_tool(tid, norm["label"], norm["domain"], sid,
                                  norm["description"], schema_str, gs_function=fn)
            if tag_ids is not None:
                _apply_tags("tool", tid, {"tag_ids": tag_ids})
            created += 1
            saved.append({"tool_id": tid, "action": "created", "gs_function": fn})
    return {
        "ok": True,
        "service_id": sid,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "total": created + updated + skipped,
        "items": saved,
    }


@router.post("/tools/batch")
def batch_import_tools(body: dict, request: Request):
    """批量导入/更新平台工具（支持标准 JSON Schema 与简写 params 数组）。"""
    cu = current_user(request)
    require(cu, "config")
    svc = tool_repo.get_mcp_service(body.get("mcp_service_id"))
    if not svc:
        raise err("NOT_FOUND", "所选后端服务不存在")
    if svc["status"] != "published":
        raise err("MCP_NOT_PUBLISHED", "所选服务为草稿，发布后才能批量导入工具")
    raw_items = body.get("items")
    if raw_items is None and isinstance(body.get("json_text"), str):
        try:
            parsed = json.loads(body["json_text"])
            raw_items = parsed.get("items") or parsed.get("tools") or parsed.get("functions") if isinstance(parsed, dict) else parsed
        except Exception as exc:
            raise err("VALIDATION_ERROR", f"JSON 解析失败：{exc}") from exc
    if not isinstance(raw_items, list) or not raw_items:
        raise err("VALIDATION_ERROR", "items 必须为非空工具数组")
    mode = str(body.get("mode") or "upsert").strip().lower()
    if mode not in ("upsert", "skip_existing"):
        mode = "upsert"
    default_domain = str(body.get("domain") or svc.get("domain") or "mesh").strip() or "mesh"
    tag_ids = body.get("tag_ids") if isinstance(body.get("tag_ids"), list) else None
    res = _upsert_batch_tools(raw_items, svc, default_domain=default_domain, mode=mode, tag_ids=tag_ids)
    events.publish("tool.batch_imported", {"service_id": svc["service_id"],
                                           "created": res["created"], "updated": res["updated"]},
                   producer="ToolRegistry")
    return res


@router.post("/tools/ai-parse-batch")
def ai_parse_batch_tools(body: dict, request: Request):
    """用大模型将接口文档 / C++ 头文件 / 函数清单文本解析为标准批量导入工具清单。"""
    cu = current_user(request)
    require(cu, "config")
    text = (body.get("text") or "").strip()
    if not text:
        raise err("VALIDATION_ERROR", "请粘贴接口文档或函数清单内容")
    domain = (body.get("domain") or "geometry").strip()
    prompt = (
        "请从下面的接口文档 / 代码 / 函数说明中提取所有可供智能体调用的工具定义。\n"
        "严格输出 JSON 对象：{\"items\":[{\"tool_id\":\"函数名\",\"label\":\"中文名称\","
        "\"description\":\"何时调用及作用说明\",\"params\":[{\"name\":\"参数名\","
        "\"type\":\"string|number|integer|boolean|array|object\",\"required\":true,"
        "\"default\":null,\"description\":\"参数中文说明\"}]}]}。\n"
        "要求：tool_id 必须严格保留文档中的原始函数名，不要自行改名；所有参数说明尽量完整清晰。\n\n"
        f"业务域默认：{domain}\n文档内容：\n{text[:12000]}"
    )
    try:
        r = llm.chat([{"role": "user", "content": prompt}], temperature=0.1, max_tokens=3200, json_mode=True)
        parsed = json.loads(r["content"])
        raw_list = parsed.get("items") if isinstance(parsed, dict) else parsed
        if not isinstance(raw_list, list):
            raise ValueError("模型未返回 items 数组")
        norm = [x for x in (_normalize_batch_item(it, default_domain=domain) for it in raw_list) if x]
        return {"items": norm, "count": len(norm), "model": r.get("model"), "latency_ms": r.get("latency_ms")}
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"AI 解析接口文档失败：{exc}") from exc


def _extract_func_list(payload) -> list[dict] | None:
    """从 ListFunctions / GET /functions 响应中提取工具定义列表（兼容字符串二次 JSON 解析）。"""
    cur = payload
    for _ in range(2):
        if isinstance(cur, str):
            s = cur.strip()
            if s[:1] in "[{" and s[-1:] in "]}":
                try:
                    cur = json.loads(s)
                    continue
                except Exception:
                    return None
        break
    if isinstance(cur, list):
        return [x for x in cur if isinstance(x, dict)]
    if isinstance(cur, dict):
        for k in ("items", "functions", "tools", "result", "data"):
            v = cur.get(k)
            if isinstance(v, (list, str, dict)):
                sub = _extract_func_list(v)
                if sub is not None:
                    return sub
    return None


@router.post("/mcp/services/{sid}/sync")
async def sync_service_tools(sid: str, body: dict | None = None, *, request: Request):
    """从后端服务一键扫描并同步工具清单（http-rpc 调 ListFunctions 或 GET /functions；mcp 调 tools/list）。"""
    cu = current_user(request)
    require(cu, "config")
    svc = tool_repo.get_mcp_service(sid)
    if not svc:
        raise err("NOT_FOUND", "后端服务不存在")
    b = body if isinstance(body, dict) else {}
    dry_run = bool(b.get("dry_run"))
    if not dry_run and svc["status"] != "published":
        raise err("MCP_NOT_PUBLISHED", "服务为草稿，请先发布再同步工具入库")
    proto = (svc.get("protocol") or "mcp").strip().lower()
    ep = (svc.get("endpoint") or "").strip()
    if not ep:
        raise err("VALIDATION_ERROR", "服务未配置端点地址")
    default_domain = str(b.get("domain") or svc.get("domain") or "mesh").strip() or "mesh"
    mode = str(b.get("mode") or "upsert").strip().lower()
    fn_name = str(b.get("function") or "ListFunctions").strip() or "ListFunctions"

    raw_items: list[dict] | None = None
    source_used = ""
    last_err = ""
    if proto == "http-rpc":
        res = await mcp_bridge.acall_http_rpc(fn_name, {}, endpoint=ep, timeout_ms=20000)
        if res.get("ok"):
            raw_items = _extract_func_list(res.get("result"))
            source_used = f"POST {res.get('endpoint')} ({fn_name})"
        else:
            last_err = str(res.get("error") or "调用失败")
        if raw_items is None and fn_name == "ListFunctions":
            # 兜底约定：部分 HTTP 服务可能提供 GET /functions
            try:
                import httpx
                ep_norm = mcp_bridge.normalize_http_rpc_endpoint(ep)
                async with httpx.AsyncClient(timeout=10.0, trust_env=False) as cli:
                    r = await cli.get(ep_norm + "/functions")
                if r.status_code < 400:
                    raw_items = _extract_func_list(r.json())
                    source_used = f"GET {ep_norm}/functions"
            except Exception as exc:
                if not last_err:
                    last_err = f"{type(exc).__name__}: {exc}"
        if raw_items is None:
            raise err("SERVICE_UNAVAILABLE",
                      f"未能从 {ep} 获取函数清单（已尝试 {fn_name} 与 GET /functions）：{last_err or '返回格式不是工具数组'}")
    else:
        try:
            ep_mcp = mcp_bridge._normalize_endpoint(ep, "sse")
            discovered = await mcp_bridge._alist(ep_mcp)
            raw_items = [t for t in discovered if isinstance(t, dict) and t.get("name") != "CallGridStarFunction"]
            source_used = f"MCP tools/list ({ep_mcp})"
        except Exception as exc:
            raise err("SERVICE_UNAVAILABLE", f"MCP 扫描失败：{type(exc).__name__}: {exc}") from exc

    norm_items: list[dict] = []
    sid_tail = re.sub(r"[^A-Za-z0-9_-]", "", sid)[-6:] or "svc"
    new_cnt, upd_cnt = 0, 0
    for it in raw_items:
        n = _normalize_batch_item(it, default_domain=default_domain)
        if not n:
            continue
        existing = tool_repo.get_tool(n["tool_id"])
        if existing and existing.get("mcp_service_id") != sid:
            n["target_tool_id"] = f"{n['tool_id']}__{sid_tail}"
            existing = tool_repo.get_tool(n["target_tool_id"])
        else:
            n["target_tool_id"] = n["tool_id"]
        n["sync_status"] = "update" if existing else "new"
        if existing:
            upd_cnt += 1
        else:
            new_cnt += 1
        norm_items.append(n)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "service_id": sid,
            "protocol": proto,
            "source": source_used,
            "count": len(norm_items),
            "new_count": new_cnt,
            "update_count": upd_cnt,
            "items": norm_items,
        }
    res = _upsert_batch_tools(norm_items, svc, default_domain=default_domain, mode=mode)
    events.publish("tool.synced", {"service_id": sid, "created": res["created"], "updated": res["updated"]},
                   producer="ToolRegistry")
    return {**res, "dry_run": False, "source": source_used}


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
    proto = (body.get("protocol") or "mcp").strip().lower()
    if proto not in ("mcp", "http-rpc"):
        raise err("VALIDATION_ERROR", "protocol 只能是 mcp 或 http-rpc")
    ep = (body.get("endpoint") or "").strip()
    if proto == "http-rpc" and ep:
        ep = mcp_bridge.normalize_http_rpc_endpoint(ep)
    elif ep.isdigit() and 1 <= int(ep) <= 65535:
        ep = f"http://127.0.0.1:{ep}"
    elif ep and "://" not in ep and ":" in ep:
        ep = "http://" + ep
    sid = uid("svc-")
    tool_repo.insert_service(sid, body.get("name", "后端服务"), ep,
                             body.get("domain", "mesh"), body.get("version", "1.0.0"),
                             protocol=proto)
    if body.get("publish"):
        tool_repo.publish_service(sid)
    _apply_tags("mcp_service", sid, body)
    return {"service_id": sid, "status": "published" if body.get("publish") else "draft",
            "protocol": proto, "endpoint": ep}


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
        r["protocol"] = (r.get("protocol") or "mcp").strip().lower()
        r["reachable"] = _endpoint_reachable(r.get("endpoint") or "")
        r["gateway_mcp_path"] = f"/mcp/{r['service_id']}/mcp"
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
    old = tool_repo.get_mcp_service(sid)
    if not old:
        raise err("NOT_FOUND", "MCP 服务不存在")
    allowed = {k: v for k, v in body.items() if k in ("name", "endpoint", "domain", "version", "protocol")}
    if "protocol" in allowed:
        proto = str(allowed["protocol"] or "mcp").strip().lower()
        if proto not in ("mcp", "http-rpc"):
            raise err("VALIDATION_ERROR", "protocol 只能是 mcp 或 http-rpc")
        allowed["protocol"] = proto
    else:
        proto = (old.get("protocol") or "mcp").strip().lower()
    if "endpoint" in allowed and allowed["endpoint"]:
        ep = str(allowed["endpoint"]).strip()
        if proto == "http-rpc":
            allowed["endpoint"] = mcp_bridge.normalize_http_rpc_endpoint(ep)
        elif ep.isdigit() and 1 <= int(ep) <= 65535:
            allowed["endpoint"] = f"http://127.0.0.1:{ep}"
        elif "://" not in ep and ":" in ep:
            allowed["endpoint"] = "http://" + ep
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
               if k in ("label", "description", "domain", "category", "remote_name", "gs_function")}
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
    # P1-6：保存前 lint，error 级（如 enable_tool_group）直接拒绝，避免把废弃 API 注入提示词
    _issues = skill_lint.lint_skill(str(body.get("content") or ""),
                                    {"version": body.get("version", "")})
    if not skill_lint.lint_ok(_issues):
        raise err("VALIDATION_ERROR", "Skill 校验未通过：" + "；".join(
            i["detail"] for i in _issues if i["level"] == "error"))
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
    if "content" in body:
        _issues = skill_lint.lint_skill(str(body.get("content") or ""),
                                        {"version": body.get("version", "")})
        if not skill_lint.lint_ok(_issues):
            raise err("VALIDATION_ERROR", "Skill 校验未通过：" + "；".join(
                i["detail"] for i in _issues if i["level"] == "error"))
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


@router.patch("/skills/{skill_id}/files/content")
def save_skill_file_content(skill_id: str, body: dict, request: Request):
    """在线编辑或新建 Skill 包内单个文件（对内置只读目录自动写时复制），保存后智能体下一轮即生效。"""
    cu = current_user(request)
    require(cu, "config")
    path = str((body or {}).get("path") or "").strip()
    content = str((body or {}).get("content") or "")
    res = skill_pkg.save_package_file(skill_id, path, content)
    events.publish("skill.updated", {"skill_id": skill_id, "file": path}, producer="SkillRegistry")
    return res


@router.delete("/skills/{skill_id}/files")
def delete_skill_file(skill_id: str, path: str, request: Request):
    """删除 Skill 包内单个文件（主文件 SKILL.md 不可删），同步更新目录树与资源清单。"""
    cu = current_user(request)
    require(cu, "config")
    res = skill_pkg.delete_package_file(skill_id, path)
    events.publish("skill.updated", {"skill_id": skill_id, "deleted_file": path}, producer="SkillRegistry")
    return res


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


def _fmt_tool_params_brief(schema: dict | None, max_params: int = 6) -> str:
    """把工具 JSON Schema 压缩为紧凑的参数使用说明（含必填标记与简短含义），方便 AI 写出具体调用方式。"""
    if not isinstance(schema, dict):
        return ""
    props = schema.get("properties")
    if not isinstance(props, dict) or not props:
        return "（无参数）"
    req_set = set(schema.get("required") or []) if isinstance(schema.get("required"), list) else set()
    parts: list[str] = []
    for k, meta in list(props.items())[:max_params]:
        m = meta if isinstance(meta, dict) else {}
        t = str(m.get("type") or "").strip()
        d = str(m.get("description") or "").replace("\n", " ").strip()[:28]
        flag = "*" if k in req_set else ""
        if t and d:
            parts.append(f"{k}{flag}({t}:{d})")
        elif d:
            parts.append(f"{k}{flag}({d})")
        elif t:
            parts.append(f"{k}{flag}({t})")
        else:
            parts.append(f"{k}{flag}")
    if len(props) > max_params:
        parts.append(f"...共{len(props)}参")
    return " | 参数: " + ", ".join(parts)


def _parse_skill_ai_output(
    raw_text: str,
    *,
    fallback_name: str,
    fallback_domain: str,
    valid_tool_names: set[str],
) -> dict:
    """容错解析 AI 帮写输出：优先解析 YAML Frontmatter + Markdown，兜底兼容 JSON 与纯 Markdown，绝不因转义/截断报 JSONDecodeError。"""
    txt = (raw_text or "").strip()
    # 剥离外层代码块包裹（```markdown ... ``` / ```yaml ... ``` / ```json ... ```）
    m_fence = re.match(r"^```(?:markdown|md|yaml|json)?\s*\n([\s\S]*?)\n```\s*$", txt, re.IGNORECASE)
    if m_fence:
        txt = m_fence.group(1).strip()

    draft: dict = {
        "name": fallback_name,
        "domain": fallback_domain,
        "trigger": "",
        "description": "",
        "steps": [],
        "recommended_tools": [],
        "recommended_libs": [],
        "content": "",
    }

    # 1. 尝试 JSON 兜底（兼容部分强制 JSON 的模型）
    if txt.startswith("{"):
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict) and (obj.get("content") or obj.get("steps") or obj.get("description")):
                draft.update({k: v for k, v in obj.items() if v is not None})
                txt = ""
        except Exception:
            pass

    # 2. 主路径：YAML Frontmatter (--- ... ---) + 原始 Markdown 正文
    if txt:
        fm_match = re.match(r"^---\s*\n([\s\S]*?)\n---\s*\n?([\s\S]*)$", txt)
        if fm_match:
            fm_raw, body = fm_match.group(1), fm_match.group(2).strip()
            cur_list_key: str | None = None
            for line in fm_raw.splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("- ") and cur_list_key in ("steps", "recommended_tools", "recommended_libs"):
                    item = s[2:].strip().strip("\"'`")
                    if item:
                        draft[cur_list_key].append(item)
                    continue
                kv = re.match(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$", s)
                if not kv:
                    continue
                k, v = kv.group(1).strip(), kv.group(2).strip()
                cur_list_key = None
                if k in ("steps", "recommended_tools", "recommended_libs"):
                    cur_list_key = k
                    if v and v not in ("[]", "|", ">"):
                        # 行内列表 [a, b] 或逗号分隔
                        v_clean = v.strip("[]")
                        for part in re.split(r"[,，]", v_clean):
                            p = part.strip().strip("\"'`")
                            if p:
                                draft[k].append(p)
                elif k in ("name", "domain", "trigger", "description", "change_note"):
                    val = v.strip().strip("\"'")
                    if val:
                        draft[k] = val
            draft["content"] = body
        else:
            # 3. 纯 Markdown 兜底：整段作为正文，自动抽标题与摘要
            draft["content"] = txt
            h1 = re.search(r"^#\s+(.+)$", txt, re.MULTILINE)
            if h1 and not draft["name"]:
                draft["name"] = h1.group(1).strip()[:60]

    content_txt = str(draft.get("content") or "").strip()
    if not draft.get("name"):
        draft["name"] = fallback_name or "新建仿真流程 Skill"
    if str(draft.get("domain") or "").strip() not in ("geometry", "mesh", "solver", "post"):
        draft["domain"] = fallback_domain if fallback_domain in ("geometry", "mesh", "solver", "post") else "mesh"

    # 若步骤未在 frontmatter 中填写，自动从正文 ### 阶段/步骤 标题抽取
    if not isinstance(draft.get("steps"), list):
        draft["steps"] = []
    if not draft["steps"] and content_txt:
        extracted_steps = []
        for m_h in re.finditer(r"^#{2,3}\s+((?:阶段|步骤|Step|\d+[\.、\)])[^\n]{1,60})$", content_txt, re.MULTILINE | re.IGNORECASE):
            st = re.sub(r"\*+|`", "", m_h.group(1)).strip()
            if st and st not in extracted_steps:
                extracted_steps.append(st)
        draft["steps"] = extracted_steps[:12]

    # 校验真实命中到的平台工具：优先信任 Frontmatter 显式声明的 recommended_tools（避免把正文“不要调用 `X`”的边界说明误算成推荐工具）；
    # 仅当 Frontmatter 未声明任何有效工具时，才从正文反引号兜底扫描补齐。
    raw_rec_val = draft.get("recommended_tools")
    raw_rec: list = raw_rec_val if isinstance(raw_rec_val, list) else []
    matched_tools: list[str] = []
    for x in raw_rec:
        tok = str(x).strip().strip("`")
        if tok in valid_tool_names and tok not in matched_tools:
            matched_tools.append(tok)
    if not matched_tools:
        for m_tok in re.findall(r"`([A-Za-z][A-Za-z0-9_.-]{2,60})`", content_txt):
            if m_tok in valid_tool_names and m_tok not in matched_tools:
                matched_tools.append(m_tok)
    draft["recommended_tools"] = matched_tools
    if not isinstance(draft.get("recommended_libs"), list):
        draft["recommended_libs"] = []
    return draft


@router.post("/skills/ai-write")
def skill_ai(body: dict, request: Request):
    """智能 AI 帮写 Skill：实时发现平台可用工具（MCP + HTTP 直调）、知识库目录与记忆通道，
    根据用户自然语言需求生成完整可执行的 Skill SOP（明确何时调什么工具、怎么填参、何时查库/查经验、何时验收/兜底）。"""
    cu = current_user(request)
    require(cu, "config")
    from ..services import capability, memory_recall
    from ..services.knowledge import catalog as kb_catalog

    name = str(body.get("name") or "").strip()
    domain = str(body.get("domain") or "mesh").strip() or "mesh"
    goal = str(body.get("goal") or body.get("description") or "").strip()
    existing = str(body.get("content") or "").strip()
    feedback = str(body.get("feedback") or "").strip()
    existing_trigger = str(body.get("trigger") or "").strip()
    existing_desc = str(body.get("description") or "").strip()
    raw_steps = body.get("steps")
    existing_steps = [str(x).strip() for x in raw_steps if str(x).strip()] if isinstance(raw_steps, list) else []
    raw_hist = body.get("history")
    rev_history = [h for h in raw_hist if isinstance(h, dict)][-5:] if isinstance(raw_hist, list) else []
    is_revision = bool(feedback and existing)
    # 修订时把 feedback 也拼进检索词，确保用户新提到的工具/术语能实时进入工具清单
    query_text = " ".join(x for x in (name, goal, feedback, domain) if x).strip()

    # 1. 实时发现平台真实可用工具（远程 MCP + HTTP 直调 + 平台工具），绝不让模型凭空编造工具名
    caps = capability.discover(query_text=query_text, top_tools=60, top_skills=5, include_remote=True)
    remote_tools = caps.get("remote_tools") or []
    plat_tools = caps.get("tools") or []
    seen_tool_ids: set[str] = set()
    tool_lines: list[str] = []
    valid_tool_names: set[str] = {
        "search_knowledge", "read_knowledge_entry", "read_knowledge_chunk",
        "recall_memory", "ask_user", "load_tools", "read_skill", "read_skill_resource",
    }
    for t in remote_tools:
        tid = (t.get("tool_id") or "").strip()
        if not tid or tid in seen_tool_ids:
            continue
        seen_tool_ids.add(tid)
        valid_tool_names.add(tid)
        src = t.get("client_name") or "MCP"
        desc = (t.get("description") or t.get("label") or "").replace("\n", " ").strip()[:100]
        p_str = _fmt_tool_params_brief(t.get("schema"), max_params=6)
        tool_lines.append(f"- `{tid}` [{src}]: {desc}{p_str}")
    for t in plat_tools:
        tid = (t.get("tool_id") or "").strip()
        if tid.startswith("acceptance."):
            continue
        fn = (t.get("gs_function") or "").strip()
        key = fn or tid
        if not key or key in seen_tool_ids:
            continue
        seen_tool_ids.add(key)
        valid_tool_names.add(key)
        valid_tool_names.add(tid)
        desc = (t.get("description") or t.get("label") or "").replace("\n", " ").strip()[:100]
        p_str = _fmt_tool_params_brief(t.get("schema"), max_params=6)
        tool_lines.append(f"- `{key}` [平台/直调]: {desc}{p_str}")
    # 追加剩余全量工具名，确保模型知晓全貌而不胡编
    all_remote_names = [n for n in (caps.get("remote_all_names") or []) if n not in seen_tool_ids]
    for n in all_remote_names:
        valid_tool_names.add(n)

    # 2. 实时读取平台知识库目录
    libs = []
    try:
        libs = kb_catalog.library_catalog()
    except Exception:
        libs = []
    kb_lines = [
        f"- `{lb['library_id']}` 《{lb['name']}》（域:{lb.get('domain') or '通用'}，{lb.get('entries', 0)} 条目）"
        for lb in libs[:20]
    ]

    # 3. 检索相关历史经验/参数记忆概览（如有），供 AI 注明何时查经验
    mem_hint = ""
    if query_text:
        try:
            mres = memory_recall.recall(query_text, domain=domain if domain in ("geometry", "mesh", "solver") else "", limit=4)
            m_items = (mres.get("params") or []) + (mres.get("experiences") or [])
            if m_items:
                mem_hint = "\n".join(
                    f"- [{it.get('kind', 'memory')}] {it.get('title') or it.get('key', '')}: {str(it.get('statement') or it.get('value') or '')[:80]}"
                    for it in m_items[:5]
                )
        except Exception:
            mem_hint = ""

    tools_block = "\n".join(tool_lines[:45]) or "（当前未发现外部/直调业务工具，可仅使用内置知识与记忆检索工具）"
    extra_names_block = (", ".join(all_remote_names[:80])) if all_remote_names else ""
    kb_block = "\n".join(kb_lines) or "（暂无知识库）"

    hist_block = ""
    if rev_history:
        hist_block = "\n".join(
            f"- 第{i + 1}轮意见：{str(h.get('feedback') or '')[:140]}"
            + (f"（已修改：{str(h.get('note') or '')[:100]}）" if h.get("note") else "")
            for i, h in enumerate(rev_history)
        )

    if is_revision:
        prompt = (
            "你是 CFD 流体仿真智能平台的资深 Skill 架构师。用户对当前这版 `SKILL.md` 提出了明确的修改意见，"
            "请**基于当前草稿进行精准的定向修订**，并输出修订后的完整 `SKILL.md`。\n\n"
            "【修订硬性要求】\n"
            "1. **只改该改的，保留未指出的正确部分**：严格落实用户的修改意见（增删步骤、替换工具、修正参数/判据、调整风格或篇幅），不要把原本写对的章节随意删光。\n"
            "2. **严禁编造不存在的工具名**：新增或替换的业务工具必须严格来自下方「平台真实可用业务工具」或「内置检索与交互工具」；若某能力暂无工具请标明「（待接入工具 / 需人工处理）」。\n"
            "3. **同步更新所有受影响字段**：正文、步骤清单 `steps`、`recommended_tools`、`trigger`、工具清单速查表必须与修订结果保持完全一致。\n"
            "4. **写明 `change_note`**：在 Frontmatter 中用一句话概括本次具体改了哪些地方（供前端提示用户）。\n"
            "5. **严格按以下 Frontmatter + Markdown 格式直接输出**（不要输出 JSON，不要在最外层套代码块）：\n"
            "---\n"
            "name: Skill 名称\n"
            "domain: geometry 或 mesh 或 solver 或 post\n"
            "trigger: 6~10个逗号分隔的精准触发词\n"
            "description: 1~2句话概述适用场景、核心工具链与产出\n"
            "change_note: 一句话概括本次按用户意见修改了哪几处\n"
            "steps:\n"
            "  - 阶段1：...\n"
            "recommended_tools:\n"
            "  - 实际引用到的精确工具名\n"
            "recommended_libs:\n"
            "  - 涉及的知识库名称\n"
            "---\n"
            "（修订后的完整 Markdown 正文）\n\n"
            f"【用户本次修改意见（最高优先级）】\n{feedback}\n\n"
            + (f"【此前几轮修订记录】\n{hist_block}\n\n" if hist_block else "")
            + f"【当前草稿元信息】\n- 名称：{name or '（待定）'}\n- 业务域：{domain}\n"
            + (f"- 原始需求：{goal}\n" if goal else "")
            + (f"- 当前触发词：{existing_trigger}\n" if existing_trigger else "")
            + (f"- 当前描述：{existing_desc}\n" if existing_desc else "")
            + (f"- 当前步骤：{' | '.join(existing_steps[:12])}\n" if existing_steps else "")
            + f"\n【当前草稿 Markdown 正文】\n{existing[:8500]}\n\n"
            + "【内置检索与交互工具（始终可用）】\n"
            "- `search_knowledge`: 检索平台知识库（参数: query*, library_id, top_k）\n"
            "- `read_knowledge_entry` / `read_knowledge_chunk`: 读取知识库条目或分段原文\n"
            "- `recall_memory`: 检索长期记忆（参数: query*, kind=param|experience|ledger）\n"
            "- `load_tools`: 按工具名列表加载尚未加载 schema 的平台工具（参数: names*）\n"
            "- `ask_user`: 信息不足或遇到高风险决策时向工程师提供选项确认（参数: question*, options）\n\n"
            f"【平台真实可用业务工具（已按相关性排序，共 {len(seen_tool_ids) + len(all_remote_names)} 个，参数带*为必填）】\n"
            f"{tools_block}\n"
            + (f"\n其余可用工具名（需要时可先 `load_tools` 再调用）：{extra_names_block}\n" if extra_names_block else "")
            + f"\n【平台现有知识库目录】\n{kb_block}\n"
            + (f"\n【相关历史记忆/经验参考】\n{mem_hint}\n" if mem_hint else "")
        )
    else:
        prompt = (
            "你是 CFD 流体仿真智能平台的资深 Skill 架构师。请根据用户的需求，结合平台**当前真实存在的工具、知识库和记忆能力**，"
            "编写一份专业、可直接被智能体执行的 `SKILL.md` 工艺规范。\n\n"
            "【硬性要求】\n"
            "1. **必须落到具体工具名和调用方法**：根据用户需求，从下方「平台真实可用业务工具」和「内置检索与交互工具」中挑选最合适的工具；**严禁编造清单之外的工具名**。若某环节平台确无对应工具，请明确标注「（待接入工具 / 需人工处理）」。\n"
            "2. **每一步都要写清「怎么用」**：在 `## 标准执行流程` 中，每个阶段必须明确列出：\n"
            "   - **调用工具**：用反引号写精确工具名（如 `` `ImportCADFile` ``）\n"
            "   - **参数与用法**：说明关键/必填参数（带 `*` 为必填）的取值来源（用户输入 / 上一步返回值 / 知识库基线 / 记忆召回）及调用顺序\n"
            "   - **检查与验收**：如何判断该步成功，失败时调用哪个修复/检查工具或用 `ask_user` 请工程师确认\n"
            "3. **明确知识库与记忆检索时机**：写明在哪一步调用 `search_knowledge`（点名下方对应知识库名称/ID）查参数基线或规范，在哪一步调用 `recall_memory`（param/experience/ledger）复用历史成功参数或规避踩坑经验。\n"
            "4. **严格按以下 Frontmatter + Markdown 格式直接输出**（不要输出 JSON，不要在最外层套代码块）：\n"
            "---\n"
            "name: 简短规范的 Skill 名称（若用户已填则沿用）\n"
            "domain: geometry 或 mesh 或 solver 或 post\n"
            "trigger: 6~10个逗号分隔的精准触发词\n"
            "description: 1~2句话概述适用场景、核心工具链与产出\n"
            "steps:\n"
            "  - 阶段1：...\n"
            "  - 阶段2：...\n"
            "recommended_tools:\n"
            "  - 实际引用到的精确工具名1\n"
            "  - 实际引用到的精确工具名2\n"
            "recommended_libs:\n"
            "  - 涉及的知识库名称\n"
            "---\n"
            "## 适用场景与目标\n"
            "...\n"
            "## 工具清单与调用速查\n"
            "（用表格列出本流程用到的每个工具名、作用、关键参数与调用时机）\n"
            "## 前置核查（知识库与经验检索）\n"
            "...\n"
            "## 标准执行流程\n"
            "### 阶段1：...\n"
            "...\n"
            "## 异常处理与经验沉淀\n"
            "...\n\n"
            f"【用户输入】\n- Skill 名称：{name or '（请根据需求建议）'}\n"
            f"- 业务域：{domain}\n"
            f"- 需求描述：{goal or '（请结合名称和域生成该领域标准流程）'}\n"
            + (f"- 已有正文（请在此基础上完善优化）：\n{existing[:2500]}\n" if existing else "")
            + "\n【内置检索与交互工具（始终可用）】\n"
            "- `search_knowledge`: 检索平台知识库（参数: query*, library_id, top_k）\n"
            "- `read_knowledge_entry` / `read_knowledge_chunk`: 读取知识库条目或分段原文\n"
            "- `recall_memory`: 检索长期记忆（参数: query*, kind=param|experience|ledger）\n"
            "- `load_tools`: 按工具名列表加载尚未加载 schema 的平台工具（参数: names*）\n"
            "- `ask_user`: 信息不足或遇到高风险决策时向工程师提供选项确认（参数: question*, options）\n\n"
            f"【平台真实可用业务工具（已按相关性排序，共 {len(seen_tool_ids) + len(all_remote_names)} 个，参数带*为必填）】\n"
            f"{tools_block}\n"
            + (f"\n其余可用工具名（需要时可先 `load_tools` 再调用）：{extra_names_block}\n" if extra_names_block else "")
            + f"\n【平台现有知识库目录】\n{kb_block}\n"
            + (f"\n【相关历史记忆/经验参考】\n{mem_hint}\n" if mem_hint else "")
        )
    try:
        r = llm.chat(
            [
                {
                    "role": "system",
                    "content": "你是严谨的 CFD 平台 Skill 编排专家。严格按 Frontmatter + Markdown 格式输出，绝不编造不存在的工具名，必须写清每个工具怎么调用、参数从哪来。",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.2 if is_revision else 0.25,
            max_tokens=4096,
            timeout=120.0,
            json_mode=False,
            enable_thinking=False,
        )
        draft = _parse_skill_ai_output(
            r.get("content") or "",
            fallback_name=name,
            fallback_domain=domain,
            valid_tool_names=valid_tool_names,
        )
        return {
            "draft": draft,
            "is_revision": is_revision,
            "change_note": str(draft.get("change_note") or "").strip(),
            "matched_tools": draft["recommended_tools"],
            "available_tools_count": len(seen_tool_ids) + len(all_remote_names),
            "available_libs_count": len(libs),
            "model": r.get("model"),
            "latency_ms": r.get("latency_ms"),
        }
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"AI 帮写失败：{exc}") from exc


# 注意：/directories/pick 统一由 models.py 注册（先注册者生效）。
# 此处曾重复注册导致路由遮蔽，已移除；如需目录枚举请调用 models.pick_dir。
