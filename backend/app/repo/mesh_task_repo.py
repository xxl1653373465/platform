"""网格任务执行域数据访问：mesh_task / mesh_stage / mesh_review / mesh_artifact_version。

SQL 自 services/mesh_engine.py 原样搬移，语义零变化。
阶段推进/闸门判定/MCP 调用/报告生成仍留服务层；本层只承载 SQL。
口径注意：mesh_stage 更新不 touch updated_at（原实现如此）；
mesh_task 的状态更新均带 updated_at=now()，cancel/fail/complete 另带 finished_at。
跨域写（memory_ledger / flow_context / defect_session）分别归
memory_repo / flow_repo / mesh_repo，不在本模块。
"""
from __future__ import annotations

from ..core.db import execute, now, one


# ---------------------------------------------------------------- mesh_task 读

def get_task(task_id: str) -> dict | None:
    return one("SELECT * FROM mesh_task WHERE task_id=?", (task_id,))


# ---------------------------------------------------------------- mesh_stage

def get_stage(task_id: str, key: str) -> dict | None:
    return one("SELECT * FROM mesh_stage WHERE task_id=? AND stage_key=?", (task_id, key))


def patch_stage(task_id: str, key: str, fields: dict) -> None:
    """动态列更新（不 touch updated_at，与原实现一致）。"""
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE mesh_stage SET {cols} WHERE task_id=? AND stage_key=?",
            (*fields.values(), task_id, key))


def insert_stage(task_id: str, key: str, seq: int, name: str, tools: str) -> None:
    execute("""INSERT OR REPLACE INTO mesh_stage(task_id,stage_key,seq,name,tools,status,attempt,duration_ms,summary,note)
               VALUES(?,?,?,?,?,'pending',0,0,'','')""",
            (task_id, key, seq, name, tools))


def first_failed_stage(task_id: str) -> dict | None:
    return one("SELECT * FROM mesh_stage WHERE task_id=? AND status='failed' ORDER BY seq LIMIT 1",
               (task_id,))


def reset_stages(task_id: str) -> None:
    """restart 重试：全部阶段置 pending（清 duration/summary，保留 note）。"""
    execute("UPDATE mesh_stage SET status='pending', duration_ms=0, summary='' WHERE task_id=?",
            (task_id,))


def reset_failed_stages(task_id: str, seq) -> None:
    """resume 重试：失败阶段及其后续（seq>=）置 pending。"""
    execute("UPDATE mesh_stage SET status='pending' WHERE task_id=? AND seq>=? AND status='failed'",
            (task_id, seq))


def reset_stages_full(task_id: str) -> None:
    """rerun：全部阶段置 pending 且清 note（比 reset_stages 多清 note）。"""
    execute("UPDATE mesh_stage SET status='pending', duration_ms=0, summary='', note='' WHERE task_id=?",
            (task_id,))


# ---------------------------------------------------------------- mesh_task 写

def insert_task(task_id: str, title: str, project_id: str, pipeline: str, priority: str,
                owner: str, source: str, model_path: str, params_json: str) -> None:
    """建任务：status='draft'/stage='queue'/progress=0/approval='pending' 等字面量与原实现一致。"""
    execute("""INSERT INTO mesh_task(task_id,title,project_id,pipeline,status,stage,progress,priority,approval,
               owner,agent,eta,cells,mesh_file,quality,error_code,error_message,retryable,attempt,source,
               model_path,params_json,created_at,updated_at) VALUES(?,?,?,?,'draft','queue',0,?,'pending',?,?,?,?,?,?,?,?,0,0,?,?,?,?,?)""",
            (task_id, title, project_id, pipeline, priority, owner, "OrchestratorAgent", "20–40 min",
             "", "", "", "", "", source, model_path, params_json, now(), now()))


def approve_task(task_id: str) -> None:
    execute("UPDATE mesh_task SET approval='approved', status='queued', updated_at=? WHERE task_id=?",
            (now(), task_id))


def update_task_params(task_id: str, params_json: str, model_path: str) -> None:
    execute("UPDATE mesh_task SET params_json=?, model_path=?, updated_at=? WHERE task_id=?",
            (params_json, model_path, now(), task_id))


def requeue_task(task_id: str, attempt: int) -> None:
    execute("UPDATE mesh_task SET status='queued', attempt=?, error_code='', error_message='', retryable=0, updated_at=? WHERE task_id=?",
            (attempt, now(), task_id))


def rerun_task(task_id: str, params_json: str, model_path: str, attempt: int) -> None:
    execute("UPDATE mesh_task SET params_json=?, model_path=?, status='queued', attempt=?, stage='queue', "
            "progress=0, error_code='', error_message='', retryable=0, finished_at=NULL, updated_at=? WHERE task_id=?",
            (params_json, model_path, attempt, now(), task_id))


def cancel_task(task_id: str) -> None:
    execute("UPDATE mesh_task SET status='cancelled', updated_at=?, finished_at=? WHERE task_id=? AND status IN ('queued','running','draft','validating')",
            (now(), now(), task_id))


def fail_internal(task_id: str, message: str) -> None:
    execute("UPDATE mesh_task SET status='failed', error_code='INTERNAL_ERROR', error_message=?, retryable=1, updated_at=? WHERE task_id=?",
            (message, now(), task_id))


def start_task(task_id: str) -> None:
    execute("UPDATE mesh_task SET status='running', approval='approved', updated_at=? WHERE task_id=?",
            (now(), task_id))


def set_task_stage(task_id: str, key: str, progress) -> None:
    execute("UPDATE mesh_task SET stage=?, progress=?, updated_at=? WHERE task_id=?",
            (key, progress, now(), task_id))


def fail_task_stage(task_id: str, key: str, code: str, message: str, retryable: int, progress) -> None:
    execute("""UPDATE mesh_task SET status='failed', stage=?, error_code=?, error_message=?, retryable=?,
               progress=?, updated_at=?, finished_at=? WHERE task_id=?""",
            (key, code, message, retryable, progress, now(), now(), task_id))


def set_task_progress(task_id: str, progress) -> None:
    execute("UPDATE mesh_task SET progress=?, updated_at=? WHERE task_id=?", (progress, now(), task_id))


def complete_task(task_id: str, mesh_file: str, quality_json: str, cells) -> None:
    execute("""UPDATE mesh_task SET status='completed', stage='done', progress=100, mesh_file=?, quality=?,
               cells=?, updated_at=?, finished_at=? WHERE task_id=?""",
            (mesh_file, quality_json, cells, now(), now(), task_id))


# ---------------------------------------------------------------- 产物版本 / 人工确认

def insert_artifact_version(task_id: str, version: str, attempt: int, dir_: str, mesh_file: str,
                            cells, gates_passed: int, gates_total: int, sandbox: int) -> None:
    execute("""INSERT OR REPLACE INTO mesh_artifact_version(task_id,version,attempt,dir,mesh_file,cells,
               gates_passed,gates_total,sandbox,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (task_id, version, attempt, dir_, mesh_file, cells, gates_passed, gates_total, sandbox, now()))


def insert_review(task_id: str, verdict: str, reason: str, root_cause: str, reviewer: str) -> None:
    execute("""INSERT OR REPLACE INTO mesh_review(task_id,verdict,reason,root_cause,reviewer,updated_at)
               VALUES(?,?,?,?,?,?)""", (task_id, verdict, reason, root_cause, reviewer, now()))


def delete_reviews(task_id: str) -> None:
    execute("DELETE FROM mesh_review WHERE task_id=?", (task_id,))
