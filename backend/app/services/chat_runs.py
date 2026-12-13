"""进行中对话运行的内存登记 —— 会话状态徽章「进行中」、同会话互斥与主动取消的权威来源。

v3.49 问题1：/chat/sessions 要一眼看出 进行中 / 待确认 / 已结束。
Phase 2 加固：
- 线程安全（threading.Lock）；
- 支持 try_start() 同会话互斥，避免双请求交错写坏 chat_message/agent_plan；
- 绑定 run_id，finish(sid, run_id) 仅清理归属本次运行的登记，不误清后续运行；
- 绑定 cancel_cb，支持主动取消接口与 DELETE /chat/sessions 联动终止后台流/任务。
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Callable

_LOCK = threading.Lock()
_ACTIVE: dict[str, dict] = {}


def start(sid: str, route: str = "", message: str = "",
          cancel_cb: Callable[[], object] | None = None) -> str:
    if not sid:
        return ""
    rid = uuid.uuid4().hex[:12]
    with _LOCK:
        _ACTIVE[sid] = {
            "run_id": rid,
            "route": route,
            "message": (message or "")[:200],
            "started_at": time.time(),
            "cancel_cb": cancel_cb,
        }
    return rid


def try_start(sid: str, route: str = "", message: str = "",
              cancel_cb: Callable[[], object] | None = None) -> str | None:
    """若同会话尚无进行中任务则原子登记并返回 run_id；否则返回 None。"""
    if not sid:
        return ""
    rid = uuid.uuid4().hex[:12]
    with _LOCK:
        if sid in _ACTIVE:
            return None
        _ACTIVE[sid] = {
            "run_id": rid,
            "route": route,
            "message": (message or "")[:200],
            "started_at": time.time(),
            "cancel_cb": cancel_cb,
        }
    return rid


def set_cancel(sid: str, run_id: str, cancel_cb: Callable[[], object] | None) -> None:
    if not sid:
        return
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if cur and (not run_id or cur.get("run_id") == run_id):
            cur["cancel_cb"] = cancel_cb


def finish(sid: str, run_id: str | None = None) -> None:
    if not sid:
        return
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if not cur:
            return
        if run_id is not None and cur.get("run_id") != run_id:
            return
        _ACTIVE.pop(sid, None)


def cancel(sid: str) -> bool:
    """触发该会话进行中任务的取消回调并移除登记。返回是否命中进行中任务。"""
    if not sid:
        return False
    with _LOCK:
        cur = _ACTIVE.pop(sid, None)
    if not cur:
        return False
    cb = cur.get("cancel_cb")
    if callable(cb):
        try:
            cb()
        except Exception:
            pass
    return True


def is_running(sid: str) -> bool:
    with _LOCK:
        return sid in _ACTIVE


def snapshot() -> dict:
    with _LOCK:
        return {
            sid: {k: v for k, v in info.items() if k != "cancel_cb"}
            for sid, info in _ACTIVE.items()
        }
