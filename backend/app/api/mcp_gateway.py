"""平台内置动态 MCP 网关（方式 A：0 额外进程，自动把已发布服务动态薄封装为标准 MCP 服务端）。

架构设计
--------
- 任意已发布的后端服务（如 1314 脏几何、1315 求解等 http-rpc 服务，或已有 mcp 服务），
  发布后自动在平台 8010 下暴露标准 MCP Streamable HTTP 端点：
      POST /mcp/{service_id}/mcp
- 每次 tools/list 与 tools/call 均实时查询 SQLite（经 tool_repo，不缓存）：
  * 前端新增/编辑/批量导入/扫描同步工具后，MCP 端点毫秒级生效，无需重启；
  * 停用工具或服务未发布（draft）时立即隐藏/拒绝执行；
  * 内部平台智能体继续直调 acall_http_rpc，外部或跨系统 MCP 客户端可连本网关标准端点。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from ..repo import tool_repo
from ..services import mcp_bridge

router = APIRouter(tags=["mcp-gateway"])

_SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _rpc_ok(req_id: Any, result: dict, session_id: str = "") -> JSONResponse:
    headers = {"Mcp-Session-Id": session_id} if session_id else {}
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result}, headers=headers)


def _rpc_err(req_id: Any, code: int, message: str, status_code: int = 200,
             session_id: str = "") -> JSONResponse:
    headers = {"Mcp-Session-Id": session_id} if session_id else {}
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=status_code,
        headers=headers,
    )


def _service_tools(service_id: str) -> list[dict]:
    """实时读取该已发布服务下所有启用的工具，转换为标准 MCP Tool 定义。"""
    rows = tool_repo.list_tools()
    out: list[dict] = []
    for r in rows:
        if r.get("mcp_service_id") != service_id or not r.get("enabled"):
            continue
        name = (r.get("gs_function") or "").strip() or (r.get("tool_id") or "").strip()
        if not name or name == "CallGridStarFunction":
            continue
        try:
            schema = json.loads(r.get("schema_json") or "{}")
        except Exception:
            schema = {}
        if not isinstance(schema, dict) or schema.get("type") != "object":
            schema = {"type": "object", "properties": {}, "additionalProperties": True}
        elif "properties" not in schema:
            schema["properties"] = {}
        desc_parts = [p for p in ((r.get("label") or "").strip(), (r.get("description") or "").strip()) if p]
        desc = " - ".join(desc_parts) if len(desc_parts) == 2 and desc_parts[0] != desc_parts[1] else (desc_parts[0] if desc_parts else name)
        out.append({
            "name": name,
            "description": desc,
            "inputSchema": schema,
            "_row": r,
        })
    return out


@router.get("/mcp/{service_id}")
def gateway_info(service_id: str, request: Request):
    """查看单个服务的动态 MCP 薄封装信息（供调试与运维核验）。"""
    svc = tool_repo.get_mcp_service(service_id)
    if not svc:
        return JSONResponse({"error": "service_not_found", "service_id": service_id}, status_code=404)
    tools = _service_tools(service_id) if svc.get("status") == "published" else []
    base = str(request.base_url).rstrip("/")
    return {
        "service_id": service_id,
        "name": svc.get("name") or service_id,
        "status": svc.get("status"),
        "backend_protocol": (svc.get("protocol") or "mcp").lower(),
        "backend_endpoint": svc.get("endpoint") or "",
        "mcp_endpoint": f"{base}/mcp/{service_id}/mcp",
        "transport": "streamable-http",
        "tools_count": len(tools),
        "tools": [t["name"] for t in tools],
    }


@router.get("/mcp/{service_id}/mcp")
def mcp_get_not_allowed(service_id: str):
    """按 MCP Streamable HTTP 规范：纯请求-响应模式对 GET 返回 405，客户端立即走 POST JSON-RPC。"""
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.delete("/mcp/{service_id}/mcp")
def mcp_session_close(service_id: str):
    """MCP Streamable HTTP 会话关闭。"""
    return Response(status_code=204)


@router.post("/mcp/{service_id}/mcp")
async def mcp_rpc_endpoint(service_id: str, request: Request):
    """标准 MCP Streamable HTTP JSON-RPC 2.0 入口（initialize / tools/list / tools/call / ping）。"""
    svc = tool_repo.get_mcp_service(service_id)
    if not svc:
        return _rpc_err(None, -32001, f"MCP 服务不存在：{service_id}", status_code=404)
    if svc.get("status") != "published":
        return _rpc_err(None, -32002, f"MCP 服务「{svc.get('name') or service_id}」未发布（draft）", status_code=403)

    try:
        payload = await request.json()
    except Exception:
        return _rpc_err(None, -32700, "Parse error: 请求体必须是合法 JSON", status_code=400)

    session_id = request.headers.get("mcp-session-id") or f"gw-{service_id}-{uuid.uuid4().hex[:12]}"

    # 兼容单条请求与 JSON-RPC batch（多数客户端为单条 dict）
    if isinstance(payload, list):
        responses = []
        for item in payload:
            r = await _handle_one(item, svc, service_id, session_id)
            if r is not None:
                responses.append(r)
        if not responses:
            return Response(status_code=202, headers={"Mcp-Session-Id": session_id})
        return JSONResponse(responses, headers={"Mcp-Session-Id": session_id})

    if not isinstance(payload, dict):
        return _rpc_err(None, -32600, "Invalid Request", status_code=400, session_id=session_id)

    res = await _handle_one(payload, svc, service_id, session_id)
    if res is None:
        return Response(status_code=202, headers={"Mcp-Session-Id": session_id})
    return JSONResponse(res, headers={"Mcp-Session-Id": session_id})


async def _handle_one(msg: Any, svc: dict, service_id: str, session_id: str) -> dict | None:
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    method = str(msg.get("method") or "").strip()
    raw_params = msg.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    has_id = "id" in msg and msg["id"] is not None
    req_id = msg.get("id")

    # JSON-RPC Notification（无 id，如 notifications/initialized / notifications/cancelled）
    if not has_id or method.startswith("notifications/"):
        return None

    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or "").strip()
        proto_ver = req_ver if req_ver in _SUPPORTED_PROTOCOLS else _SUPPORTED_PROTOCOLS[1]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto_ver,
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {
                    "name": svc.get("name") or service_id,
                    "version": svc.get("version") or "1.0.0",
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        tools = [
            {"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]}
            for t in _service_tools(service_id)
        ]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

    if method == "tools/call":
        tname = str(params.get("name") or "").strip()
        targs = params.get("arguments")
        if targs is None:
            targs = {}
        if not isinstance(targs, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "arguments 必须是 JSON 对象"},
            }
        avail = {t["name"]: t for t in _service_tools(service_id)}
        hit = avail.get(tname)
        if not hit:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(
                        {"status": "error", "message": f"工具不存在或已停用：{tname}"}, ensure_ascii=False
                    )}],
                    "isError": True,
                },
            }
        proto = (svc.get("protocol") or "mcp").strip().lower()
        ep = (svc.get("endpoint") or "").strip()
        if proto == "http-rpc":
            call_res = await mcp_bridge.acall_http_rpc(tname, targs, endpoint=ep)
        else:
            call_res = await mcp_bridge.acall_tool("CallGridStarFunction",
                                                   {"function": tname, "param": targs},
                                                   endpoint=ep or None)
        ok = bool(call_res.get("ok"))
        payload = call_res.get("result") if ok else {"status": "error", "error": call_res.get("error"), "result": call_res.get("result")}
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, default=str)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": not ok,
            },
        }

    # 兼容其他可选能力查询（返回空列表，不报错阻断客户端）
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
