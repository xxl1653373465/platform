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
    # 便捷简写：纯端口号（如 5656）→ http://127.0.0.1:5656；无协议头的 host:port → 补 http://
    if endpoint.isdigit() and 1 <= int(endpoint) <= 65535:
        endpoint = f"http://127.0.0.1:{endpoint}"
    elif "://" not in endpoint and ":" in endpoint:
        endpoint = "http://" + endpoint
    parsed = urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise err("VALIDATION_ERROR", f"非法 MCP 端点地址（支持端口号、IP:端口 或 http/https）：{endpoint}")
    if endpoint.endswith("/sse") or endpoint.endswith("/mcp"):
        return endpoint
    tr = "http" if transport == "http" else "sse"
    return endpoint + ("/sse" if tr == "sse" else "/mcp")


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


def normalize_http_rpc_endpoint(endpoint: str) -> str:
    """规范化 GridStar 同款 HTTP-RPC 后端端点（支持纯端口号 1314、IP:端口 或 http/https）。"""
    ep = (endpoint or "").strip().rstrip("/")
    if not ep:
        raise err("VALIDATION_ERROR", "HTTP-RPC 端点不能为空")
    if ep.isdigit() and 1 <= int(ep) <= 65535:
        ep = f"http://127.0.0.1:{ep}"
    elif "://" not in ep and ":" in ep:
        ep = "http://" + ep
    parsed = urlparse(ep)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise err("VALIDATION_ERROR", f"非法 HTTP-RPC 地址（支持端口号、IP:端口 或 http/https）：{endpoint}")
    return ep


def _rpc_server_error(payload: Any) -> str:
    """与 gridstar_mcp/client.py 同口径：识别后端在 HTTP 200 JSON 中自报的业务失败。"""
    if not isinstance(payload, dict):
        return ""
    for key in ("error", "errorMessage", "error_message", "errMsg"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for key in ("success", "ok"):
        if payload.get(key) is False:
            return f"后端返回 {key}=false"
    if payload.get("failed") is True:
        return "后端返回 failed=true"
    return ""


async def acall_http_rpc(function: str, args: dict | None = None, endpoint: str = "",
                         timeout_ms: int = 300000) -> dict:
    """直接以 GridStar 同款 HTTP POST JSON 协议调用任意端口（如 1313 / 1314 / 1315），无需 MCP 中转。"""
    import httpx
    ep = normalize_http_rpc_endpoint(endpoint)
    timeout_s = max(5.0, float(timeout_ms or 300000) / 1000.0)
    started = time.time()
    body = {"function": function, "param": args or {}}
    try:
        async with httpx.AsyncClient(timeout=timeout_s, trust_env=False) as cli:
            r = await cli.post(ep, headers={"Content-Type": "application/json"}, json=body)
        if r.status_code >= 400:
            return {"ok": False, "tool": function, "args": args or {}, "result": None,
                    "error": f"HTTP {r.status_code}: {r.text[:400]}",
                    "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
        try:
            data = r.json()
        except Exception:
            return {"ok": True, "tool": function, "args": args or {}, "result": r.text, "error": None,
                    "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
        if not isinstance(data, dict):
            return {"ok": True, "tool": function, "args": args or {}, "result": data, "error": None,
                    "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
        result_val = data.get("result") if "result" in data else data
        err_txt = _rpc_server_error(data)
        explicit_ok = result_val is True or (isinstance(result_val, str) and result_val.strip().lower() == "true")
        if err_txt and not explicit_ok:
            return {"ok": False, "tool": function, "args": args or {}, "result": result_val, "error": err_txt,
                    "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
        return {"ok": True, "tool": function, "args": args or {}, "result": result_val, "error": None,
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
    except httpx.TimeoutException:
        return {"ok": False, "tool": function, "args": args or {}, "result": None,
                "error": f"TimeoutError: HTTP-RPC 调用超时（>{int(timeout_s)}s）",
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}
    except Exception as exc:
        return {"ok": False, "tool": function, "args": args or {}, "result": None,
                "error": f"{type(exc).__name__}: {exc}",
                "duration_ms": int((time.time() - started) * 1000), "endpoint": ep}


def call_tool(name: str, args: dict | None = None, endpoint: str | None = None,
              transport: str = "sse", timeout_ms: int = 300000,
              auth: str = "none", token: str = "") -> dict:
    """同步包装（供 mesh_engine 等同步线程使用）。"""
    return asyncio.run(acall_tool(name, args, endpoint=endpoint, transport=transport,
                                  timeout_ms=timeout_ms, auth=auth, token=token))


def probe_tools(endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> dict:
    """只探测 MCP 工具清单与连通性，不写数据库（供试连预览与 /mcp/clients/{cid}/test 使用）。

    transport='auto' 时自动按 SSE → Streamable HTTP（或已显式带 /mcp 时反序）依次探测，
    返回最终探测成功的 transport 与规范化 endpoint。
    """
    started = time.time()
    raw_ep = (endpoint or "").strip().rstrip("/")
    if transport == "auto":
        order = ("http", "sse") if raw_ep.endswith("/mcp") else ("sse", "http")
    else:
        order = (transport,)

    last_ep = ""
    last_tr = order[0]
    last_err = ""
    for tr in order:
        # 切换探测协议时，把上一轮自动拼接的 /sse 或 /mcp 剥掉再拼新协议
        candidate = raw_ep
        if transport == "auto" and candidate.endswith(("/sse", "/mcp")):
            if not ((tr == "sse" and candidate.endswith("/sse")) or (tr == "http" and candidate.endswith("/mcp"))):
                candidate = candidate.rsplit("/", 1)[0]
        ep = _normalize_endpoint(candidate, tr)
        last_ep, last_tr = ep, tr
        try:
            tools = list_tools(ep, tr, auth=auth, token=token)
            return {"endpoint": ep, "transport": tr, "status": "connected",
                    "tools_count": len(tools), "tools": tools, "error": "",
                    "latency_ms": int((time.time() - started) * 1000)}
        except Exception as exc:
            last_err = str(exc)
    return {"endpoint": last_ep, "transport": last_tr, "status": "error",
            "tools_count": 0, "tools": [], "error": last_err,
            "latency_ms": int((time.time() - started) * 1000)}


def register_client(name: str, endpoint: str, transport: str = "sse", auth: str = "none", token: str = "") -> dict:
    res = probe_tools(endpoint, transport, auth=auth, token=token)
    ep = res["endpoint"]
    real_tr = res["transport"]
    tools = res["tools"]
    status = res["status"]
    error = res["error"]
    cid = uid("mc-")
    tool_repo.insert_client(cid, name, ep, real_tr, auth, token, status,
                            json.dumps(tools, ensure_ascii=False), error, len(tools))
    tool_repo.insert_log("info" if status == "connected" else "error",
                         f"注册 MCP 客户端 {name} -> {ep}（{real_tr}）：{status}，发现 {len(tools)} 个工具 {error}")
    return {"client_id": cid, "name": name, "endpoint": ep, "transport": real_tr,
            "status": status, "tools_count": len(tools), "tools": tools,
            "error": error, "latency_ms": res["latency_ms"]}
