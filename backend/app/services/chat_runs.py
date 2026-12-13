"""进行中对话运行的内存登记 —— 会话状态徽章「进行中」的单一权威来源。

v3.49 问题1：/chat/sessions 要一眼看出 进行中 / 待确认 / 已结束。
「进行中」无法从落库数据推断（流式回答尚未落库），故用进程内登记：
RAG 流式与智能体循环在开始时 start()、结束时 finish()。智能体路线已把
循环与 HTTP 响应解耦（断连后台跑完），finish() 在后台任务真正结束时才调用，
因此「切走页面」不会把进行中的会话误判为已结束。

单进程部署下这是权威来源；服务重启后登记清空，运行中的流也随之中断，语义自洽。
"""
from __future__ import annotations

import time

_ACTIVE: dict[str, dict] = {}


def start(sid: str, route: str = "", message: str = "") -> None:
    if not sid:
        return
    _ACTIVE[sid] = {"route": route, "message": (message or "")[:200],
                    "started_at": time.time()}


def finish(sid: str) -> None:
    _ACTIVE.pop(sid, None)


def is_running(sid: str) -> bool:
    return sid in _ACTIVE


def snapshot() -> dict:
    return dict(_ACTIVE)
