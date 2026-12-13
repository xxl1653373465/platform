"""统一分类关联域数据访问：taxonomy_link（+ 以它为中心的跨表 JOIN 读）。

SQL 自 services/taxonomy.py 原样搬移，语义零变化。
taxonomy_link 是本模块核心写入表；tags_of/计数/反查等 JOIN 读 kb_tag/kb_facet
属分类关联查询，归此。kb_tag/kb_facet 的增删改权威在 facet_repo（kb_tag 读转调 facet_repo）。
sync_legacy 的旧字段投影是「统一分类」域对业务表的冗余回写，作为本域投影 SQL 落在此处；
业务白名单表 ENTITY_TABLE / ENTITY_TYPES 留在服务层。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- 关联读写
def tags_of(entity_type: str, entity_id: str) -> list[dict]:
    return query("""SELECT l.tag_id, l.origin, l.created_at, g.facet_id, g.name, g.code,
                           g.parent_id, f.name AS facet_name, f.color
                    FROM taxonomy_link l
                    JOIN kb_tag g ON g.tag_id=l.tag_id
                    JOIN kb_facet f ON f.facet_id=g.facet_id
                    WHERE l.entity_type=? AND l.entity_id=?
                    ORDER BY f.sort, g.sort""", (entity_type, entity_id))


def tags_of_many(entity_type: str, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    return query(f"""SELECT l.entity_id, l.tag_id, l.origin, g.facet_id, g.name, g.code,
                            f.name AS facet_name, f.color
                     FROM taxonomy_link l
                     JOIN kb_tag g ON g.tag_id=l.tag_id
                     JOIN kb_facet f ON f.facet_id=g.facet_id
                     WHERE l.entity_type=? AND l.entity_id IN ({ph})
                     ORDER BY f.sort, g.sort""", (entity_type, *ids))


def link_tag_ids(entity_type: str, entity_id: str) -> list[dict]:
    """原始关联的 tag_id（不 JOIN kb_tag/kb_facet，孤儿 link 也返回）。

    lib_seed 判定「库已有哪些维度」用：与 tags_of 不同，不能因标签被删而漏掉 link。
    """
    return query("SELECT tag_id FROM taxonomy_link WHERE entity_type=? AND entity_id=?",
                 (entity_type, entity_id))


def delete_entity_links(entity_type: str, entity_id: str) -> None:
    execute("DELETE FROM taxonomy_link WHERE entity_type=? AND entity_id=?", (entity_type, entity_id))


def delete_links_by_tag_ids(ids: list) -> None:
    """删章节/维度时按 tag_id 批量清跨模块关联（facets.delete_tag/delete_facet 用）。"""
    if not ids:
        return
    execute(f"DELETE FROM taxonomy_link WHERE tag_id IN ({','.join('?' * len(ids))})", ids)


def insert_link(entity_type: str, entity_id: str, tag_id: str, origin: str, ts: str) -> None:
    execute("""INSERT OR IGNORE INTO taxonomy_link(entity_type,entity_id,tag_id,origin,created_at)
               VALUES(?,?,?,?,?)""", (entity_type, entity_id, tag_id, origin, ts))


def delete_link(entity_type: str, entity_id: str, tag_id: str) -> None:
    execute("DELETE FROM taxonomy_link WHERE entity_type=? AND entity_id=? AND tag_id=?",
            (entity_type, entity_id, tag_id))


def clear_tag(tag_id: str) -> None:
    execute("DELETE FROM taxonomy_link WHERE tag_id=?", (tag_id,))


def clear_tags(tag_ids: list[str]) -> None:
    if not tag_ids:
        return
    ph = ",".join("?" * len(tag_ids))
    execute(f"DELETE FROM taxonomy_link WHERE tag_id IN ({ph})", tag_ids)


# ---------------------------------------------------------------- 计数 / 反查
def linked_count(facet_id: str, entity_types: list[str]) -> int:
    tph = ",".join("?" * len(entity_types))
    return (one(f"""SELECT COUNT(*) c FROM taxonomy_link l
                    JOIN kb_tag g ON g.tag_id=l.tag_id
                    WHERE g.facet_id=? AND l.entity_type IN ({tph})""",
                (facet_id, *entity_types)) or {}).get("c", 0)


def linked_by_type(facet_id: str, entity_types: list[str]) -> list[dict]:
    tph = ",".join("?" * len(entity_types))
    return query(f"""SELECT l.entity_type, COUNT(*) c FROM taxonomy_link l
                     JOIN kb_tag g ON g.tag_id=l.tag_id WHERE g.facet_id=?
                     AND l.entity_type IN ({tph}) GROUP BY l.entity_type""", (facet_id, *entity_types))


def overview_counts(facet_id: str) -> list[dict]:
    return query("""SELECT l.entity_type, COUNT(*) c FROM taxonomy_link l
                    JOIN kb_tag g ON g.tag_id=l.tag_id WHERE g.facet_id=? GROUP BY l.entity_type""",
                 (facet_id,))


def entities_by_tags(tag_ids: list[str], entity_types: list[str], entity_type: str = "") -> list[dict]:
    if not tag_ids:
        return []
    ph = ",".join("?" * len(tag_ids))
    tph = ",".join("?" * len(entity_types))
    sql = (f"SELECT DISTINCT entity_type, entity_id FROM taxonomy_link "
           f"WHERE tag_id IN ({ph}) AND entity_type IN ({tph})")
    args: list = list(tag_ids) + list(entity_types)
    if entity_type:
        sql += " AND entity_type=?"; args.append(entity_type)
    return query(sql, args)


def all_entities(entity_types: list[str], entity_type: str = "", limit: int = 200) -> list[dict]:
    tph = ",".join("?" * len(entity_types))
    sql = f"SELECT DISTINCT entity_type, entity_id FROM taxonomy_link WHERE entity_type IN ({tph})"
    args: list = list(entity_types)
    if entity_type:
        sql += " AND entity_type=?"; args.append(entity_type)
    return query(sql + " LIMIT ?", (*args, limit))


# ---------------------------------------------------------------- 迁移读 / 写
def kb_entry_tags_missing_link() -> list[dict]:
    return query("""SELECT t.entry_id, t.tag_id, t.origin FROM kb_entry_tag t
                    WHERE NOT EXISTS(SELECT 1 FROM taxonomy_link l
                                     WHERE l.entity_type='kb_entry' AND l.entity_id=t.entry_id
                                       AND l.tag_id=t.tag_id)""")


def insert_kb_entry_link(entry_id: str, tag_id: str, origin: str) -> None:
    execute("""INSERT OR IGNORE INTO taxonomy_link(entity_type,entity_id,tag_id,origin,created_at)
               VALUES('kb_entry',?,?,?,?)""", (entry_id, tag_id, origin, now()))


def libraries_with_domain() -> list[dict]:
    return query("SELECT library_id, domain FROM knowledge_library WHERE domain IS NOT NULL AND domain!=''")


def memory_with_domain(table: str) -> list[dict]:
    return query(f"SELECT id, domain FROM {table} WHERE domain IS NOT NULL AND domain!=''")


# ---------------------------------------------------------------- 业务对象动态查找
# 表名/主键列由服务层白名单 ENTITY_TABLE 传入，避免任意表注入。
def entity_exists_row(table: str, pk: str, entity_id: str) -> dict | None:
    return one(f"SELECT 1 FROM {table} WHERE {pk}=?", (entity_id,))


def entity_name_row(table: str, pk: str, name_col: str, entity_id: str) -> dict | None:
    return one(f"SELECT {name_col} AS n FROM {table} WHERE {pk}=?", (entity_id,))


# ---------------------------------------------------------------- sync_legacy 旧字段投影
def project_tool(tool_id: str, category, tags_json: str, ts: str) -> None:
    execute("UPDATE tool SET category=?, tags=?, updated_at=? WHERE tool_id=?",
            (category, tags_json, ts, tool_id))


def project_skill(skill_id: str, tags_json: str, ts: str) -> None:
    execute("UPDATE skill SET tags=?, updated_at=? WHERE skill_id=?", (tags_json, ts, skill_id))


def project_memory(table: str, entity_id: str, domain: str, model: str, part: str, ts: str) -> None:
    execute(f"UPDATE {table} SET domain=?, model=?, part=?, updated_at=? WHERE id=?",
            (domain, model, part, ts, entity_id))


def project_library(library_id: str, domain: str, ts: str) -> None:
    execute("UPDATE knowledge_library SET domain=?, updated_at=? WHERE library_id=?",
            (domain, ts, library_id))


def project_entry(entry_id: str, domain: str, model: str, part: str) -> None:
    # 与 facets 投影不同：这里回写 domain/model/part，且**不** touch updated_at。
    execute("UPDATE knowledge_entry SET domain=?, model=?, part=? WHERE entry_id=?",
            (domain, model, part, entry_id))
