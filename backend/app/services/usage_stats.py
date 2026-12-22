"""大模型 Token 用量统计与实测校验服务（自 GridStarAgent `usage_stats.py` 合并适配）。

直接聚合 `chat_message` 中所有可见助手回复的 `meta.usage`（兼顾 RAG 路线与 Agent 路线），
上游未回传 usage 时以中文友好估算兜底并明确区分 `measured` 与 `estimated`，零侵入、无需新表。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..core.db import query
from .document_loader import estimate_tokens


def _extract_usage(meta: dict, content: str) -> tuple[int, int, bool]:
    u = meta.get("usage")
    if isinstance(u, dict):
        inp = int(u.get("input") or u.get("prompt_tokens") or u.get("input_tokens") or 0)
        out = int(u.get("output") or u.get("completion_tokens") or u.get("output_tokens") or 0)
        tot = int(u.get("total") or u.get("total_tokens") or 0)
        if inp > 0 or out > 0:
            return inp, out, True
        if tot > 0:
            est_out = min(tot, estimate_tokens(content))
            return max(0, tot - est_out), est_out, True
    # 估算兜底
    est_out = estimate_tokens(content)
    return 0, est_out, False


def aggregate(days: int = 7) -> dict:
    days = int(days or 0)
    params: list = []
    where = (
        "role='assistant' AND TRIM(COALESCE(content,''))<>'' "
        "AND COALESCE(json_extract(meta,'$.internal'),0)=0 "
        "AND COALESCE(json_extract(meta,'$.superseded'),0)=0"
    )
    if days > 0:
        cutoff = (datetime.now(timezone.utc).astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
        where += " AND created_at >= ?"
        params.append(cutoff)

    rows = query(
        f"SELECT content, meta, agent, created_at FROM chat_message WHERE {where} ORDER BY created_at ASC",
        tuple(params),
    )

    total_in = total_out = 0
    measured_turns = estimated_turns = 0
    lat_sum = lat_cnt = 0
    by_day: dict[str, dict] = {}
    by_model: dict[str, dict] = {}
    by_route: dict[str, dict] = {
        "rag": {"turns": 0, "input": 0, "output": 0, "total": 0},
        "agent": {"turns": 0, "input": 0, "output": 0, "total": 0},
    }

    for r in rows:
        try:
            meta = json.loads(r.get("meta") or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        inp, out, measured = _extract_usage(meta, r.get("content") or "")
        tot = inp + out
        total_in += inp
        total_out += out
        if measured:
            measured_turns += 1
        else:
            estimated_turns += 1

        lat = int(meta.get("latency_ms") or 0)
        if lat > 0:
            lat_sum += lat
            lat_cnt += 1

        day = str(r.get("created_at") or "")[:10] or "unknown"
        d_bucket = by_day.setdefault(day, {"day": day, "input": 0, "output": 0, "total": 0, "turns": 0})
        d_bucket["input"] += inp
        d_bucket["output"] += out
        d_bucket["total"] += tot
        d_bucket["turns"] += 1

        model_key = str(meta.get("model_label") or meta.get("model") or "未标注模型").strip() or "未标注模型"
        m_bucket = by_model.setdefault(
            model_key,
            {"model": model_key, "input": 0, "output": 0, "total": 0, "turns": 0, "measured": 0},
        )
        m_bucket["input"] += inp
        m_bucket["output"] += out
        m_bucket["total"] += tot
        m_bucket["turns"] += 1
        if measured:
            m_bucket["measured"] += 1

        route = "agent" if meta.get("route") == "agent" else "rag"
        rb = by_route[route]
        rb["turns"] += 1
        rb["input"] += inp
        rb["output"] += out
        rb["total"] += tot

    grand_total = total_in + total_out
    models_list = sorted(by_model.values(), key=lambda x: x["total"], reverse=True)
    for m in models_list:
        m["share_pct"] = round((m["total"] / grand_total) * 100, 1) if grand_total > 0 else 0.0

    series = sorted(by_day.values(), key=lambda x: x["day"])
    turns = measured_turns + estimated_turns
    return {
        "days": days,
        "overview": {
            "total_tokens": grand_total,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "turns": turns,
            "measured_turns": measured_turns,
            "estimated_turns": estimated_turns,
            "measured_pct": round((measured_turns / turns) * 100, 1) if turns else 0.0,
            "avg_latency_ms": int(lat_sum / lat_cnt) if lat_cnt else 0,
        },
        "series": series,
        "by_model": models_list,
        "by_route": by_route,
    }
