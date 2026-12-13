"""知识分类维度域数据访问：kb_facet / kb_tag / kb_entry_tag / kb_view / kb_facet_removed。

SQL 自 services/knowledge/facets.py 原样搬移，语义零变化。
业务逻辑（章节树组装、单选维去重、防成环、自动打标评分、投影口径、执行期分组）
留在 services/knowledge/facets.py；knowledge_entry 的读写走 knowledge_repo（跨域），
taxonomy_link 的清理走 taxonomy_repo（跨域）。

注意：本域动态 UPDATE **不**自动 touch updated_at（kb_facet/kb_tag 无该列，
kb_view 的更新口径与原服务一致），故 _update 与 knowledge_repo 的版本不同。
"""
from __future__ import annotations

from ..core.db import execute, one, query, now


def _update(table: str, key_col: str, key_val: str, fields: dict) -> None:
    """列白名单动态 UPDATE。fields 必须由调用方按白名单过滤；不附加 updated_at。"""
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols} WHERE {key_col}=?", (*fields.values(), key_val))


def _in(ids: list) -> str:
    return ",".join("?" * len(ids))


# ---------------------------------------------------------------- 维度 kb_facet
def list_facet_rows() -> list[dict]:
    return query("SELECT * FROM kb_facet ORDER BY sort, created_at")


def get_facet(fid: str) -> dict | None:
    return one("SELECT * FROM kb_facet WHERE facet_id=?", (fid,))


def max_facet_sort() -> int:
    return (one("SELECT MAX(sort) m FROM kb_facet") or {}).get("m") or 0


def insert_facet(fid: str, name: str, description: str, color: str, multi: int,
                 sort: int, ts: str) -> None:
    execute("""INSERT INTO kb_facet(facet_id,name,description,color,multi,builtin,sort,created_at)
               VALUES(?,?,?,?,?,0,?,?)""", (fid, name, description, color, multi, sort, ts))


def seed_facet(fid: str, name: str, description: str, color: str, multi: int,
               sort: int, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO kb_facet
                   (facet_id,name,description,color,multi,builtin,sort,created_at)
                   VALUES(?,?,?,?,?,1,?,?)""", (fid, name, description, color, multi, sort, ts))


def update_facet(fid: str, fields: dict) -> None:
    _update("kb_facet", "facet_id", fid, fields)


def delete_facet_row(fid: str) -> None:
    execute("DELETE FROM kb_facet WHERE facet_id=?", (fid,))


def count_facet_entries(fid: str) -> int:
    # JOIN knowledge_entry 排除孤儿关联，维度徽标与点进去的实际条数一致
    return (one("""SELECT COUNT(DISTINCT t.entry_id) c FROM kb_entry_tag t
                   JOIN kb_tag g ON g.tag_id=t.tag_id
                   JOIN knowledge_entry e ON e.entry_id=t.entry_id
                   WHERE g.facet_id=?""", (fid,)) or {}).get("c", 0)


# ---------------------------------------------------------------- 墓碑 kb_facet_removed
def removed_facet_ids() -> list[str]:
    return [r["facet_id"] for r in query("SELECT facet_id FROM kb_facet_removed")]


def insert_removed_facet(fid: str, name: str, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO kb_facet_removed(facet_id,name,removed_at)
               VALUES(?,?,?)""", (fid, name, ts))


# ---------------------------------------------------------------- 章节 kb_tag
def list_tag_rows(facet_id: str = "") -> list[dict]:
    sql = "SELECT * FROM kb_tag"
    args: list = []
    if facet_id:
        sql += " WHERE facet_id=?"; args.append(facet_id)
    sql += " ORDER BY facet_id, sort, name"
    return query(sql, args)


def tag_entry_pairs(facet_id: str = "") -> list[dict]:
    """一次拉取有效 (tag_id, entry_id) 关联（JOIN knowledge_entry 排除孤儿），供批量聚合计数与矩阵计算。"""
    if facet_id:
        return query("""SELECT t.tag_id, t.entry_id FROM kb_entry_tag t
                        JOIN kb_tag g ON g.tag_id=t.tag_id
                        JOIN knowledge_entry e ON e.entry_id=t.entry_id
                        WHERE g.facet_id=?""", (facet_id,))
    return query("""SELECT t.tag_id, t.entry_id FROM kb_entry_tag t
                    JOIN knowledge_entry e ON e.entry_id=t.entry_id""")


def all_tags_ordered() -> list[dict]:
    return query("SELECT * FROM kb_tag ORDER BY facet_id, sort")


def get_tag(tid: str) -> dict | None:
    return one("SELECT * FROM kb_tag WHERE tag_id=?", (tid,))


def tag_exists(tid: str) -> dict | None:
    return one("SELECT tag_id FROM kb_tag WHERE tag_id=?", (tid,))


def get_tag_parent(tid: str) -> dict | None:
    return one("SELECT parent_id FROM kb_tag WHERE tag_id=?", (tid,))


def get_tag_with_multi(tid: str) -> dict | None:
    return one("SELECT g.*, f.multi FROM kb_tag g JOIN kb_facet f ON f.facet_id=g.facet_id WHERE g.tag_id=?",
               (tid,))


def count_tags(fid: str) -> int:
    return (one("SELECT COUNT(*) c FROM kb_tag WHERE facet_id=?", (fid,)) or {}).get("c", 0)


def max_tag_sort(fid: str) -> int:
    return (one("SELECT MAX(sort) m FROM kb_tag WHERE facet_id=?", (fid,)) or {}).get("m") or 0


def insert_tag(tid: str, fid: str, pid, name: str, code: str, description: str,
               aliases: str, sort: int, builtin: int, ts: str) -> None:
    execute("""INSERT INTO kb_tag(tag_id,facet_id,parent_id,name,code,description,aliases,sort,builtin,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (tid, fid, pid, name, code, description, aliases, sort, builtin, ts))


def seed_tag(tid: str, fid: str, pid, name: str, code: str, aliases: str, sort: int, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO kb_tag
                   (tag_id,facet_id,parent_id,name,code,description,aliases,sort,builtin,created_at)
                   VALUES(?,?,?,?,?,'',?,?,1,?)""",
            (tid, fid, pid, name, code, aliases, sort, ts))


def update_tag(tid: str, fields: dict) -> None:
    _update("kb_tag", "tag_id", tid, fields)


def list_tag_ids_by_facet(fid: str) -> list[str]:
    return [r["tag_id"] for r in query("SELECT tag_id FROM kb_tag WHERE facet_id=?", (fid,))]


def delete_tags_by_facet(fid: str) -> None:
    execute("DELETE FROM kb_tag WHERE facet_id=?", (fid,))


def delete_tags_by_ids(ids: list) -> None:
    if not ids:
        return
    execute(f"DELETE FROM kb_tag WHERE tag_id IN ({_in(ids)})", ids)


def root_tags(fid: str) -> list[dict]:
    return query("SELECT tag_id,code,name FROM kb_tag WHERE facet_id=? AND parent_id IS NULL ORDER BY sort",
                 (fid,))


def count_tag_entries(tid: str) -> int:
    # 只统计条目仍存在的关联，排除孤儿行，与 /kb/query 口径一致
    return (one("""SELECT COUNT(*) c FROM kb_entry_tag t
                   JOIN knowledge_entry e ON e.entry_id=t.entry_id
                   WHERE t.tag_id=?""", (tid,)) or {}).get("c", 0)


def subtree_count(tid: str) -> int:
    """章节自身 + 所有子孙覆盖的去重条目数（递归 CTE 一次查完，避免 N+1）。"""
    r = one("""WITH RECURSIVE sub(id) AS (
                 SELECT ? UNION ALL
                 SELECT g.tag_id FROM kb_tag g JOIN sub ON g.parent_id=sub.id
               )
               SELECT COUNT(DISTINCT t.entry_id) c FROM kb_entry_tag t
               JOIN knowledge_entry e ON e.entry_id=t.entry_id
               WHERE t.tag_id IN (SELECT id FROM sub)""", (tid,))
    return (r or {}).get("c", 0)


def subtree_ids(tid: str) -> list[str]:
    """章节自身 + 全部子孙的 tag_id。章节不存在时返回空列表。"""
    rows = query("""WITH RECURSIVE sub(id) AS (
                      SELECT ? UNION ALL
                      SELECT g.tag_id FROM kb_tag g JOIN sub ON g.parent_id=sub.id
                    ) SELECT id FROM sub""", (tid,))
    return [r["id"] for r in rows]


# ---------------------------------------------------------------- 条目分类 kb_entry_tag
def entry_tags(entry_id: str) -> list[dict]:
    # name 必须直接叫 name（下游 resolve_for/score 与前端按 t["name"] 读）；tag_name 为兼容别名
    return query("""SELECT t.*, g.facet_id, g.name AS name, g.name AS tag_name,
                           g.code, g.parent_id, g.description
                    FROM kb_entry_tag t JOIN kb_tag g ON g.tag_id=t.tag_id
                    WHERE t.entry_id=? ORDER BY g.facet_id, g.sort""", (entry_id,))


def entry_tags_of_many(entry_ids: list[str]) -> dict[str, list[dict]]:
    """批量查多条知识条目的分面标签（500/批防超 SQLite 变量上限），消除 resolve_for/view_entries N+1。"""
    uniq = list(dict.fromkeys(x for x in (entry_ids or []) if x))
    if not uniq:
        return {}
    out: dict[str, list[dict]] = {eid: [] for eid in uniq}
    for i in range(0, len(uniq), 500):
        batch = uniq[i:i + 500]
        rows = query(
            f"""SELECT t.*, g.facet_id, g.name AS name, g.name AS tag_name,
                       g.code, g.parent_id, g.description
                FROM kb_entry_tag t JOIN kb_tag g ON g.tag_id=t.tag_id
                WHERE t.entry_id IN ({_in(batch)})
                ORDER BY g.facet_id, g.sort""",
            batch,
        )
        for r in rows:
            out.setdefault(r["entry_id"], []).append(r)
    return out


def delete_entry_tags(entry_id: str) -> None:
    execute("DELETE FROM kb_entry_tag WHERE entry_id=?", (entry_id,))


def delete_entry_tag(entry_id: str, tag_id: str) -> None:
    execute("DELETE FROM kb_entry_tag WHERE entry_id=? AND tag_id=?", (entry_id, tag_id))


def delete_entry_tags_by_tag_ids(ids: list) -> None:
    if not ids:
        return
    execute(f"DELETE FROM kb_entry_tag WHERE tag_id IN ({_in(ids)})", ids)


def insert_entry_tag(entry_id: str, tag_id: str, origin: str, confidence: float, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO kb_entry_tag(entry_id,tag_id,origin,confidence,created_at)
               VALUES(?,?,?,?,?)""", (entry_id, tag_id, origin, confidence, ts))


def entry_ids_by_tags(ids: list, limit: int | None = None) -> list[str]:
    """按 tag_id 集合取去重 entry_id。limit=None 时不加 LIMIT（_view_entry_ids 每维口径）。"""
    if not ids:
        return []
    sql = f"SELECT DISTINCT entry_id FROM kb_entry_tag WHERE tag_id IN ({_in(ids)})"
    args: list = list(ids)
    if limit is not None:
        sql += " LIMIT ?"; args.append(limit)
    return [r["entry_id"] for r in query(sql, args)]


# ---------------------------------------------------------------- 视图库 kb_view
def list_view_rows() -> list[dict]:
    return query("SELECT * FROM kb_view ORDER BY sort, updated_at DESC")


def get_view(vid: str) -> dict | None:
    return one("SELECT * FROM kb_view WHERE view_id=?", (vid,))


def max_view_sort() -> int:
    return (one("SELECT MAX(sort) m FROM kb_view") or {}).get("m") or 0


def insert_view(vid: str, name: str, description: str, color: str, filters_json: str,
                sort: int, ts: str) -> None:
    execute("""INSERT INTO kb_view(view_id,name,description,color,filters_json,scope,owner,builtin,sort,updated_at)
               VALUES(?,?,?,?,?,'全平台','',0,?,?)""",
            (vid, name, description, color, filters_json, sort, ts))


def seed_view(vid: str, name: str, description: str, color: str, filters_json: str,
              sort: int, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO kb_view
                   (view_id,name,description,color,filters_json,scope,owner,builtin,sort,updated_at)
                   VALUES(?,?,?,?,?,'全平台','系统',1,?,?)""",
            (vid, name, description, color, filters_json, sort, ts))


def update_view(vid: str, fields: dict) -> None:
    # 视图更新口径与原服务一致：动态列之外**额外 touch updated_at**。
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE kb_view SET {cols},updated_at=? WHERE view_id=?", (*fields.values(), now(), vid))


def delete_view(vid: str) -> None:
    execute("DELETE FROM kb_view WHERE view_id=?", (vid,))


def list_view_filters() -> list[dict]:
    return query("SELECT view_id,filters_json FROM kb_view")


def update_view_filters(vid: str, filters_json: str, ts: str) -> None:
    execute("UPDATE kb_view SET filters_json=?,updated_at=? WHERE view_id=?",
            (filters_json, ts, vid))
