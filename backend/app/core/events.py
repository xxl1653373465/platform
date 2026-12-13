from __future__ import annotations
import asyncio, json, threading
from typing import Any
from .db import execute, one, query, now, uid, transaction

_cond = threading.Condition()
_seq_cache = {"seq": 0}
# 纯异步 SSE 等待者集合：(event_loop, asyncio.Event)，由 publish() 跨线程唤醒，0 同步线程池占用
_async_waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()


def publish(event_type: str, payload: dict | None = None, *, correlation_id: str | None = None,
            producer: str = "PlatformAPI", node_id: str | None = None, causation_id: str | None = None) -> dict:
    # 将取号 MAX(seq)+1 与 INSERT 放入同一事务（db._lock 串行化），
    # 彻底消除并发发布触发 UNIQUE(seq) 冲突及 _cond/db._lock 交叉死锁风险。
    occurred = now()
    event_id = uid("ev-")
    pl = payload or {}
    pl_json = json.dumps(pl, ensure_ascii=False)
    corr = correlation_id or ""
    caus = causation_id or ""
    node = node_id or ""
    with transaction():
        row = one("SELECT COALESCE(MAX(seq),0) s FROM domain_event") or {"s": 0}
        seq = int(row["s"]) + 1
        execute("""INSERT INTO domain_event(event_id,seq,event_type,producer_id,producer_name,node_id,
                   correlation_id,causation_id,payload,occurred_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (event_id, seq, event_type, "", producer, node, corr, caus, pl_json, occurred))
    ev = {
        "event_id": event_id, "seq": seq, "type": event_type,
        "occurred_at": occurred, "producer": producer,
        "correlation_id": corr, "causation_id": caus,
        "node_id": node, "payload": pl,
    }
    with _cond:
        if seq > _seq_cache["seq"]:
            _seq_cache["seq"] = seq
        _cond.notify_all()
        waiters = list(_async_waiters)
    for loop, aev in waiters:
        try:
            loop.call_soon_threadsafe(aev.set)
        except Exception:
            pass
    return ev


def events_since(seq: int, limit: int = 500, correlation_id: str | None = None,
                 types: list[str] | None = None) -> list[dict]:
    sql = "SELECT * FROM domain_event WHERE seq>?"
    args: list[Any] = [seq]
    if correlation_id:
        sql += " AND correlation_id=?"; args.append(correlation_id)
    if types:
        sql += " AND event_type IN (%s)" % ",".join("?" * len(types)); args += types
    sql += " ORDER BY seq ASC LIMIT ?"; args.append(limit)
    rows = query(sql, args)
    out = []
    for r in rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except Exception:
            payload = {}
        out.append({"event_id": r["event_id"], "seq": r["seq"], "sse_id": str(r["seq"]),
                    "event_type": r["event_type"], "type": r["event_type"],
                    "producer": r["producer_name"], "producer_id": r["producer_id"],
                    "node_id": r["node_id"], "correlation_id": r["correlation_id"],
                    "causation_id": r["causation_id"], "payload": payload,
                    "occurred_at": r["occurred_at"]})
    return out


def wait_for_change(last_seq: int, timeout: float = 0.8) -> None:
    with _cond:
        if _seq_cache["seq"] <= last_seq:
            _cond.wait(timeout)


async def async_wait_for_change(last_seq: int, timeout: float = 5.0) -> None:
    """纯异步等待新事件（0 同步工作线程占用，由 publish() 经 call_soon_threadsafe 即时唤醒）。"""
    loop = asyncio.get_running_loop()
    aev = asyncio.Event()
    pair = (loop, aev)
    with _cond:
        if _seq_cache["seq"] > last_seq:
            return
        _async_waiters.add(pair)
    try:
        await asyncio.wait_for(aev.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        pass
    finally:
        with _cond:
            _async_waiters.discard(pair)


def sse_frame(ev: dict) -> str:
    data = json.dumps(ev, ensure_ascii=False)
    return f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {data}\n\n"
