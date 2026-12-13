"""记忆三表（memory_param / memory_experience / memory_ledger）数据访问。

SQL 唯一落点：api/memory.py 不再直写 SQL。
列白名单属于数据完整性约束，收敛在本模块。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query

# 界面可编辑列白名单（其余字段一律忽略，防止越权改 owner/status 等）
PARAM_EDITABLE = ("key", "value", "scope", "confidence")
EXPERIENCE_EDITABLE = ("title", "statement", "evidence", "scope")


# ---------------------------------------------------------------- 参数记忆

def list_params(scope: str = "") -> list[dict]:
    sql = "SELECT * FROM memory_param WHERE 1=1"
    args: list = []
    if scope:
        sql += " AND scope=?"
        args.append(scope)
    sql += " ORDER BY updated_at DESC"
    return query(sql, args)


def add_param(pid: str, *, key: str, value: str, scope: str, source_task: str,
              confidence: float, domain: str, model: str, part: str,
              owner: str, team: str, project: str) -> None:
    execute("""INSERT INTO memory_param(id,key,value,scope,source_task,confidence,status,updated_at,domain,model,part,owner,team,project)
               VALUES(?,?,?,?,?,?,'pending',?,?,?,?,?,?,?)""",
            (pid, key, value, scope, source_task, confidence, now(),
             domain, model, part, owner, team, project))


def update_param(pid: str, fields: dict) -> None:
    allowed = {k: v for k, v in fields.items() if k in PARAM_EDITABLE}
    if not allowed:
        return
    cols = ",".join(f"{k}=?" for k in allowed)
    execute(f"UPDATE memory_param SET {cols},updated_at=? WHERE id=?",
            (*allowed.values(), now(), pid))


def delete_param(pid: str) -> None:
    execute("DELETE FROM memory_param WHERE id=?", (pid,))


# ---------------------------------------------------------------- 经验记忆

def list_experiences() -> list[dict]:
    return query("SELECT * FROM memory_experience ORDER BY updated_at DESC")


def get_experience(eid: str) -> dict | None:
    return one("SELECT * FROM memory_experience WHERE id=?", (eid,))


def update_experience(eid: str, fields: dict) -> None:
    allowed = {k: v for k, v in fields.items() if k in EXPERIENCE_EDITABLE}
    if not allowed:
        return
    cols = ",".join(f"{k}=?" for k in allowed)
    execute(f"UPDATE memory_experience SET {cols},updated_at=? WHERE id=?",
            (*allowed.values(), now(), eid))


def delete_experience(eid: str) -> None:
    execute("DELETE FROM memory_experience WHERE id=?", (eid,))


# ---------------------------------------------------------------- 任务台账

def list_ledger() -> list[dict]:
    return query("SELECT * FROM memory_ledger ORDER BY updated_at DESC")


def upsert_ledger(task_id: str, result: str, lesson: str, reusable_params: str,
                  artifacts: str, scope: str, project: str) -> None:
    """网格任务完成/人工采纳时沉淀台账（mesh_engine 用，INSERT OR REPLACE 口径）。"""
    execute("""INSERT OR REPLACE INTO memory_ledger(task_id,result,lesson,reusable_params,artifacts,updated_at,scope,project)
               VALUES(?,?,?,?,?,?,?,?)""",
            (task_id, result, lesson, reusable_params, artifacts, now(), scope, project))
