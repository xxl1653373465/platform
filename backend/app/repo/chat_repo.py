"""会话消息域数据访问（渐进收口）。

当前收口 chat.py::_accept_user 与 agent_mode.py::_accept_user_message 共用的
「落一条 user 消息」原子写入：取 MAX(seq)+1 与 INSERT 必须同一事务，否则 RAG
后台线程与智能体协程并发写同一会话会取到相同 MAX → 重复 seq、回放顺序错乱。
两处原来各写一份同构 SQL，现统一到此单点，后续加 UNIQUE 约束等只改这里。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query, transaction, uid


def insert_user_message(sid: str, content: str, *, bump_session: bool = False,
                        meta_json: str = "{}") -> int:
    """原子落一条 role=user 消息，返回新消息的 seq。

    bump_session=True 时顺带把 chat_session.updated_at 顶到当前：agent_mode 路线
    据此刷新侧栏「最近会话」排序；chat 路线由后续 session.persist 统一更新，
    故默认 False，保持两条路线各自原有的时间戳口径不变。
    """
    with transaction():
        seq0 = (one("SELECT COALESCE(MAX(seq),0) m FROM chat_message WHERE session_id=?",
                    (sid,)) or {"m": 0})["m"]
        new_seq = seq0 + 1
        execute("INSERT INTO chat_message(message_id,session_id,role,agent,content,meta,created_at,seq) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (uid("msg-"), sid, "user", "user", content, meta_json or "{}", now(), new_seq))
        if bump_session:
            execute("UPDATE chat_session SET updated_at=? WHERE session_id=?", (now(), sid))
    return new_seq


# ------------------------------------------------ v3.34：chat_memory.py / agent/session.py SQL 下沉
# 会话历史/摘要缓存/session_memory/会话创建与消息落库。
# 事务边界留服务层（session.persist），本层不开事务。

def history_rows(sid: str, limit: int) -> list[dict]:
    """role/content/seq 按 seq 倒序（服务层 reversed 转正序），过滤空正文、内部提示与已被取代片段。"""
    return query(
        "SELECT role, content, seq FROM chat_message "
        "WHERE session_id=? AND role IN ('user','assistant') "
        "AND TRIM(COALESCE(content,''))<>'' "
        "AND COALESCE(json_extract(meta,'$.internal'),0)=0 "
        "AND COALESCE(json_extract(meta,'$.superseded'),0)=0 "
        "ORDER BY seq DESC LIMIT ?", (sid, limit))


def get_context_summary(sid: str) -> dict | None:
    return one("SELECT context_summary FROM chat_session WHERE session_id=?", (sid,))


def set_context_summary(sid: str, summary: str) -> None:
    execute("UPDATE chat_session SET context_summary=? WHERE session_id=?", (summary, sid))


def session_memory_by_title(sid: str, title: str) -> dict | None:
    return one("SELECT id FROM session_memory WHERE session_id=? AND title=?", (sid, title))


def update_session_memory_value(mid: str, value: str) -> None:
    execute("UPDATE session_memory SET value=?, updated_at=? WHERE id=?", (value, now(), mid))


def update_session_memory_slot(mid: str, title: str, value: str) -> None:
    execute("UPDATE session_memory SET title=?, value=?, updated_at=? WHERE id=?",
            (title, value, now(), mid))


def insert_session_memory(mid: str, sid: str, kind: str, title: str, value: str) -> None:
    execute("INSERT INTO session_memory(id,session_id,kind,title,value,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?)", (mid, sid, kind, title, value, now(), now()))


def session_memory_ids_desc(sid: str) -> list[dict]:
    return query("SELECT id FROM session_memory WHERE session_id=? "
                 "ORDER BY COALESCE(updated_at, created_at) DESC, created_at DESC", (sid,))


def delete_session_memory(mid: str) -> None:
    execute("DELETE FROM session_memory WHERE id=?", (mid,))


def session_memory_prompt_rows(sid: str) -> list[dict]:
    return query("SELECT kind, title, value FROM session_memory WHERE session_id=? "
                 "ORDER BY created_at", (sid,))


def list_session_memories(sid: str) -> list[dict]:
    return query("SELECT id, kind, title, value, created_at, updated_at FROM session_memory "
                 "WHERE session_id=? ORDER BY created_at", (sid,))


# ---- agent/session.py：历史装载 / 消息落库 / 会话创建 ----

def message_rows_desc(sid: str, limit: int) -> list[dict]:
    return query("SELECT * FROM chat_message WHERE session_id=? ORDER BY seq DESC LIMIT ?",
                 (sid, limit))


def next_seq(sid: str) -> int:
    return int((one("SELECT MAX(seq) AS m FROM chat_message WHERE session_id=?",
                    (sid,)) or {}).get("m") or 0) + 1


def insert_message(sid: str, role: str, agent: str, content: str, meta_json: str, seq: int) -> None:
    """message_id 内部 uid('msg') 生成（与原实现一致）；列序 meta 在 created_at 前。"""
    execute("INSERT INTO chat_message(message_id,session_id,role,agent,content,meta,created_at,seq) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (uid("msg"), sid, role, agent, content, meta_json, now(), seq))


def touch_session(sid: str, ts: str) -> None:
    """ts 由服务层捕获一次、会话与根会话共用（与原实现一致）。"""
    execute("UPDATE chat_session SET updated_at=? WHERE session_id=?", (ts, sid))


def session_exists(sid: str) -> dict | None:
    return one("SELECT session_id FROM chat_session WHERE session_id=?", (sid,))


def insert_session(sid: str, title: str, agent: str, task_id: str, owner: str) -> None:
    execute("INSERT INTO chat_session(session_id,title,agent,task_id,created_at,updated_at,owner) "
            "VALUES(?,?,?,?,?,?,?)", (sid, title, agent, task_id, now(), now(), owner))
