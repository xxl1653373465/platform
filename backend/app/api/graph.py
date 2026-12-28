from __future__ import annotations
import asyncio
import json
from typing import cast
from fastapi import APIRouter, Request, UploadFile, File, Form
from ..core.db import one, query, execute, now, uid
from ..core.security import current_user, require
from ..core.errors import err
from ..services import graph as g

router = APIRouter(prefix="/api/v1", tags=["graph"])


@router.get("/graph/status")
def status():
    return g.status()


@router.post("/graph/extract")
def extract(body: dict, request: Request):
    # 抽取会写实体/关系入库，与 nodes/edges 同口径 require knowledge_write。
    cu = current_user(request)
    require(cu, "knowledge_write")
    doc_id = body.get("doc_id") or body.get("entry_id") or uid("gdoc-")
    text = body.get("text") or ""
    if body.get("entry_id"):
        from ..repo import knowledge_repo
        e = knowledge_repo.get_entry(body["entry_id"])
        if e:
            sampled = knowledge_repo.sampled_file_text(e.get("file_id") or "")
            text = "\n".join(x for x in (e.get("title", ""), e.get("summary", ""), sampled, text) if x)
    sv_raw = body.get("schema_version")
    sv = int(sv_raw) if sv_raw is not None else int(_schema().get("schema_version") or 1)
    return g.extract(cast(str, doc_id), text, body.get("entry_id"), sv)


@router.post("/graph/nodes")
def add_node(body: dict, request: Request):
    """手工新建实体（Schema 管理页）。老 /graph/extract 一行没改，互不影响。"""
    cu = current_user(request)
    require(cu, "knowledge_write")
    try:
        r = g.add_node(body.get("label", ""), body.get("type", "Rule"),
                       body.get("properties") or {}, body.get("doc_id", ""),
                       body.get("refs") or [], cu["name"])
    except ValueError as exc:
        raise err("VALIDATION_ERROR", str(exc)) from exc
    return r


@router.post("/graph/edges")
def add_edge(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    try:
        return g.add_edge(body.get("source_id", ""), body.get("target_id", ""),
                          body.get("relation", ""), body.get("confidence", 0.9),
                          body.get("doc_id", ""), cu["name"])
    except ValueError as exc:
        raise err("VALIDATION_ERROR", str(exc)) from exc


@router.delete("/graph/nodes/{node_id}")
def del_node(node_id: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    try:
        return g.delete_node(node_id)
    except ValueError as exc:
        raise err("NOT_FOUND", str(exc)) from exc


@router.delete("/graph/edges/{edge_id}")
def del_edge(edge_id: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    try:
        return g.delete_edge(edge_id)
    except ValueError as exc:
        raise err("NOT_FOUND", str(exc)) from exc


@router.post("/graph/parse-file")
async def parse_file(request: Request, file: UploadFile | None = File(None), text: str = Form("")):
    """上传资料 → 解析成实体关系（知识图谱页「＋上传资料解析」）。

    支持 TXT/MD/PDF/DOCX，复用知识库的 parse_file，不重复实现解析器。
    也允许直接传 text（粘贴文本场景），二者取其一。
    """
    cu = current_user(request)
    require(cu, "knowledge_write")
    body_text = text or ""
    fname = ""
    if file is not None:
        raw = await file.read()
        fname = file.filename or "upload.txt"
        if raw:
            from pathlib import Path
            import tempfile
            from .knowledge import _validate_upload
            from ..services.knowledge.ingest import parse_file as _parse
            _validate_upload(fname, raw)
            suffix = Path(fname).suffix or ".txt"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
                tf.write(raw)
                tmp = Path(tf.name)
            try:
                # PDF/DOCX 解析是重同步工作，放工作线程，不冻结事件循环
                body_text = await asyncio.to_thread(_parse, tmp)
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
    if not (body_text or "").strip():
        raise err("VALIDATION_ERROR", "未解析到任何文本，请检查文件内容")
    # 整篇规则抽取 + 批量 upsert 同样可能耗时（大文本），一并放工作线程
    r = await asyncio.to_thread(g.extract_text, uid("gdoc-"), body_text, cu["name"])
    r["filename"] = fname
    return r


@router.get("/graph/entities")
def entities(fresh_since: str = "", domain: str = ""):
    """实体清单。domain 按知识库的应用领域过滤（图谱与知识库分类同源）：
    实体的 doc_id 关联知识条目 → 条目所属库的 domain。"""
    items = g.entities(fresh_since or None)
    if domain:
        doc_ids = {r["doc_id"] for r in query(
            """SELECT DISTINCT e.entry_id AS doc_id FROM knowledge_entry e
               JOIN knowledge_library l ON l.library_id=e.library_id
               WHERE l.domain=?""", (domain,))}
        # 条目自身的 domain 也算（历史条目可能未随库）
        doc_ids |= {r["entry_id"] for r in query(
            "SELECT entry_id FROM knowledge_entry WHERE domain=?", (domain,))}
        items = [n for n in items if n.get("doc_id") in doc_ids]
    return {"items": items}


@router.get("/graph/relations")
def relations(fresh_since: str = ""):
    return {"items": g.relations(fresh_since or None)}


@router.post("/graph/query")
def query_graph(body: dict):
    return g.query_graph(body.get("query", ""), int(body.get("top_k", 5)))


@router.get("/graph/entities/{node_id}/refs")
def refs(node_id: str):
    return g.refs(node_id)


@router.get("/graph/gaps")
def gaps():
    return {"items": g.gaps()}


@router.get("/graph/recommend/defect")
def recommend(defect_type: str = "脏面"):
    nodes = query("SELECT * FROM graph_node_cache WHERE label LIKE ? LIMIT 5", (f"%{defect_type}%",))
    return {"defect_type": defect_type, "paths": [{"node": n["label"], "type": n["type"]} for n in nodes],
            "fixes_suggestions": ["按缺陷勾选处理方法", "参考故障案例节点", "修复后回流标注"]}


@router.get("/graph/attribution/error")
def attribution(error_code: str = "", task_id: str = ""):
    nodes = query("SELECT * FROM graph_node_cache WHERE label LIKE ? LIMIT 5", (f"%{error_code or '质量'}%",))
    return {"error_code": error_code, "caused_by": [n["label"] for n in nodes],
            "attributed_to": ["网格生成流程"], "fixes": ["检查水密自由边", "复核公差×5 重试记录", "查知识库故障案例"]}


@router.post("/graph/sync/approval")
def sync(body: dict, request: Request):
    current_user(request)  # 审批同步动作：先解析身份，与其余写端点同口径
    return {"ok": True, "approval_id": body.get("approval_id"), "action": body.get("action"), "synced_at": now()}


DEFAULT_SCHEMA = {
    "schema_version": 1,
    "entities": [
        {"key": "Model", "name": "型号", "color": "#1f5fbf", "description": "型号/项目"},
        {"key": "Part", "name": "部件", "color": "#0f8f7a", "description": "弹体/机翼等部件"},
        {"key": "Process", "name": "流程", "color": "#7d5bb5", "description": "水密/表面网格等流程"},
        {"key": "Tool", "name": "工具", "color": "#b26a00", "description": "GridStar/MCP 工具"},
        {"key": "Metric", "name": "指标", "color": "#2d7d46", "description": "自由边/最小角等"},
        {"key": "Gate", "name": "闸门", "color": "#a33b30", "description": "质量/水密闸门"},
        {"key": "Artifact", "name": "产物", "color": "#4a6b8a", "description": "CGNS/报告"},
        {"key": "Error", "name": "错误", "color": "#9b2c20", "description": "失败码"},
        {"key": "System", "name": "系统", "color": "#555", "description": "平台/知识库"},
        {"key": "Case", "name": "案例", "color": "#8a6d3b", "description": "故障案例"},
        {"key": "Rule", "name": "规则", "color": "#3b6d8a", "description": "判定规则"},
        {"key": "Task", "name": "任务", "color": "#333", "description": "网格任务"},
    ],
    "relations": [
        {"key": "依赖", "description": "A 依赖 B"}, {"key": "校验", "description": "A 校验 B"},
        {"key": "要求", "description": "A 要求 B"}, {"key": "顺序", "description": "A 先于 B"},
        {"key": "约束", "description": "A 约束 B"}, {"key": "产出", "description": "A 产出 B"},
        {"key": "归属", "description": "A 属于 B"}, {"key": "修复", "description": "A 修复 B"},
    ],
}


def _schema() -> dict:
    row = one("SELECT * FROM graph_schema WHERE id=1")
    if not row:
        return dict(DEFAULT_SCHEMA)
    try:
        payload = json.loads(row.get("payload") or "{}")
    except Exception:
        payload = dict(DEFAULT_SCHEMA)
    payload["schema_version"] = row.get("version") or payload.get("schema_version") or 1
    return payload


@router.get("/graph/schema")
def get_schema():
    return _schema()


@router.post("/graph/schema")
def save_schema(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_approve")
    current = _schema()
    payload = p if isinstance((p := body.get("payload")), dict) else body
    entities = payload.get("entities", current.get("entities", []))
    relations = payload.get("relations", current.get("relations", []))
    version = int(current.get("schema_version") or 1) + 1
    out = {"schema_version": version, "entities": entities, "relations": relations,
           "updated_at": now(), "updated_by": cu["name"]}
    execute("""INSERT INTO graph_schema(id,payload,version,updated_at) VALUES(1,?,?,?)
               ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,version=excluded.version,updated_at=excluded.updated_at""",
            (json.dumps(out, ensure_ascii=False), version, now()))
    return out


@router.post("/graph/schema/reload")
def reload_schema(request: Request):
    """v3.23 #65 对齐原型「从配置文件重载」：丢弃库里的自定义 Schema，回到内置默认定义。

    **不动已入图的实体与关系** —— 它们各自记着抽取时的 schema_version，
    重载后旧节点仍保留原版本号，前端据此提示「版本不一致，建议增量重抽」。

    v3.23 修正：重载也是一次「定义变更」，版本必须**单调 +1**，不能回到默认的 1。
    否则重载后版本变小，旧节点反而被判成「最新」，fresh/旧版本提示全部失真。
    """
    cu = current_user(request)
    require(cu, "knowledge_approve")
    out = dict(DEFAULT_SCHEMA)
    out["schema_version"] = int(_schema().get("schema_version") or 1) + 1
    out["updated_at"] = now()
    out["updated_by"] = cu["name"]
    execute("""INSERT INTO graph_schema(id,payload,version,updated_at) VALUES(1,?,?,?)
               ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,version=excluded.version,updated_at=excluded.updated_at""",
            (json.dumps(out, ensure_ascii=False), out["schema_version"], now()))
    return out
