"""断点快照：阶段完成即落盘，会话恢复时还原计划与历史。

DeepAgent 原实现的问题：checkpoint.py 写了 182 行完整基础设施，
agent.py:434 也创建了 CheckpointManager，但**全包没有任何 save() 调用点**，
所谓「断点续跑」实际不存在。本模块把这条线真正接通：

- 保存时机：某个计划阶段（depth=1）刚变为 done 时存一份，避免每轮都写。
- 存储位置：SQLite agent_checkpoint 表（原为 data/checkpoints/*.json）。
- 恢复内容：计划树 + 最近对话（保持 role 序列合法）+ 当时的知识摘要。
"""
from __future__ import annotations

import json
import logging
import time

from ...core.db import uid
from ...repo import agent_repo

logger = logging.getLogger(__name__)

MAX_HISTORY_TAIL = 12     # 快照保留最近多少条消息
MAX_KEEP = 20             # 每个会话最多保留多少份快照


def save_if_phase_done(session, turn: int, t_start: float, kb_groups: dict | None = None) -> bool:
    """若有阶段刚完成则存一份快照。返回是否真的存了。

    只在「已完成阶段数」增加时写，避免每次 plan_update 都落盘。
    """
    planner = getattr(session, "planner", None)
    if not planner or not planner.plan:
        return False
    done_phases = [c for c in planner.plan.children if c.status == "done"]
    count = len(done_phases)
    last = getattr(session, "_ck_phase_count", 0)
    if count <= last:
        return False
    session._ck_phase_count = count
    phase = done_phases[-1]
    return save(session, phase.id, turn, t_start, kb_groups)


def save(session, phase_id: str, turn: int, t_start: float,
         kb_groups: dict | None = None) -> bool:
    """存一份快照。失败只记日志，不打断主循环。"""
    try:
        plan_json = json.dumps(session.planner.plan.to_dict(), ensure_ascii=False) \
            if session.planner and session.planner.plan else None
        tail = _safe_tail(session.history, MAX_HISTORY_TAIL)
        agent_repo.insert_checkpoint(
            uid("ck"), session.id, phase_id, plan_json,
            json.dumps(tail, ensure_ascii=False), turn,
            int((time.monotonic() - t_start) * 1000),
            json.dumps({k: len(v) for k, v in (kb_groups or {}).items()}, ensure_ascii=False))
        # 只留最近 MAX_KEEP 份，避免长会话把表撑大
        agent_repo.trim_checkpoints(session.id, MAX_KEEP)
        return True
    except Exception as exc:
        logger.warning("断点保存失败：%s", exc)
        return False


def last(session_id: str) -> dict | None:
    """取最近一份快照。"""
    try:
        return agent_repo.last_checkpoint(session_id)
    except Exception:
        return None


def list_checkpoints(session_id: str, limit: int = 20) -> list[dict]:
    try:
        return agent_repo.list_checkpoint_rows(session_id, limit)
    except Exception:
        return []


def restore(session, ck_id: str = "") -> dict:
    """把快照还原到会话对象上。

    Returns: {"ok":bool, "message":str, "turn":int, "phase_id":str}
    """
    row = agent_repo.get_checkpoint(ck_id) if ck_id else last(session.id)
    if not row:
        return {"ok": False, "message": "没有可用的断点快照", "turn": 0, "phase_id": ""}
    if row.get("session_id") and row["session_id"] != session.id:
        return {"ok": False, "message": "快照不属于当前会话，拒绝恢复", "turn": 0, "phase_id": ""}
    try:
        if row.get("plan_json"):
            session.planner.plan = session.planner._from_dict(json.loads(row["plan_json"]))
            session.planner._save()
        if row.get("history_json"):
            tail = json.loads(row["history_json"])
            if isinstance(tail, list) and tail:
                session.history = _safe_tail(tail, MAX_HISTORY_TAIL)
                session._dirty_from = len(session.history)
        session._ck_phase_count = len([c for c in (session.planner.plan.children
                                                  if session.planner.plan else [])
                                       if c.status == "done"])
        return {"ok": True, "message": f"已恢复到阶段 {row.get('phase_id', '')} 的快照",
                "turn": row.get("turn", 0), "phase_id": row.get("phase_id", "")}
    except Exception as exc:
        return {"ok": False, "message": f"恢复失败：{exc}", "turn": 0, "phase_id": ""}


def _safe_tail(history: list[dict], keep: int) -> list[dict]:
    """截取尾部若干条，并保证不以孤儿 tool 消息开头。

    OpenAI 协议要求 tool 消息前必须有带 tool_calls 的 assistant，
    从中间截断会导致恢复后第一次请求就 400。
    """
    tail = history[-keep:] if len(history) > keep else list(history)
    while tail and tail[0].get("role") == "tool":
        tail.pop(0)
    return tail
