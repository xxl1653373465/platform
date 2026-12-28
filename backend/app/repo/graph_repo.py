"""知识图谱缓存域数据访问：graph_node_cache / graph_edge_cache / graph_schema。

SQL 自 services/graph.py 原样搬移，语义零变化。
Neo4j 双写（MERGE/DETACH DELETE）与规则抽取逻辑留在服务层；本模块只管 SQLite 缓存。
refs() 对 knowledge_entry 的读取改调 knowledge_repo.get_entry（跨域走对方 repo）。
"""
from __future__ import annotations

import json

from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- graph_node_cache
def count_nodes() -> int:
    return (one("SELECT COUNT(*) c FROM graph_node_cache") or {"c": 0})["c"]


def count_linked_nodes() -> int:
    return (one("SELECT COUNT(*) c FROM graph_node_cache WHERE refs!='[]' AND refs IS NOT NULL") or {"c": 0})["c"]


def count_nodes_by_type(typ: str) -> int:
    return (one("SELECT COUNT(*) c FROM graph_node_cache WHERE type=?", (typ,)) or {"c": 0})["c"]


def node_exists(nid: str) -> bool:
    return one("SELECT 1 FROM graph_node_cache WHERE node_id=?", (nid,)) is not None


def node_exists_by_label(label: str) -> bool:
    return one("SELECT 1 FROM graph_node_cache WHERE label=?", (label,)) is not None


def get_node_row(nid: str) -> dict | None:
    return one("SELECT * FROM graph_node_cache WHERE node_id=?", (nid,))


def upsert_node_row(node_id: str, typ: str, label: str, props: dict, refs: list,
                    doc_id: str, fresh: bool, schema_version: int = 1) -> None:
    """更新或插入实体节点：冲突时合并去重历史 refs（不覆盖旧证据链）并记录真实 schema_version。"""
    merged_refs = list(refs or [])
    old = get_node_row(node_id)
    if old:
        try:
            old_refs = json.loads(old.get("refs") or "[]")
            if isinstance(old_refs, list):
                merged_refs = list(dict.fromkeys([*old_refs, *merged_refs]))
        except Exception:
            pass
    execute("""INSERT INTO graph_node_cache(node_id,type,label,properties,refs,doc_id,schema_version,fresh,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(node_id) DO UPDATE SET
                 type=excluded.type,
                 label=excluded.label,
                 properties=excluded.properties,
                 refs=excluded.refs,
                 doc_id=excluded.doc_id,
                 schema_version=excluded.schema_version,
                 fresh=excluded.fresh,
                 created_at=excluded.created_at""",
            (node_id, typ, label, json.dumps(props, ensure_ascii=False),
             json.dumps(merged_refs, ensure_ascii=False),
             doc_id, int(schema_version or 1), 1 if fresh else 0, now()))


def delete_node_row(nid: str) -> None:
    execute("DELETE FROM graph_node_cache WHERE node_id=?", (nid,))


def list_node_rows(fresh_since: str | None = None) -> list[dict]:
    sql = "SELECT * FROM graph_node_cache"
    args = []
    if fresh_since:
        sql += " WHERE created_at>=?"; args.append(fresh_since)
    sql += " ORDER BY created_at DESC LIMIT 300"
    return query(sql, args)


def search_nodes(like: str, top_k: int) -> list[dict]:
    return query("SELECT * FROM graph_node_cache WHERE label LIKE ? OR properties LIKE ? LIMIT ?", (like, like, top_k))


# ---------------------------------------------------------------- graph_edge_cache
def count_edges() -> int:
    return (one("SELECT COUNT(*) c FROM graph_edge_cache") or {"c": 0})["c"]


def upsert_edge_row(eid: str, src: str, tgt: str, rel: str, conf: float, doc_id: str,
                    schema_version: int = 1) -> None:
    execute("""INSERT OR REPLACE INTO graph_edge_cache(edge_id,source_id,target_id,relation,confidence,doc_id,schema_version,fresh,created_at)
               VALUES(?,?,?,?,?,?,?,1,?)""", (eid, src, tgt, rel, conf, doc_id, int(schema_version or 1), now()))


def set_edge_doc(eid: str, doc_id: str) -> None:
    execute("UPDATE graph_edge_cache SET doc_id=? WHERE edge_id=?", (doc_id, eid))


def edge_exists(eid: str) -> bool:
    return one("SELECT 1 FROM graph_edge_cache WHERE edge_id=?", (eid,)) is not None


def get_edge_row(eid: str) -> dict | None:
    return one("SELECT * FROM graph_edge_cache WHERE edge_id=?", (eid,))


def delete_edge_row(eid: str) -> None:
    execute("DELETE FROM graph_edge_cache WHERE edge_id=?", (eid,))


def edges_of_node(nid: str) -> list[dict]:
    return query("SELECT * FROM graph_edge_cache WHERE source_id=? OR target_id=?", (nid, nid))


def edge_ids_of_node(nid: str) -> list[dict]:
    return query("SELECT edge_id FROM graph_edge_cache WHERE source_id=? OR target_id=?", (nid, nid))


def delete_edges_of_node(nid: str) -> None:
    execute("DELETE FROM graph_edge_cache WHERE source_id=? OR target_id=?", (nid, nid))


def list_edge_rows(fresh_since: str | None = None) -> list[dict]:
    sql = "SELECT * FROM graph_edge_cache"
    args = []
    if fresh_since:
        sql += " WHERE created_at>=?"; args.append(fresh_since)
    sql += " ORDER BY created_at DESC LIMIT 300"
    return query(sql, args)


def search_edges(like: str, limit: int) -> list[dict]:
    return query("SELECT * FROM graph_edge_cache WHERE relation LIKE ? LIMIT ?", (like, limit))


def edges_of_node_limited(nid: str) -> list[dict]:
    return query("SELECT * FROM graph_edge_cache WHERE source_id=? OR target_id=? LIMIT 6", (nid, nid))


# ---------------------------------------------------------------- graph_schema
def get_schema_payload() -> str | None:
    row = one("SELECT payload FROM graph_schema WHERE id=1")
    return row.get("payload") if row else None


def get_schema_version() -> int:
    row = one("SELECT version FROM graph_schema WHERE id=1")
    return int((row or {}).get("version") or 1)


def remove_entry_ref(entry_id: str) -> None:
    """删除知识条目时同步剥离图谱节点 refs 中的悬空 entry_id。"""
    if not entry_id:
        return
    rows = query("SELECT node_id, refs FROM graph_node_cache WHERE refs LIKE ?", (f"%{entry_id}%",))
    for r in rows:
        try:
            refs = json.loads(r.get("refs") or "[]")
        except Exception:
            continue
        if isinstance(refs, list) and entry_id in refs:
            new_refs = [x for x in refs if x != entry_id]
            execute("UPDATE graph_node_cache SET refs=? WHERE node_id=?",
                    (json.dumps(new_refs, ensure_ascii=False), r["node_id"]))
