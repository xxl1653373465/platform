from __future__ import annotations
import asyncio, json, time
from typing import Any
from ..core.config import GRIDSTAR_MCP_SSE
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
        return endpoint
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


async def _alist(endpoint: str):
    if Client is None:
        raise err("SERVICE_UNAVAILABLE", "fastmcp 客户端不可用")
    async with Client(endpoint, timeout=25) as client:
        tools = await client.list_tools()
        out = []
        for t in tools:
            out.append({"name": t.name, "description": (t.description or "")[:400],
                        "inputSchema": getattr(t, "inputSchema", None) or getattr(t, "parameters", None) or {}})
        return out


async def _acall(endpoint: str, name: str, args: dict):
    if Client is None:
        raise err("SERVICE_UNAVAILABLE", "fastmcp 客户端不可用")
    async with Client(endpoint, timeout=1800) as client:
        result = await client.call_tool(name, args or {}, raise_on_error=False)
        return _result_payload(result)


def list_tools(endpoint: str, transport: str = "sse") -> list[dict]:
    ep = _normalize_endpoint(endpoint, transport)
    try:
        return asyncio.run(_alist(ep))
    except Exception as exc:
        raise err("SERVICE_UNAVAILABLE", f"MCP tools/list 失败：{type(exc).__name__}: {exc}", {"endpoint": ep}) from exc


def call_tool(name: str, args: dict | None = None, endpoint: str | None = None,
              transport: str = "sse", timeout_ms: int = 300000) -> dict:
    ep = _normalize_endpoint(endpoint or GRIDSTAR_MCP_SSE, transport)
    started = time.time()
    try:
        payload = asyncio.run(_acall(ep, name, args or {}))
        ok = True
        error = None
        if isinstance(payload, dict):
            if payload.get("status") in ("error", "failed") or payload.get("success") is False:
                ok = False
                error = payload.get("result") or payload.get("message") or payload.get("error")
        return {"ok": ok, "tool": name, "args": args or {}, "result": payload, "error": error,
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
    except Exception as exc:
        return {"ok": False, "tool": name, "args": args or {}, "result": None,
                "error": f"{type(exc).__name__}: {exc}", "duration_ms": int((time.time() - started) * 1000),
                "endpoint": ep}


def register_client(name: str, endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> dict:
    ep = _normalize_endpoint(endpoint, transport)
    started = time.time()
    try:
        tools = list_tools(ep, transport)
        status = "connected"
        error = ""
    except Exception as exc:
        tools = []
        status = "error"
        error = str(exc)
    cid = "mc-" + str(int(time.time() * 1000))[-10:]
    tool_repo.insert_client(cid, name, ep, transport, auth, token, status,
                            json.dumps(tools, ensure_ascii=False), error, len(tools))
    tool_repo.insert_log("info" if status == "connected" else "error",
                         f"注册 MCP 客户端 {name} -> {ep}：{status}，发现 {len(tools)} 个工具 {error}")
    return {"client_id": cid, "name": name, "endpoint": ep, "transport": transport,
            "status": status, "tools_count": len(tools), "tools": tools,
            "error": error, "latency_ms": int((time.time() - started) * 1000)}
