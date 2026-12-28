"""知识库域数据访问：knowledge_category / knowledge_library / knowledge_entry /
kb_chunk / kb_fts / kb_entry_tag / ingest_file / taxonomy_link（孤儿清理）/
llm_model（建库校验只读）/ domain_event（进度游标只读）。

SQL 自 api/knowledge.py 原样搬移，语义零变化。
动态 UPDATE 的 ``fields`` 必须由调用方按白名单过滤。
v3.32 起 services/knowledge/ingest.py（入库写路径）、retrieve.py（检索读路径）
的私有 SQL 亦收口于此。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


def _update(table: str, key_col: str, key_val: str, fields: dict) -> None:
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols},updated_at=? WHERE {key_col}=?",
            (*fields.values(), now(), key_val))


# ---------------------------------------------------------------- 分类

def list_categories() -> list[dict]:
    return query("SELECT * FROM knowledge_category")


def insert_category(cid: str, name: str, parent_id) -> None:
    execute("INSERT INTO knowledge_category(id,name,parent_id,count) VALUES(?,?,?,0)",
            (cid, name, parent_id))


# ---------------------------------------------------------------- 库

def list_libraries() -> list[dict]:
    return query("SELECT * FROM knowledge_library ORDER BY updated_at DESC")


def get_library(lid: str) -> dict | None:
    return one("SELECT * FROM knowledge_library WHERE library_id=?", (lid,))


def insert_library(lid: str, name: str, description: str, scope: str, color: str,
                   mode: str, folder: str, owner: str, domain: str, embed_model: str,
                   chunk_strategy: str, chunk_size: int, chunk_overlap: int,
                   vector_store: str, storage_type: str, rerank_model, retrieve_strategy: str) -> None:
    execute("""INSERT INTO knowledge_library(library_id,name,description,scope,docs,vectors,updated_at,color,mode,folder,owner,domain,embed_model,
               chunk_strategy,chunk_size,chunk_overlap,vector_store,storage_type,rerank_model,retrieve_strategy)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (lid, name, description, scope, 0, 0, now(), color, mode, folder, owner,
             domain, embed_model, chunk_strategy, chunk_size, chunk_overlap,
             vector_store, storage_type, rerank_model, retrieve_strategy))


def update_library(lid: str, fields: dict) -> None:
    _update("knowledge_library", "library_id", lid, fields)


def delete_library(lid: str) -> None:
    execute("DELETE FROM knowledge_library WHERE library_id=?", (lid,))


def set_library_counts(lid: str, docs: int, vectors: int) -> None:
    execute("UPDATE knowledge_library SET docs=?, vectors=?, updated_at=? WHERE library_id=?",
            (docs, vectors, now(), lid))


def library_names() -> list[dict]:
    return query("SELECT library_id,name,COALESCE(domain,'') AS domain FROM knowledge_library")


# ---------------------------------------------------------------- 模型校验（只读）

def get_model_kind(model_id: str) -> dict | None:
    return one("SELECT kind,enabled FROM llm_model WHERE model_id=?", (model_id,))


# ---------------------------------------------------------------- 分块 / FTS

def chunks_of_library(lid: str) -> list[dict]:
    return query("SELECT chunk_id,COALESCE(embed_model,'local-bge') AS embed_model FROM kb_chunk WHERE library_id=?",
                 (lid,))


def delete_chunks(ids: list) -> None:
    if not ids:
        return
    ph = ",".join("?" for _ in ids)
    execute(f"DELETE FROM kb_fts WHERE chunk_id IN ({ph})", ids)
    execute(f"DELETE FROM kb_chunk WHERE chunk_id IN ({ph})", ids)


def first_chunk_text(file_id: str) -> str:
    return (one("SELECT text FROM kb_chunk WHERE file_id=? AND seq=0", (file_id,)) or {}).get("text", "")


def sampled_file_text(file_id: str, max_chars: int = 8000) -> str:
    """抽取文档多段采样正文（首部连续段 + 尾部段），避免长文档仅取 seq=0 漏掉后文实体与标签。"""
    if not file_id:
        return ""
    rows = query("SELECT seq, text FROM kb_chunk WHERE file_id=? ORDER BY seq ASC LIMIT 16", (file_id,))
    if not rows:
        return ""
    parts: list[str] = []
    total = 0
    for r in rows:
        t = (r.get("text") or "").strip()
        if not t:
            continue
        take = t[: max(0, max_chars - total)]
        if take:
            parts.append(take)
            total += len(take)
        if total >= max_chars:
            break
    return "\n\n".join(parts)


def chunks_of_file_with_model(file_id: str) -> list[dict]:
    if not file_id:
        return []
    return query(
        "SELECT chunk_id, COALESCE(embed_model,'local-bge') AS embed_model FROM kb_chunk WHERE file_id=?",
        (file_id,),
    )


def count_chunks(lid: str) -> int:
    return (one("SELECT COUNT(*) c FROM kb_chunk WHERE library_id=?", (lid,)) or {"c": 0})["c"]


# ---------------------------------------------------------------- 条目

def list_entries(lid: str, search: str = "", scope: str = "") -> list[dict]:
    sql = "SELECT * FROM knowledge_entry WHERE library_id=?"
    args: list = [lid]
    if search:
        sql += " AND (title LIKE ? OR summary LIKE ? OR tags LIKE ?)"
        args += [f"%{search}%"] * 3
    if scope:
        sql += " AND scope=?"
        args.append(scope)
    sql += " ORDER BY updated_at DESC LIMIT 100"
    return query(sql, args)


def get_entry(entry_id: str) -> dict | None:
    return one("SELECT * FROM knowledge_entry WHERE entry_id=?", (entry_id,))


def update_entry(entry_id: str, fields: dict) -> None:
    _update("knowledge_entry", "entry_id", entry_id, fields)


def delete_entry(entry_id: str) -> None:
    execute("DELETE FROM knowledge_entry WHERE entry_id=?", (entry_id,))


def _batched(seq: list, size: int = 500):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def entries_by_ids(ids: list, order_updated: bool = False, limit: int | None = None) -> list[dict]:
    """按 entry_id 集合取条目（分批 IN 防超出 SQLite 变量上限）。"""
    if not ids:
        return []
    out: list[dict] = []
    for batch in _batched(list(dict.fromkeys(ids))):
        ph = ",".join("?" * len(batch))
        out.extend(query(f"SELECT * FROM knowledge_entry WHERE entry_id IN ({ph})", batch))
    if order_updated:
        out.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    if limit is not None:
        out = out[:limit]
    return out


def search_entries_by_ids(ids: list, like: str) -> list[dict]:
    """facets.view_entries 搜索口径：title/summary/tags 三处 LIKE，按更新时间倒序，无 LIMIT。"""
    if not ids:
        return []
    out: list[dict] = []
    for batch in _batched(list(dict.fromkeys(ids))):
        ph = ",".join("?" * len(batch))
        out.extend(query(f"""SELECT * FROM knowledge_entry WHERE entry_id IN ({ph})
                       AND (title LIKE ? OR summary LIKE ? OR tags LIKE ?)""",
                         (*batch, like, like, like)))
    out.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return out


def list_entry_ids(limit: int) -> list[str]:
    return [r["entry_id"] for r in query("SELECT entry_id FROM knowledge_entry ORDER BY updated_at DESC LIMIT ?",
                                         (limit,))]


def entry_ids_ordered(ids: list, limit: int) -> list[str]:
    """facets._view_entry_ids 末查口径：按 entry_id 集合取 entry_id，更新时间倒序 + LIMIT。"""
    if not ids:
        return []
    rows: list[dict] = []
    for batch in _batched(list(dict.fromkeys(ids))):
        ph = ",".join("?" * len(batch))
        rows.extend(query(f"SELECT entry_id, updated_at FROM knowledge_entry WHERE entry_id IN ({ph})", batch))
    rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return [r["entry_id"] for r in rows[:limit]]


def update_entry_projection(entry_id: str, nature: str, discipline: str, stage: str, method_code: str) -> None:
    """facets 标签投影到冗余列。权威来源是 kb_entry_tag，这里只投影，不 touch updated_at。"""
    execute("""UPDATE knowledge_entry SET nature=?, discipline=?, stage=?, method_code=?
               WHERE entry_id=?""", (nature, discipline, stage, method_code, entry_id))


def delete_entry_tags(entry_id: str) -> None:
    execute("DELETE FROM kb_entry_tag WHERE entry_id=?", (entry_id,))


def delete_entry_tags_of_library(lid: str) -> None:
    execute("DELETE FROM kb_entry_tag WHERE entry_id IN (SELECT entry_id FROM knowledge_entry WHERE library_id=?)",
            (lid,))


def delete_entries_of_library(lid: str) -> None:
    execute("DELETE FROM knowledge_entry WHERE library_id=?", (lid,))


def count_entries(lid: str) -> int:
    return (one("SELECT COUNT(*) c FROM knowledge_entry WHERE library_id=?", (lid,)) or {"c": 0})["c"]


# ---------------------------------------------------------------- 入库文件

def get_file(file_id: str) -> dict | None:
    return one("SELECT * FROM ingest_file WHERE file_id=?", (file_id,))


def files_of_library(lid: str) -> list[dict]:
    return query("SELECT file_id,raw_path FROM ingest_file WHERE library_id=?", (lid,))


def delete_files_of_library(lid: str) -> None:
    execute("DELETE FROM ingest_file WHERE library_id=?", (lid,))


def delete_file(file_id: str) -> None:
    execute("DELETE FROM ingest_file WHERE file_id=?", (file_id,))


def find_file_by_name(lid: str, file_name: str) -> dict | None:
    return one("SELECT * FROM ingest_file WHERE library_id=? AND file_name=? ORDER BY updated_at DESC LIMIT 1",
               (lid, file_name))


def chunk_ids_of_file_all(file_id: str) -> list[int]:
    return [int(r["chunk_id"]) for r in query("SELECT chunk_id FROM kb_chunk WHERE file_id=?", (file_id,))]


def delete_chunks_of_file(file_id: str) -> list[int]:
    """删除某文件关联的全部 kb_chunk 与 kb_fts，返回被删的 chunk_id 列表（供删除 Milvus 向量）。"""
    cids = chunk_ids_of_file_all(file_id)
    if cids:
        for batch in _batched(cids):
            ph = ",".join("?" * len(batch))
            execute(f"DELETE FROM kb_fts WHERE chunk_id IN ({ph})", batch)
        execute("DELETE FROM kb_chunk WHERE file_id=?", (file_id,))
    return cids


# ---------------------------------------------------------------- 统一分类孤儿清理

def purge_orphan_entry_links() -> None:
    execute("""DELETE FROM taxonomy_link WHERE entity_type='kb_entry' AND entity_id NOT IN
               (SELECT entry_id FROM knowledge_entry)""")


# ---------------------------------------------------------------- 事件游标（只读）

def max_event_seq() -> int:
    return (one("SELECT COALESCE(MAX(seq),0) s FROM domain_event") or {"s": 0})["s"]


# ------------------------------------------------ v3.32：services/knowledge/ingest.py 入库写路径收口
# SQL 自 ingest.py 原样搬移，语义零变化（分块/向量化/进度事件仍留服务层）。

def insert_ingest_file(fid: str, library_id: str, file_name: str, scope: str,
                       chunk_size: int, raw_path: str) -> None:
    execute("""INSERT INTO ingest_file(file_id,library_id,file_name,scope,chunk_size,step,percent,updated_at,raw_path)
               VALUES(?,?,?,?,?,'uploaded',5,?,?)""", (fid, library_id, file_name, scope, chunk_size, now(), raw_path))


def update_ingest_progress(file_id: str, step: str, percent, error: str) -> None:
    execute("UPDATE ingest_file SET step=?, percent=?, error=?, updated_at=? WHERE file_id=?",
            (step, percent, error, now(), file_id))


def set_ingest_text_len(file_id: str, text_len: int) -> None:
    execute("UPDATE ingest_file SET text_len=? WHERE file_id=?", (text_len, file_id))


def set_ingest_error(file_id: str, error: str) -> None:
    execute("UPDATE ingest_file SET error=? WHERE file_id=?", (error, file_id))


def insert_chunk(file_id: str, seq: int, text: str, token_count: int,
                 library_id: str, embed_model: str) -> int:
    """返回自增 chunk_id（供 FTS 与向量通道引用）。"""
    cur = execute("INSERT INTO kb_chunk(file_id,seq,text,token_count,library_id,embed_model) VALUES(?,?,?,?,?,?)",
                  (file_id, seq, text, token_count, library_id, embed_model))
    assert cur.lastrowid is not None  # INSERT 后自增 id 必存在
    return cur.lastrowid


def insert_fts_row(row: tuple) -> None:
    """row = (chunk_id, library_id, text)。逐行插入，与原实现一致。"""
    execute("INSERT INTO kb_fts(chunk_id,library_id,text) VALUES(?,?,?)", row)


def insert_uploaded_entry(entry_id: str, library_id: str, title: str, summary: str, tags_json: str,
                          source: str, scope: str, owner: str, team: str, project: str,
                          domain: str, model: str, part: str, file_id: str = "") -> None:
    execute("""INSERT INTO knowledge_entry(entry_id,library_id,title,summary,tags,source,scope,owner,team,project,domain,model,part,updated_at,file_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (entry_id, library_id, title, summary, tags_json, source, scope, owner, team, project,
             domain, model, part, now(), file_id))


# ------------------------------------------------ v3.32：services/knowledge/retrieve.py 检索读路径收口
# 词项切分/MATCH 表达式构造/命中打分仍留服务层；此处只承载 SQL。

def fts_search(match_expr: str, library_ids: list[str] | None, limit: int) -> list[dict]:
    """全文检索。**必须 ORDER BY rank**（v3.50 修复）。

    原实现没有排序，FTS5 默认按 rowid 返回，LIMIT 的名额被最早入库的 chunk
    占满：中文切 2-gram 后 OR 匹配面很宽，1046 段里先入库的架构设计文档和
    几何缺陷文档直接霸榜，导致「面网格最小角质量闸门」这类问题命中的全是
    架构文档。rank 即 bm25 相关度（越小越相关），一并取出供服务层参考。
    """
    sql = ("SELECT f.chunk_id, f.library_id, b.text, b.file_id, f.rank AS fts_score "
           "FROM kb_fts f JOIN kb_chunk b ON b.chunk_id=f.chunk_id WHERE kb_fts MATCH ?")
    args: list = [match_expr]
    if library_ids:
        sql += " AND f.library_id IN (%s)" % ",".join("?" * len(library_ids)); args += library_ids
    sql += " ORDER BY f.rank LIMIT ?"; args.append(limit)
    return query(sql, args)


def chunk_like_search(terms: list[str], library_ids: list[str] | None) -> list[dict]:
    """FTS 无命中时的 LIKE 兜底候选（LIMIT 80 原口径），打分排序由服务层做。"""
    conds = " OR ".join("text LIKE ?" for _ in terms)
    sql = f"SELECT chunk_id, library_id, text, file_id FROM kb_chunk WHERE ({conds})"
    args: list = [f"%{t}%" for t in terms]
    if library_ids:
        sql += " AND library_id IN (%s)" % ",".join("?" * len(library_ids)); args += library_ids
    sql += " LIMIT 80"
    return query(sql, args)


def library_embed_models() -> list[dict]:
    return query("SELECT library_id, COALESCE(embed_model,'local-bge') AS embed_model FROM knowledge_library")


def library_strategy(library_id: str) -> dict | None:
    return one("SELECT retrieve_strategy, rerank_model FROM knowledge_library WHERE library_id=?", (library_id,))


def chunks_by_ids(ids: list) -> list[dict]:
    return query("SELECT chunk_id, library_id, text, file_id FROM kb_chunk WHERE chunk_id IN (%s)"
                 % ",".join("?" * len(ids)), ids)


# ------------------------------------------------ v3.50：库目录与正文上下文（智能体知识路由）
def library_catalog_rows() -> list[dict]:
    """库目录：库名/描述/领域 + **实际**条目数与正文段数。

    不用 knowledge_library.docs/vectors 列——那是入库时写的登记值，
    种子库填的是假数字（vectors=3/6/9 但 chunk=0），据此判断「有没有正文」会错。
    """
    return query("""
        SELECT l.library_id, l.name, COALESCE(l.description,'') AS description,
               COALESCE(l.domain,'') AS domain,
               (SELECT COUNT(*) FROM knowledge_entry e WHERE e.library_id=l.library_id) AS entries,
               (SELECT COUNT(*) FROM kb_chunk c WHERE c.library_id=l.library_id) AS chunks
        FROM knowledge_library l ORDER BY chunks DESC, entries DESC""")


def entry_titles_of(lid: str, limit: int = 8) -> list[dict]:
    return query("SELECT entry_id, title FROM knowledge_entry WHERE library_id=? "
                 "ORDER BY updated_at DESC LIMIT ?", (lid, limit))


def files_matching_title(lid: str, title: str) -> list[dict]:
    """按条目标题找源文件（入库时 title = 文件名去扩展名）。

    knowledge_entry 没有 file_id 列，source 只存了「上传文件：xxx.pdf」字符串，
    所以只能按标题前缀 best-effort 定位；找不到就只给条目摘要，不猜。
    """
    t = (title or "").strip()
    if not t:
        return []
    return query("SELECT file_id, file_name FROM ingest_file WHERE library_id=? "
                 "AND file_name LIKE ? LIMIT 3", (lid, f"{t}%"))


def chunk_ids_of_file(file_id: str, limit: int = 6) -> list[dict]:
    return query("SELECT chunk_id, seq FROM kb_chunk WHERE file_id=? ORDER BY seq LIMIT ?",
                 (file_id, limit))


def chunk_with_neighbors(chunk_id: int, window: int = 2) -> list[dict]:
    """取某 chunk 及其同文件前后 window 段，供模型读更完整的上下文。"""
    row = one("SELECT file_id, seq, library_id FROM kb_chunk WHERE chunk_id=?", (chunk_id,))
    if not row or not row.get("file_id"):
        return chunks_by_ids([chunk_id])
    return query("SELECT chunk_id, library_id, text, file_id, seq FROM kb_chunk "
                 "WHERE file_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                 (row["file_id"], (row["seq"] or 0) - window, (row["seq"] or 0) + window))


# ------------------------------------------------ v3.34：gate.py / lib_seed.py SQL 下沉
# gate：按领域取库 id；lib_seed：原型库播种/回填/计数校准。
# 注意与 ingest 写路径的口径差异：播种/回填**不 touch updated_at**，
# 播种时间戳由服务层在函数开头捕获一次后传入（与原实现一致）。

def library_ids_by_domain(domain: str) -> list[dict]:
    return query("SELECT library_id FROM knowledge_library WHERE domain=?", (domain,))


def library_ids_by_domains(domains: list[str]) -> list[dict]:
    vals = [d for d in dict.fromkeys(domains or []) if d]
    if not vals:
        return []
    ph = ",".join("?" for _ in vals)
    return query(f"SELECT library_id FROM knowledge_library WHERE domain IN ({ph})", vals)


def seed_library(lid: str, name: str, desc: str, scope: str, ts: str, color: str,
                 mode: str, folder: str, owner: str, domain: str, embed_model: str) -> None:
    """lib_seed 专用：docs/vectors=0，updated_at 用播种起始 ts。"""
    execute("""INSERT INTO knowledge_library(library_id,name,description,scope,docs,vectors,updated_at,color,mode,folder,owner,domain,embed_model)
               VALUES(?,?,?,?,0,0,?,?,?,?,?,?,?)""",
            (lid, name, desc, scope, ts, color, mode, folder, owner, domain, embed_model))


def fill_library_domain(lid: str, domain: str) -> None:
    """旧库补 domain：不 touch updated_at（与原实现一致）。"""
    execute("UPDATE knowledge_library SET domain=? WHERE library_id=?", (domain, lid))


def backfill_library_counts(lid: str, docs: int, vectors: int) -> None:
    """计数校准：不 touch updated_at（与原实现一致）。"""
    execute("UPDATE knowledge_library SET docs=?,vectors=? WHERE library_id=?", (docs, vectors, lid))


def library_exists(lid: str) -> dict | None:
    return one("SELECT 1 FROM knowledge_library WHERE library_id=?", (lid,))


def entry_exists(eid: str) -> dict | None:
    return one("SELECT 1 FROM knowledge_entry WHERE entry_id=?", (eid,))


def seed_entry(entry_id: str, library_id: str, title: str, summary: str, tags_json: str,
               source: str, scope: str, owner: str, team: str, project: str,
               domain: str, model: str, part: str, ts: str) -> None:
    """lib_seed 专用：与 insert_uploaded_entry 同列，但 updated_at 用播种起始 ts。"""
    execute("""INSERT INTO knowledge_entry(entry_id,library_id,title,summary,tags,source,scope,owner,team,project,domain,model,part,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (entry_id, library_id, title, summary, tags_json, source, scope, owner, team, project,
             domain, model, part, ts))


def library_id_mode_rows() -> list[dict]:
    return query("SELECT library_id,mode FROM knowledge_library")


def count_libraries() -> int:
    return (one("SELECT COUNT(*) c FROM knowledge_library") or {"c": 0})["c"]


def entries_without_tags() -> list[dict]:
    return query("""SELECT e.entry_id,e.title,e.summary FROM knowledge_entry e
                    WHERE NOT EXISTS(SELECT 1 FROM kb_entry_tag t WHERE t.entry_id=e.entry_id)""")
