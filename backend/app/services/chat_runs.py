"""进行中对话运行的内存登记 —— 会话状态徽章「进行中」、同会话互斥与主动取消的权威来源。

v3.49 问题1：/chat/sessions 要一眼看出 进行中 / 待确认 / 已结束。
Phase 2 加固：
- 线程安全（threading.Lock）；
- 支持 try_start() 同会话互斥，避免双请求交错写坏 chat_message/agent_plan；
- 绑定 run_id，finish(sid, run_id) 仅清理归属本次运行的登记，不误清后续运行；
- 绑定 cancel_cb，支持主动取消接口与 DELETE /chat/sessions 联动终止后台流/任务。
"""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Callable

_LOCK = threading.Lock()
_ACTIVE: dict[str, dict] = {}
_MAX_BUFFERED_EVENTS = 600


def _notify_sub(loop: asyncio.AbstractEventLoop, q: asyncio.Queue, item) -> None:
    def _put() -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            pass
    try:
        loop.call_soon_threadsafe(_put)
    except RuntimeError:
        pass


def _close_subscribers(subs: list) -> None:
    for loop, q in subs:
        _notify_sub(loop, q, None)


def _new_entry(rid: str, route: str, message: str, agent_name: str, sandbox: bool,
               cancel_cb: Callable[[], object] | None) -> dict:
    return {
        "run_id": rid,
        "route": route,
        "agent_name": agent_name or "",
        "sandbox": bool(sandbox),
        "message": (message or "")[:200],
        "started_at": time.time(),
        "cancel_cb": cancel_cb,
        "events": [],
        "subscribers": [],
    }


def start(sid: str, route: str = "", message: str = "",
          cancel_cb: Callable[[], object] | None = None,
          agent_name: str = "", sandbox: bool = False) -> str:
    if not sid:
        return ""
    rid = uuid.uuid4().hex[:12]
    with _LOCK:
        old = _ACTIVE.get(sid)
        old_subs = list(old.get("subscribers") or []) if old else []
        _ACTIVE[sid] = _new_entry(rid, route, message, agent_name, sandbox, cancel_cb)
    if old_subs:
        _close_subscribers(old_subs)
    return rid


def try_start(sid: str, route: str = "", message: str = "",
              cancel_cb: Callable[[], object] | None = None,
              agent_name: str = "", sandbox: bool = False) -> str | None:
    """若同会话尚无进行中任务则原子登记并返回 run_id；否则返回 None。"""
    if not sid:
        return ""
    rid = uuid.uuid4().hex[:12]
    with _LOCK:
        if sid in _ACTIVE:
            return None
        _ACTIVE[sid] = _new_entry(rid, route, message, agent_name, sandbox, cancel_cb)
    return rid


def set_cancel(sid: str, run_id: str, cancel_cb: Callable[[], object] | None) -> None:
    if not sid:
        return
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if cur and (not run_id or cur.get("run_id") == run_id):
            cur["cancel_cb"] = cancel_cb


def record_event(sid: str, run_id: str, ev: dict) -> None:
    """记录进行中运行的事件（合并相邻文本/思考片段）并广播给已重挂的订阅者。"""
    if not sid or not isinstance(ev, dict):
        return
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if not cur or (run_id and cur.get("run_id") != run_id):
            return
        buf: list[dict] = cur["events"]
        et = ev.get("type")
        if et in ("text_chunk", "reasoning_chunk") and buf and buf[-1].get("type") == et:
            # 合并相邻增量片段，既保完整重放又防长文本撑爆缓冲
            buf[-1] = {**buf[-1], "delta": (buf[-1].get("delta") or "") + (ev.get("delta") or ev.get("text") or "")}
        elif len(buf) < _MAX_BUFFERED_EVENTS or et in ("done", "error"):
            buf.append(dict(ev))
        subs = list(cur["subscribers"])
    for loop, q in subs:
        _notify_sub(loop, q, ev)


def subscribe(sid: str) -> tuple[dict | None, list[dict], asyncio.Queue | None, Callable[[], None]]:
    """原子获取进行中运行的元信息、历史缓冲快照与实时订阅队列（断线重连零漏帧）。"""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue(maxsize=512)
    pair = (loop, q)
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if not cur:
            return None, [], None, (lambda: None)
        info = {k: v for k, v in cur.items() if k not in ("cancel_cb", "events", "subscribers")}
        backlog = [dict(e) for e in cur["events"]]
        cur["subscribers"].append(pair)

    def unsub() -> None:
        with _LOCK:
            c = _ACTIVE.get(sid)
            if c and pair in c["subscribers"]:
                c["subscribers"].remove(pair)

    return info, backlog, q, unsub


def finish(sid: str, run_id: str | None = None) -> None:
    if not sid:
        return
    subs: list = []
    with _LOCK:
        cur = _ACTIVE.get(sid)
        if not cur:
            return
        if run_id is not None and cur.get("run_id") != run_id:
            return
        subs = list(cur.get("subscribers") or [])
        _ACTIVE.pop(sid, None)
    if subs:
        _close_subscribers(subs)


def cancel(sid: str) -> bool:
    """触发该会话进行中任务的取消回调并移除登记。返回是否命中进行中任务。"""
    if not sid:
        return False
    with _LOCK:
        cur = _ACTIVE.pop(sid, None)
    if not cur:
        return False
    subs = list(cur.get("subscribers") or [])
    if subs:
        _close_subscribers(subs)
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
            sid: {k: v for k, v in info.items() if k not in ("cancel_cb", "events", "subscribers")}
            for sid, info in _ACTIVE.items()
        }
