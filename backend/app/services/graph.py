from __future__ import annotations
import json, re, threading, time, uuid
from ..core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
from ..core.db import now
from ..repo import graph_repo, knowledge_repo

_neo4j_lock = threading.Lock()
_driver = None
_next_try = 0.0
_status = {"connected": False, "error": ""}

ENTITIES = [
    ("导弹 Ma6", "Model"), ("水密", "Process"), ("自由边", "Metric"), ("表面网格", "Process"),
    ("各向异性", "Process"), ("体网格", "Process"), ("空间网格", "Process"), ("质量闸门", "Gate"),
    ("CGNS", "Artifact"), ("ImportCADFile", "Tool"), ("DealWatertight", "Tool"),
    ("ClassifyMissile", "Tool"), ("MissileSurfMeshGenerate", "Tool"), ("UGUGSp", "Tool"),
    ("ExamineDomain", "Tool"), ("WATERTIGHT_FREE_EDGE", "Error"), ("MESH_QUALITY_GATE", "Error"),
    ("分部件", "Process"), ("弹身", "Part"), ("弹翼", "Part"), ("知识库", "System"),
]
REL_PATTERNS = [
    (r"水密.*?自由边", "水密", "约束", "自由边"),
    (r"自由边.*?0", "自由边", "要求", "质量闸门"),
    (r"各向异性.*?弹身", "各向异性", "顺序", "弹身"),
    (r"各向异性.*?弹翼", "各向异性", "顺序", "弹翼"),
    (r"CGNS.*?质量", "CGNS", "依赖", "质量闸门"),
    (r"表面网格.*?质量", "表面网格", "校验", "质量闸门"),
]


def _neo4j():
    """加锁 + 30s 失败退避重连：既不每次 /meta 阻塞超时，又能在 Neo4j 后启动时自动恢复。"""
    global _driver, _next_try
    if _driver is not None:
        return _driver
    t = time.monotonic()
    if t < _next_try:
        return None
    with _neo4j_lock:
        if _driver is not None:
            return _driver
        if time.monotonic() < _next_try:
            return None
        try:
            from neo4j import GraphDatabase
            d = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD),
                                     connection_timeout=0.8, connection_acquisition_timeout=1.2)
            d.verify_connectivity()
            _driver = d
            _status["connected"] = True
            _status["error"] = ""
            d.execute_query("CREATE INDEX entity_node_id IF NOT EXISTS FOR (n:Entity) ON (n.node_id)")
        except Exception as exc:
            _status["connected"] = False
            _status["error"] = f"{type(exc).__name__}: {exc}"
            _driver = None
            _next_try = time.monotonic() + 30.0
    return _driver


def _mark_neo4j_error(exc: Exception) -> None:
    """运行期 Neo4j 断连时立即重置缓存句柄并进入退避重连，防止死连接永久驻留。"""
    global _driver, _next_try
    with _neo4j_lock:
        old = _driver
        _driver = None
        _status["connected"] = False
        _status["error"] = f"{type(exc).__name__}: {exc}"
        _next_try = time.monotonic() + 30.0
    if old is not None:
        try:
            old.close()
        except Exception:
            pass


def status() -> dict:
    _neo4j()
    return {**_status, "uri": NEO4J_URI, "cache_nodes": graph_repo.count_nodes(),
            "cache_edges": graph_repo.count_edges()}


def _upsert_node(node_id: str, typ: str, label: str, props: dict, doc_id: str,
                 refs: list[str] | None = None, fresh: bool = True, schema_version: int = 1):
    graph_repo.upsert_node_row(node_id, typ, label, props, refs or [], doc_id, fresh, schema_version=schema_version)
    d = _neo4j()
    if d:
        try:
            d.execute_query(
                "MERGE (n:Entity {node_id:$id}) SET n.type=$type,n.label=$label,n.props=$props,"
                "n.doc_id=$doc,n.schema_version=$sv,n.fresh=$fresh,n.created_at=$ts",
                id=node_id, type=typ, label=label, props=json.dumps(props, ensure_ascii=False),
                doc=doc_id, sv=int(schema_version or 1), fresh=fresh, ts=now(),
            )
        except Exception as exc:
            _mark_neo4j_error(exc)


def _upsert_edge(eid: str, src: str, tgt: str, rel: str, conf: float, doc_id: str, schema_version: int = 1):
    graph_repo.upsert_edge_row(eid, src, tgt, rel, conf, doc_id, schema_version=schema_version)
    d = _neo4j()
    if d:
        try:
            d.execute_query(
                "MATCH (a:Entity {node_id:$s}),(b:Entity {node_id:$t}) "
                "MERGE (a)-[r:REL {relation:$rel}]->(b) "
                "SET r.confidence=$c,r.doc_id=$doc,r.schema_version=$sv,r.fresh=true",
                s=src, t=tgt, rel=rel, c=conf, doc=doc_id, sv=int(schema_version or 1),
            )
        except Exception as exc:
            _mark_neo4j_error(exc)


def _schema_words() -> list[tuple[str, str]]:
    """v3.23 #65：把 Schema 里自定义实体类型的 keywords 也变成抽取词表。

    这样「Schema 管理 → 新增实体类型 + 关键词」不是摆设：新增的类型
    立刻参与规则抽取，与内置 ENTITIES 同表同口径（同名同类自动合并）。
    读不到 Schema 时静默退回内置词表，绝不影响既有入库流程。
    """
    try:
        payload_str = graph_repo.get_schema_payload()
        if payload_str is None:
            return []
        payload = json.loads(payload_str or "{}")
        known = {lbl for lbl, _ in ENTITIES}
        out = []
        for t in payload.get("entities", []):
            key = (t.get("key") or "").strip()
            if not key:
                continue
            for kw in (t.get("keywords") or []):
                kw = (kw or "").strip()
                if kw and kw not in known:
                    out.append((kw, key))
                    known.add(kw)
        return out
    except Exception:
        return []


def extract(doc_id: str, text: str, entry_id: str | None = None, schema_version: int | None = None) -> dict:
    sv = int(schema_version) if schema_version is not None else graph_repo.get_schema_version()
    text = text or ""
    found = []
    for label, typ in list(ENTITIES) + _schema_words():
        if label.lower() in text.lower():
            nid = f"n-{uuid.uuid5(uuid.NAMESPACE_URL, typ + ':' + label).hex[:12]}"
            _upsert_node(nid, typ, label, {"source": "rule-extract"}, doc_id,
                         [x for x in [entry_id] if x], True, schema_version=sv)
            found.append((nid, label, typ))
    by_label = {f[1]: f[0] for f in found}
    edges = []
    for pattern, a, rel, b in REL_PATTERNS:
        if a in by_label and b in by_label and re.search(pattern, text):
            eid = f"e-{uuid.uuid5(uuid.NAMESPACE_URL, a + rel + b).hex[:12]}"
            _upsert_edge(eid, by_label[a], by_label[b], rel, 0.82, doc_id, schema_version=sv)
            edges.append({"source": a, "relation": rel, "target": b, "confidence": 0.82})
    candidates = []
    for m in re.finditer(r"([A-Za-z_]{4,}(?:File|Mesh|Grid|Watertight|Domain|Block|Aniso)[A-Za-z]*)", text):
        name = m.group(1)
        if name not in by_label:
            candidates.append({"proposed_type": "Tool", "label": name, "sample": text[max(0, m.start() - 30):m.start() + 60]})
    return {"doc_id": doc_id, "nodes_added": len(found), "edges_added": len(edges),
            "candidates": candidates[:8], "dropped": [], "schema_version": sv}


def _node_id(typ: str, label: str) -> str:
    """实体主键：类型+名称稳定哈希。手工新建与规则抽取同名同类会落到同一节点
    （幂等合并，不会产生重复实体），这是刻意的口径统一。"""
    return f"n-{uuid.uuid5(uuid.NAMESPACE_URL, typ + ':' + label).hex[:12]}"


def add_node(label: str, typ: str = "Rule", props: dict | None = None, doc_id: str = "",
             refs: list[str] | None = None, by: str = "") -> dict:
    """手工新建实体（Schema 管理页「＋新建实体」）。

    与 extract() 共用 _upsert_node，因此手工建的实体同样能被
    query_graph / refs / gaps 查到，前端不需要任何特殊分支。
    """
    label = (label or "").strip()
    typ = (typ or "Rule").strip()
    if not label:
        raise ValueError("实体名称不能为空")
    nid = _node_id(typ, label)
    existed = graph_repo.node_exists(nid)
    p = dict(props or {})
    p.setdefault("source", "manual")
    if by:
        p["created_by"] = by
    _upsert_node(nid, typ, label, p, doc_id or "", refs or [], True,
                 schema_version=graph_repo.get_schema_version())
    return {"node_id": nid, "label": label, "type": typ, "merged": existed,
            "properties": p, "doc_id": doc_id or ""}


def add_edge(source_id: str, target_id: str, relation: str, confidence: float = 0.9,
             doc_id: str = "", by: str = "") -> dict:
    """手工新建关系。两端实体必须已存在（避免悬空边导致画布画不出线）。"""
    relation = (relation or "").strip()
    if not relation:
        raise ValueError("关系类型不能为空")
    for nid in (source_id, target_id):
        if not graph_repo.node_exists(nid):
            raise ValueError(f"实体不存在：{nid}")
    if source_id == target_id:
        raise ValueError("起点与终点不能是同一个实体")
    eid = f"e-{uuid.uuid5(uuid.NAMESPACE_URL, source_id + relation + target_id).hex[:12]}"
    conf = max(0.0, min(1.0, float(confidence)))
    eff_doc = doc_id or by or ""
    _upsert_edge(eid, source_id, target_id, relation, conf, eff_doc,
                 schema_version=graph_repo.get_schema_version())
    return {"edge_id": eid, "source_id": source_id, "target_id": target_id,
            "relation": relation, "confidence": conf}


def delete_node(node_id: str) -> dict:
    """删除实体并级联清理其所有关系（否则画布会留下悬空边）。"""
    n = graph_repo.get_node_row(node_id)
    if not n:
        raise ValueError("实体不存在")
    edges = graph_repo.edge_ids_of_node(node_id)
    graph_repo.delete_edges_of_node(node_id)
    graph_repo.delete_node_row(node_id)
    d = _neo4j()
    if d:
        try:
            d.execute_query("MATCH (n:Entity {node_id:$id}) DETACH DELETE n", id=node_id)
        except Exception as exc:
            _mark_neo4j_error(exc)
    return {"ok": True, "node_id": node_id, "label": n["label"], "deleted_edges": len(edges)}


def delete_edge(edge_id: str) -> dict:
    row = graph_repo.get_edge_row(edge_id)
    if not row:
        raise ValueError("关系不存在")
    graph_repo.delete_edge_row(edge_id)
    d = _neo4j()
    if d:
        try:
            d.execute_query(
                "MATCH (a:Entity {node_id:$s})-[r:REL {relation:$rel}]->(b:Entity {node_id:$t}) DELETE r",
                s=row["source_id"], t=row["target_id"], rel=row["relation"],
            )
        except Exception as exc:
            _mark_neo4j_error(exc)
    return {"ok": True, "edge_id": edge_id}


def extract_text(doc_id: str, text: str, by: str = "") -> dict:
    """上传文件解析成实体关系：复用规则抽取器，只是入口换成整篇文本。

    这里刻意不改 extract()：它服务的是「按知识条目抽取」，
    上传解析是另一个入口，两者共享同一套 ENTITIES/REL_PATTERNS 口径。
    """
    doc_id = doc_id or f"gdoc-{uuid.uuid4().hex[:10]}"
    r = extract(doc_id, text or "", None)
    r["chars"] = len(text or "")
    r["source"] = "upload"
    r["by_user"] = by
    return r


def entities(fresh_since: str | None = None) -> list[dict]:
    return [{**r, "properties": json.loads(r.get("properties") or "{}"), "refs": json.loads(r.get("refs") or "[]")}
            for r in graph_repo.list_node_rows(fresh_since)]


def relations(fresh_since: str | None = None) -> list[dict]:
    return graph_repo.list_edge_rows(fresh_since)


def refs(node_id: str) -> dict:
    n = graph_repo.get_node_row(node_id)
    if not n:
        return {"node_id": node_id, "entries": [], "edges": []}
    edges = graph_repo.edges_of_node(node_id)
    entry_ids = json.loads(n.get("refs") or "[]")
    entries = []
    for eid in entry_ids:
        e = knowledge_repo.get_entry(eid)
        if e:
            entries.append(e)
    return {"node_id": node_id, "label": n["label"], "type": n["type"], "entries": entries, "edges": edges}


def query_graph(q: str, top_k: int = 5) -> dict:
    """图谱查询：实体名/属性命中 + **关系名命中**。

    关系名命中时把该关系的两端实体一并返回（与原型 gQueryHighlight 同口径），
    这样前端高亮的不只是孤立节点，而是「选中相关的实体和关系」整条链路。
    返回里的 matched_relations 供前端直接把这些边标成命中边。
    """
    like = "%" + q[:40] + "%"
    nodes = graph_repo.search_nodes(like, top_k)
    by_id = {n["node_id"]: n for n in nodes}
    # 关系名命中：例如查「顺序」「依赖」「约束」，把关系两端实体拉进结果
    rel_hits = graph_repo.search_edges(like, max(top_k, 5))
    for e in rel_hits:
        for nid in (e["source_id"], e["target_id"]):
            if nid in by_id:
                continue
            n = graph_repo.get_node_row(nid)
            if n:
                by_id[nid] = n
    paths = []
    for n in list(by_id.values())[: max(top_k, len(nodes))]:
        edges = graph_repo.edges_of_node_limited(n["node_id"])
        paths.append({"node": n, "edges": edges})
    return {"query": q, "paths": paths, "count": len(paths),
            "matched_relations": [e["edge_id"] for e in rel_hits]}


def gaps() -> list[dict]:
    total = graph_repo.count_nodes() or 0
    linked = graph_repo.count_linked_nodes() or 0
    has_free_edge = graph_repo.node_exists_by_label("自由边")
    return [
        {"key": "coverage", "label": "知识条目已入图比例", "value": f"{linked}/{total}", "ok": total > 0 and linked >= total * 0.5},
        {"key": "watertight", "label": "水密/自由边证据链", "value": "已覆盖" if has_free_edge else "缺口", "ok": has_free_edge},
        {"key": "tools", "label": "网格工具节点", "value": f"{graph_repo.count_nodes_by_type('Tool')} 个", "ok": True},
    ]
