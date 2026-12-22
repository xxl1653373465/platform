"""智能体域数据访问：agent_def / agent_plan / agent_checkpoint / agent_tool_call。

SQL 自 services/agent_registry.py 与 services/agent/{planner,checkpoint,tool_exec}.py
原样搬移，语义零变化。校验/裁剪/提示词组装/状态机仍留服务层；本层只承载 SQL。
事务边界留服务层（ensure_seed / save_agent 的 transaction），本层不开事务。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- agent_def

def any_agent() -> dict | None:
    return one("SELECT agent_id FROM agent_def LIMIT 1")


def insert_builtin_agent(agent_id: str, name: str, category: str, description: str,
                         system_prompt: str, tools_json: str, skills_json: str,
                         model_id: str, is_dispatcher: int,
                         tools_mode: str = "mounted", skills_mode: str = "mounted",
                         knowledge_mode: str = "mounted") -> None:
    """种子内置智能体：enabled=1/builtin=1 字面量与原实现一致。"""
    execute("""INSERT INTO agent_def(agent_id,name,category,description,system_prompt,
               tools_json,skills_json,model_id,is_dispatcher,enabled,builtin,
               tools_mode,skills_mode,knowledge_mode,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,1,1,?,?,?,?,?)""",
            (agent_id, name, category, description, system_prompt, tools_json, skills_json,
             model_id, is_dispatcher, tools_mode, skills_mode, knowledge_mode, now(), now()))


def list_agent_rows(category: str = "", enabled_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM agent_def"
    conds, args = [], []
    if category:
        conds.append("category=?"); args.append(category)
    if enabled_only:
        conds.append("enabled=1")
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY is_dispatcher DESC, category, created_at"
    return query(sql, args)


def get_agent_row(agent_id: str) -> dict | None:
    return one("SELECT * FROM agent_def WHERE agent_id=?", (agent_id,))


def dispatcher_row() -> dict | None:
    return one("SELECT * FROM agent_def WHERE is_dispatcher=1 AND enabled=1 "
               "ORDER BY created_at LIMIT 1")


def update_agent_row(agent_id: str, name: str, category: str, description: str,
                     system_prompt: str, tools_json: str, skills_json: str, model_id: str,
                     is_dispatcher: int, enabled: int, rag_mode: str,
                     knowledge_libs_json: str, memory_enabled: int, domain: str,
                     tools_mode: str = "mounted", skills_mode: str = "mounted",
                     knowledge_mode: str = "mounted") -> None:
    execute("""UPDATE agent_def SET name=?,category=?,description=?,system_prompt=?,
               tools_json=?,skills_json=?,model_id=?,is_dispatcher=?,enabled=?,
               rag_mode=?,knowledge_libs_json=?,memory_enabled=?,domain=?,
               tools_mode=?,skills_mode=?,knowledge_mode=?,updated_at=?
               WHERE agent_id=?""",
            (name, category, description, system_prompt, tools_json, skills_json, model_id,
             is_dispatcher, enabled, rag_mode, knowledge_libs_json, memory_enabled, domain,
             tools_mode, skills_mode, knowledge_mode, now(), agent_id))


def insert_agent_row(agent_id: str, name: str, category: str, description: str,
                     system_prompt: str, tools_json: str, skills_json: str, model_id: str,
                     is_dispatcher: int, enabled: int, rag_mode: str,
                     knowledge_libs_json: str, memory_enabled: int, domain: str,
                     tools_mode: str = "mounted", skills_mode: str = "mounted",
                     knowledge_mode: str = "mounted") -> None:
    """新建智能体：builtin=0 字面量与原实现一致。"""
    execute("""INSERT INTO agent_def(agent_id,name,category,description,system_prompt,
               tools_json,skills_json,model_id,is_dispatcher,enabled,builtin,
               rag_mode,knowledge_libs_json,memory_enabled,domain,
               tools_mode,skills_mode,knowledge_mode,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?)""",
            (agent_id, name, category, description, system_prompt, tools_json, skills_json,
             model_id, is_dispatcher, enabled, rag_mode, knowledge_libs_json, memory_enabled,
             domain, tools_mode, skills_mode, knowledge_mode, now(), now()))


def delete_agent_row(agent_id: str) -> None:
    execute("DELETE FROM agent_def WHERE agent_id=?", (agent_id,))


# ---------------------------------------------------------------- agent_plan

def get_plan_row(session_id: str) -> dict | None:
    # P1-3：只加载 active 计划；archived 旧任务不注入当前上下文
    return one("SELECT plan_json,run_id,status,user_text FROM agent_plan "
               "WHERE session_id=? AND COALESCE(status,'active')='active'", (session_id,))


def upsert_plan(session_id: str, plan_json: str | None, title: str, done: int, total: int,
                run_id: str = "", user_text: str = "") -> None:
    execute(
        """INSERT INTO agent_plan(session_id,plan_json,title,done,total,run_id,user_text,status,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(session_id) DO UPDATE SET
             plan_json=excluded.plan_json, title=excluded.title,
             done=excluded.done, total=excluded.total,
             run_id=excluded.run_id, user_text=excluded.user_text,
             status=excluded.status, updated_at=excluded.updated_at""",
        (session_id, plan_json, title, done, total, run_id or "", user_text or "", "active", now()))


def archive_plan(session_id: str) -> None:
    """P1-3：归档当前计划（不删除，保留历史），供新任务重建。"""
    execute("UPDATE agent_plan SET status='archived', updated_at=? WHERE session_id=?",
            (now(), session_id))


# ---------------------------------------------------------------- agent_note（草稿纸）

def put_note(session_id: str, key: str, value: str) -> None:
    execute("""INSERT INTO agent_note(session_id,key,value,updated_at) VALUES(?,?,?,?)
               ON CONFLICT(session_id,key) DO UPDATE SET
                 value=excluded.value, updated_at=excluded.updated_at""",
            (session_id, key, value, now()))


def get_note(session_id: str, key: str) -> str | None:
    row = one("SELECT value FROM agent_note WHERE session_id=? AND key=?", (session_id, key))
    return row.get("value") if row else None


def list_notes(session_id: str) -> list[dict]:
    return query("SELECT key,value,updated_at FROM agent_note WHERE session_id=? "
                 "ORDER BY updated_at DESC LIMIT 50", (session_id,))


def delete_plan(session_id: str) -> None:
    execute("DELETE FROM agent_plan WHERE session_id=?", (session_id,))


# ---------------------------------------------------------------- agent_checkpoint

def insert_checkpoint(ck_id: str, session_id: str, phase_id: str, plan_json: str | None,
                      history_json: str, turn: int, elapsed_ms: int, knowledge_json: str) -> None:
    execute(
        """INSERT INTO agent_checkpoint(ck_id,session_id,phase_id,plan_json,history_json,
           turn,elapsed_ms,knowledge_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        (ck_id, session_id, phase_id, plan_json, history_json, turn, elapsed_ms, knowledge_json, now()))


def trim_checkpoints(session_id: str, keep: int) -> None:
    execute(
        """DELETE FROM agent_checkpoint WHERE session_id=? AND ck_id NOT IN
           (SELECT ck_id FROM agent_checkpoint WHERE session_id=?
            ORDER BY created_at DESC LIMIT ?)""",
        (session_id, session_id, keep))


def last_checkpoint(session_id: str) -> dict | None:
    return one("SELECT * FROM agent_checkpoint WHERE session_id=? "
               "ORDER BY created_at DESC LIMIT 1", (session_id,))


def list_checkpoint_rows(session_id: str, limit: int) -> list[dict]:
    return query("SELECT ck_id,phase_id,turn,elapsed_ms,created_at FROM agent_checkpoint "
                 "WHERE session_id=? ORDER BY created_at DESC LIMIT ?", (session_id, limit))


def get_checkpoint(ck_id: str) -> dict | None:
    return one("SELECT * FROM agent_checkpoint WHERE ck_id=?", (ck_id,))


# ---------------------------------------------------------------- agent_tool_call

def insert_tool_call(call_id: str, session_id: str, turn: int, tool_name: str, args_json: str,
                     result: str, ok: int, verdict: str, duration_ms: int,
                     run_id: str = "") -> None:
    execute(
        """INSERT INTO agent_tool_call(call_id,session_id,turn,tool_name,args_json,
           result,ok,verdict,duration_ms,run_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (call_id, session_id, turn, tool_name, args_json, result, ok, verdict,
         duration_ms, run_id or "", now()))


# ---------------------------------------------------------------- agent_turn_trace

def insert_turn_trace(trace_id: str, run_id: str, session_id: str, turn: int,
                      model: str, sys_chars: int, msg_chars: int, tool_chars: int,
                      prompt_tokens: int, completion_tokens: int, stop_reason: str,
                      tool_calls: int, latency_ms: int) -> None:
    """P0-6：写一条逐轮 LLM trace。失败不影响主流程（调用方吞异常）。"""
    execute(
        """INSERT INTO agent_turn_trace(trace_id,run_id,session_id,turn,model,
           sys_chars,msg_chars,tool_chars,prompt_tokens,completion_tokens,
           stop_reason,tool_calls,latency_ms,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (trace_id, run_id or "", session_id, turn, model or "", sys_chars, msg_chars,
         tool_chars, prompt_tokens, completion_tokens, stop_reason or "",
         tool_calls, latency_ms, now()))
