from __future__ import annotations
import asyncio, json, os, time
from typing import Any
from urllib.parse import urlparse
from ..core.config import GRIDSTAR_MCP_SSE
from ..core.db import uid
from ..core.errors import err
from ..repo import tool_repo

try:
    from fastmcp import Client
except Exception:  # pragma: no cover
    Client = None


def _normalize_endpoint(endpoint: str, transport: str = "sse") -> str:
    endpoint = (endpoint or "").strip().rstrip("/")
    if not endpoint:
        return GRIDSTAR_MCP_SSE
    if transport == "stdio" or endpoint.startswith("stdio:"):
        if os.environ.get("ALLOW_MCP_STDIO", "") != "1":
            raise err("VALIDATION_ERROR", "默认禁止注册/调用 stdio MCP 命令（需管理员配置 ALLOW_MCP_STDIO=1）")
        return endpoint
    parsed = urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise err("VALIDATION_ERROR", f"非法 MCP 端点地址（仅支持 http/https）：{endpoint}")
    if endpoint.endswith("/sse") or endpoint.endswith("/mcp"):
        return endpoint
    return endpoint + ("/sse" if transport == "sse" else "/mcp")


def _plain(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return value
    if isinstance(value, str):
        s = value.strip()
        if s[:1] in "[{" and s[-1:] in "]}":
            try:
                return _plain(json.loads(s), depth + 1)
            except Exception:
                return value
        return value
    if isinstance(value, dict):
        return {k: _plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1) for v in value]
    return value


def _result_payload(result: Any) -> Any:
    data = getattr(result, "data", None)
    if data is not None:
        return _plain(data)
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text is not None:
            parts.append(text)
    if len(parts) == 1:
        return _plain(parts[0])
    if parts:
        return _plain("\n".join(parts))
    return None


def _build_client(endpoint: str, timeout_s: float, auth: str = "none", token: str = ""):
    if Client is None:
        raise err("SERVICE_UNAVAILABLE", "fastmcp 客户端不可用")
    tok = (token or "").strip()
    auth_mode = (auth or "none").strip().lower()
    if tok and auth_mode != "none":
        # 兼容两种存储口径：普通 Bearer token 字符串，或导入 JSON 存入的 headers 字典
        if tok.startswith("{"):
            try:
                hdrs = json.loads(tok)
                if isinstance(hdrs, dict) and hdrs:
                    from fastmcp.client.transports import SSETransport, StreamableHttpTransport
                    tr = (SSETransport(endpoint, headers={str(k): str(v) for k, v in hdrs.items()})
                          if endpoint.endswith("/sse")
                          else StreamableHttpTransport(endpoint, headers={str(k): str(v) for k, v in hdrs.items()}))
                    return Client(tr, timeout=timeout_s)
            except Exception:
                pass
        return Client(endpoint, timeout=timeout_s, auth=tok)
    return Client(endpoint, timeout=timeout_s)


async def _alist(endpoint: str, auth: str = "none", token: str = ""):
    async with _build_client(endpoint, 25.0, auth=auth, token=token) as client:
        tools = await client.list_tools()
        out = []
        for t in tools:
            out.append({"name": t.name, "description": (t.description or "")[:400],
                        "inputSchema": getattr(t, "inputSchema", None) or getattr(t, "parameters", None) or {}})
        return out


async def _acall(endpoint: str, name: str, args: dict, timeout_s: float = 300.0,
                 auth: str = "none", token: str = ""):
    async with _build_client(endpoint, timeout_s, auth=auth, token=token) as client:
        result = await client.call_tool(name, args or {}, raise_on_error=False)
        return _result_payload(result)


def list_tools(endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> list[dict]:
    ep = _normalize_endpoint(endpoint, transport)
    try:
        return asyncio.run(_alist(ep, auth=auth, token=token))
    except Exception as exc:
        raise err("SERVICE_UNAVAILABLE", f"MCP tools/list 失败：{type(exc).__name__}: {exc}", {"endpoint": ep}) from exc


async def acall_tool(name: str, args: dict | None = None, endpoint: str | None = None,
                     transport: str = "sse", timeout_ms: int = 300000,
                     auth: str = "none", token: str = "") -> dict:
    """原生异步调用 MCP 工具（供 async 智能体循环直接 await，避免反复新建线程与事件循环）。"""
    ep = _normalize_endpoint(endpoint or GRIDSTAR_MCP_SSE, transport)
    timeout_s = max(5.0, float(timeout_ms or 300000) / 1000.0)
    started = time.time()
    try:
        payload = await asyncio.wait_for(
            _acall(ep, name, args or {}, timeout_s=timeout_s, auth=auth, token=token),
            timeout=timeout_s + 5.0,
        )
        ok = True
        error = None
        if isinstance(payload, dict):
            if payload.get("status") in ("error", "failed") or payload.get("success") is False:
                ok = False
                error = payload.get("result") or payload.get("message") or payload.get("error")
        return {"ok": ok, "tool": name, "args": args or {}, "result": payload, "error": error,
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
    except asyncio.TimeoutError:
        return {"ok": False, "tool": name, "args": args or {}, "result": None,
                "error": f"TimeoutError: MCP 工具调用超时（>{int(timeout_s)}s）",
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
    except Exception as exc:
        return {"ok": False, "tool": name, "args": args or {}, "result": None,
                "error": f"{type(exc).__name__}: {exc}", "duration_ms": int((time.time() - started) * 1000),
                "endpoint": ep}


def call_tool(name: str, args: dict | None = None, endpoint: str | None = None,
              transport: str = "sse", timeout_ms: int = 300000,
              auth: str = "none", token: str = "") -> dict:
    """同步包装（供 mesh_engine 等同步线程使用）。"""
    return asyncio.run(acall_tool(name, args, endpoint=endpoint, transport=transport,
                                  timeout_ms=timeout_ms, auth=auth, token=token))


def probe_tools(endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> dict:
    """只探测 MCP 工具清单与连通性，不写数据库（供 /mcp/clients/{cid}/test 使用）。"""
    ep = _normalize_endpoint(endpoint, transport)
    started = time.time()
    try:
        tools = list_tools(ep, transport, auth=auth, token=token)
        status = "connected"
        error = ""
    except Exception as exc:
        tools = []
        status = "error"
        error = str(exc)
    return {"endpoint": ep, "transport": transport, "status": status,
            "tools_count": len(tools), "tools": tools, "error": error,
            "latency_ms": int((time.time() - started) * 1000)}


def register_client(name: str, endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> dict:
    res = probe_tools(endpoint, transport, auth=auth, token=token)
    ep = res["endpoint"]
    tools = res["tools"]
    status = res["status"]
    error = res["error"]
    cid = uid("mc-")
    tool_repo.insert_client(cid, name, ep, transport, auth, token, status,
                            json.dumps(tools, ensure_ascii=False), error, len(tools))
    tool_repo.insert_log("info" if status == "connected" else "error",
                         f"注册 MCP 客户端 {name} -> {ep}：{status}，发现 {len(tools)} 个工具 {error}")
    return {"client_id": cid, "name": name, "endpoint": ep, "transport": transport,
            "status": status, "tools_count": len(tools), "tools": tools,
            "error": error, "latency_ms": res["latency_ms"]}
