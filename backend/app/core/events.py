from __future__ import annotations
import json, threading
from typing import Any
from .db import execute, one, query, now, uid

_cond = threading.Condition()
_seq_cache = {"seq": 0}


def _next_seq() -> int:
    with _cond:
        row = one("SELECT COALESCE(MAX(seq),0) s FROM domain_event") or {"s": 0}
        seq = int(row["s"]) + 1
        _seq_cache["seq"] = seq
        return seq


def publish(event_type: str, payload: dict | None = None, *, correlation_id: str | None = None,
            producer: str = "PlatformAPI", node_id: str | None = None, causation_id: str | None = None) -> dict:
    seq = _next_seq()
    ev = {
        "event_id": uid("ev-"), "seq": seq, "type": event_type,
        "occurred_at": now(), "producer": producer,
        "correlation_id": correlation_id or "", "causation_id": causation_id or "",
        "node_id": node_id or "", "payload": payload or {},
    }
    execute("""INSERT INTO domain_event(event_id,seq,event_type,producer_id,producer_name,node_id,
               correlation_id,causation_id,payload,occurred_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (ev["event_id"], seq, event_type, "", producer, ev["node_id"], ev["correlation_id"],
             ev["causation_id"], json.dumps(ev["payload"], ensure_ascii=False), ev["occurred_at"]))
    with _cond:
        _cond.notify_all()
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


def sse_frame(ev: dict) -> str:
    data = json.dumps(ev, ensure_ascii=False)
    return f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {data}\n\n"
