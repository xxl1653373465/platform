"""流程上下文（flow_context 单行 id=1）数据访问。

SQL 自 api/flow.py 与 api/mesh_ops.py 原样搬移，语义零变化。
动态 patch 的字段白名单映射留在 API 层（body→列名），本层只负责落库。
"""
from ..core.db import execute, now, one


def get_context_row() -> dict:
    r = one("SELECT * FROM flow_context WHERE id=1")
    if not r:
        execute("INSERT INTO flow_context(id,v,updated_at) VALUES(1,1,?)", (now(),))
        r = one("SELECT * FROM flow_context WHERE id=1")
    assert r is not None  # 刚插入 id=1 行，必存在
    return r


def patch_context(fields: dict) -> None:
    """fields 为列名→值（API 层已完成白名单过滤与 JSON 序列化）。"""
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE flow_context SET {cols},updated_at=? WHERE id=1", (*fields.values(), now()))


def set_identified(dir_: str, defects: int) -> None:
    execute("UPDATE flow_context SET dir=?, defects=?, updated_at=? WHERE id=1", (dir_, defects, now()))


def set_plan_executed(defects: int, plan: int, clean_files_json: str, clean_dir: str) -> None:
    execute("""UPDATE flow_context SET defects=?, plan=?, plan_executed=1, clean_files=?, clean_dir=?, updated_at=?
               WHERE id=1""", (defects, plan, clean_files_json, clean_dir, now()))


def set_clean_pass(clean_files_json: str) -> None:
    execute("UPDATE flow_context SET clean_files=?, plan_executed=1, updated_at=? WHERE id=1",
            (clean_files_json, now()))


def set_review_fail(reason: str) -> None:
    execute("UPDATE flow_context SET clean_files='[]', plan_executed=0, last_error=?, updated_at=? WHERE id=1",
            (reason, now()))


def set_parts_confirmed() -> None:
    execute("UPDATE flow_context SET parts_confirmed=1, wrong_parts=0, updated_at=? WHERE id=1", (now(),))


def set_wrong_parts() -> None:
    execute("UPDATE flow_context SET wrong_parts=1, updated_at=? WHERE id=1", (now(),))


def handover(clean_files_json: str, clean_dir: str) -> None:
    execute("""UPDATE flow_context SET clean_files=?, clean_dir=?, plan_executed=1, parts_confirmed=0,
               updated_at=? WHERE id=1""", (clean_files_json, clean_dir, now()))


def set_mesh_loopback(reason: str) -> None:
    """02 网格人工判定几何缺陷 → 回退 02A（mesh_engine.review_task 用，字面量与原实现一致）。"""
    execute("""UPDATE flow_context SET loopback=1, loop_reason=?, review='none', clean_files='[]',
               parts_confirmed=0, updated_at=? WHERE id=1""", (reason, now()))
