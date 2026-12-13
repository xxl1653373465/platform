"""缺陷会话 / 轮次 / 人工修复流水 / 分部件会话数据访问：
defect_session / defect_round / defect_manual_fix / part_session。

SQL 自 api/mesh_ops.py 原样搬移，语义零变化。
动态 patch 的字段白名单映射留在 API 层，本层只负责落库。
"""
from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- defect_session

def get_defect_session() -> dict | None:
    return one("SELECT * FROM defect_session WHERE id=1")


def init_defect_session(models_json: str) -> None:
    execute("""INSERT INTO defect_session(id,round,models_json,files_json,detections_json,
               judge_json,plan_json,clean_files_json,updated_at)
               VALUES(1,1,?,?, '{}','{}','{}','[]',?)""", (models_json, "[]", now()))


def patch_defect_session(fields: dict) -> None:
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE defect_session SET {cols},updated_at=? WHERE id=1", (*fields.values(), now()))


# ---------------------------------------------------------------- defect_round

def recent_rounds(limit: int) -> list[dict]:
    return query("SELECT * FROM defect_round ORDER BY round DESC LIMIT ?", (limit,))


def upsert_round(round_id: str, rnd: int, result: str, method_count: int,
                 before_count: int, after_count: int, note: str) -> None:
    execute("INSERT OR REPLACE INTO defect_round(round_id,round,result,method_count,before_count,after_count,note,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (round_id, rnd, result, method_count, before_count, after_count, note, now()))


# ---------------------------------------------------------------- defect_manual_fix

def recent_manual_fixes(limit: int) -> list[dict]:
    return query("SELECT * FROM defect_manual_fix ORDER BY created_at DESC LIMIT ?", (limit,))


def insert_manual_fix(fix_id: str, rnd: int, file: str, type_key: str, methods_json: str,
                      method_count: int, before_count: int, after_count: int,
                      simulated: int, matched: int, note: str, by_user: str) -> None:
    execute("""INSERT INTO defect_manual_fix(fix_id,round,file,type,methods_json,method_count,
               before_count,after_count,simulated,matched,note,by_user,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fix_id, rnd, file, type_key, methods_json, method_count, before_count, after_count,
             simulated, matched, note, by_user, now()))


# ---------------------------------------------------------------- part_session

def get_part_session() -> dict | None:
    return one("SELECT * FROM part_session WHERE id=1")


def init_part_session() -> None:
    execute("INSERT INTO part_session(id,parts_json,updated_at) VALUES(1,'[]',?)", (now(),))


def set_part_files(files_json: str) -> None:
    # 原实现此处不写 updated_at，保持原样
    execute("UPDATE part_session SET files_json=? WHERE id=1", (files_json,))


def patch_part_session(fields: dict) -> None:
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE part_session SET {cols},updated_at=? WHERE id=1", (*fields.values(), now()))


def upsert_parts(model_path: str, domain: str, parts_json: str, raw_count: int,
                 degraded: int, note: str) -> None:
    # v3.42 修复列错位：原 VALUES(1,?,?,?,?,0,?,?,?,?) 使 judge←raw_count、
    # raw_count←degraded、degraded←note、note←时间戳。judge 收到 int 会让
    # parts_confirm 的 judge!='ok' 恒真、确认闸门永久阻塞。judge='' / confirmed=0
    # 改字面量（与下方 ON CONFLICT 子句一致），raw_count/degraded/note/updated_at 各归其位。
    execute("""INSERT INTO part_session(id,model_path,domain,parts_json,judge,confirmed,raw_count,degraded,note,updated_at)
               VALUES(1,?,?,?,'',0,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET model_path=excluded.model_path,domain=excluded.domain,
               parts_json=excluded.parts_json,judge='',confirmed=0,raw_count=excluded.raw_count,
               degraded=excluded.degraded,note=excluded.note,updated_at=excluded.updated_at""",
            (model_path, domain, parts_json, raw_count, degraded, note, now()))


def set_part_judge(verdict: str) -> None:
    execute("UPDATE part_session SET judge=?, updated_at=? WHERE id=1", (verdict, now()))


def set_part_confirmed() -> None:
    execute("UPDATE part_session SET confirmed=1, updated_at=? WHERE id=1", (now(),))


# ---------------------------------------------------------------- 02 网格回退联动

def set_defect_loopback(reason: str) -> None:
    """02 网格回退联动 defect_session：**不 touch updated_at**（与原实现一致，
    区别于 patch_defect_session 的自动时间戳口径）。"""
    execute("UPDATE defect_session SET loopback=1, loop_reason=?, review='none', clean_files_json='[]' WHERE id=1",
            (reason,))
