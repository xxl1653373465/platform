"""共享 httpx 连接池（同步 + 按 event_loop 绑定的异步客户端）。

消除长 Agent 多轮循环、流式问答、Embedding 与 Rerank 每次请求反复经历 TCP/TLS 握手
与端口耗尽的问题。按请求传入独立 timeout 参数，在 FastAPI lifespan shutdown 时统一关闭。
"""
from __future__ import annotations

import asyncio
import threading

import httpx

_LOCK = threading.Lock()
_SYNC_CLIENT: httpx.Client | None = None
_ASYNC_CLIENTS: dict[int, httpx.AsyncClient] = {}

_LIMITS = httpx.Limits(max_connections=64, max_keepalive_connections=24, keepalive_expiry=60.0)


def sync_client() -> httpx.Client:
    """获取进程级共享同步 httpx.Client（线程安全）。"""
    global _SYNC_CLIENT
    with _LOCK:
        if _SYNC_CLIENT is None or _SYNC_CLIENT.is_closed:
            _SYNC_CLIENT = httpx.Client(limits=_LIMITS, timeout=httpx.Timeout(90.0, connect=20.0))
        return _SYNC_CLIENT


def async_client() -> httpx.AsyncClient:
    """获取当前运行事件循环绑定的共享 httpx.AsyncClient（兼容 pytest/多 loop 离线脚本）。"""
    loop_id = id(asyncio.get_running_loop())
    cli = _ASYNC_CLIENTS.get(loop_id)
    if cli is None or cli.is_closed:
        # 清理已失效旧循环的键，防止字典增长
        if len(_ASYNC_CLIENTS) > 16:
            for k in list(_ASYNC_CLIENTS.keys()):
                if k != loop_id:
                    _ASYNC_CLIENTS.pop(k, None)
        cli = httpx.AsyncClient(limits=_LIMITS, timeout=httpx.Timeout(120.0, connect=30.0))
        _ASYNC_CLIENTS[loop_id] = cli
    return cli


async def aclose_all() -> None:
    """应用停机清理：关闭同步与异步共享连接池。"""
    global _SYNC_CLIENT
    with _LOCK:
        sc = _SYNC_CLIENT
        _SYNC_CLIENT = None
    if sc is not None and not sc.is_closed:
        try:
            sc.close()
        except Exception:
            pass
    for k in list(_ASYNC_CLIENTS.keys()):
        ac = _ASYNC_CLIENTS.pop(k, None)
        if ac is not None and not ac.is_closed:
            try:
                await ac.aclose()
            except Exception:
                pass
