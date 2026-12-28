from __future__ import annotations
import json, re, zipfile
from pathlib import Path
from ...core.config import DATA_DIR
from ...core.db import uid, transaction
from ...core import events
from ...core.errors import err
from ...repo import knowledge_repo
from . import vector_store

MAX_CHARS = 400000


def _emit(lib, file_id, step, percent, error=None):
    knowledge_repo.update_ingest_progress(file_id, step, percent, error or "")
    events.publish("ingest.progress", {"library_id": lib, "file_id": file_id, "step": step,
                                       "percent": percent, "error": error}, producer="KnowledgeIngest")


def _parse_xlsx(path: Path) -> str:
    """标准库解析 .xlsx（不依赖 openpyxl）：提取所有工作表的单元格文本，按行拼接。"""
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{ns}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{ns}t")).strip())
        # 解析工作表名称 → 目标路径映射
        sheets: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            rels_root = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rid_map = {
                rel.attrib.get("Id", ""): rel.attrib.get("Target", "").lstrip("/")
                for rel in rels_root
            }
            wb_root = ET.fromstring(z.read("xl/workbook.xml"))
            for sh in wb_root.findall(f".//{ns}sheet"):
                sname = sh.attrib.get("name") or "Sheet"
                rid = sh.attrib.get(f"{rel_ns}id") or ""
                tgt = rid_map.get(rid, "")
                if tgt and not tgt.startswith("xl/"):
                    tgt = "xl/" + tgt
                if tgt in names:
                    sheets.append((sname, tgt))
        if not sheets:
            sheets = [(Path(n).stem, n) for n in sorted(names)
                      if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
        blocks: list[str] = []
        for sname, spath in sheets:
            sroot = ET.fromstring(z.read(spath))
            row_lines: list[str] = []
            headers: list[str] = []
            for row in sroot.findall(f".//{ns}sheetData/{ns}row"):
                vals: list[str] = []
                for c in row.findall(f"{ns}c"):
                    ctype = c.attrib.get("t", "")
                    v_el = c.find(f"{ns}v")
                    val = ""
                    if ctype == "s" and v_el is not None and v_el.text:
                        idx = int(v_el.text)
                        val = shared[idx] if 0 <= idx < len(shared) else ""
                    elif ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{ns}t")).strip()
                    elif v_el is not None and v_el.text:
                        val = v_el.text.strip()
                    if val:
                        vals.append(val)
                if not vals:
                    continue
                if not headers and len(vals) >= 2:
                    headers = vals
                    row_lines.append("｜".join(vals))
                else:
                    row_lines.append("｜".join(vals))
            if row_lines:
                blocks.append(f"## 工作表：{sname}\n" + "\n".join(row_lines))
        return "\n\n".join(blocks)


def _parse_pptx(path: Path) -> str:
    """标准库解析 .pptx：按幻灯片顺序提取文本。"""
    import xml.etree.ElementTree as ET
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        slides = sorted(
            (n for n in z.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"\d+", s).group(0)),  # type: ignore[union-attr]
        )
        blocks: list[str] = []
        for idx, sp in enumerate(slides, 1):
            root = ET.fromstring(z.read(sp))
            texts = [t.text.strip() for t in root.iter(f"{a_ns}t") if t.text and t.text.strip()]
            if texts:
                blocks.append(f"## 幻灯片 {idx}\n" + "\n".join(texts))
        return "\n\n".join(blocks)


def parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".xls", ".doc", ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".dll"):
        raise ValueError(f"暂不支持直接解析 {suffix} 格式，请转换为 .pdf / .docx / .xlsx / .pptx / .md / .txt 后上传")
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    if suffix == ".docx":
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    if suffix == ".xlsx":
        return _parse_xlsx(path)
    if suffix == ".pptx":
        return _parse_pptx(path)
    raw = path.read_bytes()
    # 先识别合法 UTF-16/UTF-32 BOM 文本（它们天然含 \x00 字节），再拦截未知二进制载荷
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
    if b"\x00" in raw[:4096]:
        raise ValueError(f"不支持的二进制文件格式（{suffix or '无扩展名'}），请转为 .pdf / .docx / .xlsx / .pptx / .md / .txt 后上传")
    for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def chunk_text(text: str, chunk_size: int = 512, strategy: str = "semantic",
               overlap: int | None = None) -> list[str]:
    """按库级配置切块（v3.23 #65）。

    strategy:
      fixed     —— 固定字符窗口滑动（最朴素，长度整齐）
      paragraph —— 先按空行切段，短段合并到接近窗口、长段再硬切（保住段落语义）
      semantic  —— 默认；在窗口内尽量落在句末/换行处断开，避免把一句话劈两半
    overlap 不传时沿用老口径 chars//8，保证既有调用方行为完全不变。
    """
    text = re.sub(r"\r\n?", "\n", text or "").strip()
    if not text:
        return []
    chars = max(120, int(chunk_size * 1.4))
    ov = max(0, int(overlap)) if overlap is not None else max(20, chars // 8)
    ov = min(ov, chars - 1)          # 重叠必须小于窗口，否则死循环
    if strategy == "paragraph":
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        out, buf = [], ""
        for p in paras:
            if buf and len(buf) + len(p) + 1 > chars:
                out.append(buf)
                buf = p
            else:
                buf = (buf + "\n" + p) if buf else p
            while len(buf) > chars:      # 单段超长再硬切
                out.append(buf[:chars])
                buf = buf[chars - ov:] if ov else buf[chars:]
        if buf:
            out.append(buf)
        return out
    out, i = [], 0
    while i < len(text):
        end = min(i + chars, len(text))
        if strategy == "semantic" and end < len(text):
            # 在窗口后 30% 区间里找最后一个句末/换行，尽量不劈开句子
            lo = i + int(chars * 0.7)
            seg = text[lo:end]
            cut = max(seg.rfind("。"), seg.rfind("！"), seg.rfind("？"),
                      seg.rfind("\n"), seg.rfind(". "), seg.rfind("; "))
            if cut >= 0:
                end = lo + cut + 1
        piece = text[i:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        i = max(i + 1, end - ov)
    return out


def ingest_file(library_id: str, filename: str, raw: bytes, scope: str, chunk_size: int,
                tags: list[str] | None = None, file_id: str | None = None,
                owner: str = "当前用户", team: str = "气动组", project: str = "") -> dict:
    """入库。file_id 可由调用方预先指定（流式上传要按 file_id 过滤进度事件）；
    不传则内部生成，老调用方行为完全不变。"""
    lib = knowledge_repo.get_library(library_id)
    if not lib:
        raise err("NOT_FOUND", "知识库不存在")
    fid = file_id or uid("f-")
    dest_dir = DATA_DIR / "knowledge" / library_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", filename)[:80]
    dest = dest_dir / f"{fid}_{safe}"
    dest.write_bytes(raw)
    knowledge_repo.insert_ingest_file(fid, library_id, filename, scope, chunk_size, str(dest))
    _emit(library_id, fid, "uploaded", 5)
    embed_model = lib.get("embed_model") or "local-bge"
    vec_ok_ids: list[int] = []
    try:
        text = parse_file(dest)[:MAX_CHARS]
        knowledge_repo.set_ingest_text_len(fid, len(text))
        _emit(library_id, fid, "parsed", 30)
        # v3.23 #65：分块策略/大小/重叠取**库级配置**（新建知识库弹窗里选的）。
        # 老库这些列为空时退回默认，行为与改造前一致。
        chunks = chunk_text(text,
                            int(lib.get("chunk_size") or chunk_size),
                            lib.get("chunk_strategy") or "semantic",
                            int(lib["chunk_overlap"]) if lib.get("chunk_overlap") is not None else None)
        if not chunks:
            raise ValueError("文件解析后为空")
        # 分块与 FTS 批量放入单事务提交，大幅减少 commit 次数且保证原子性
        ids: list[int] = []
        with transaction():
            for i, ch in enumerate(chunks):
                cid = knowledge_repo.insert_chunk(fid, i, ch, max(1, len(ch) // 2), library_id, embed_model)
                ids.append(cid)
                knowledge_repo.insert_fts_row((cid, library_id, ch))
        _emit(library_id, fid, "chunked", 55)
        # 批量嵌入与向量写入（每批 32 段，大幅降低远程 HTTP 与 Milvus IPC 往返）
        ok = 0
        batch_items = [
            {"chunk_id": cid, "library_id": library_id, "tags": tags or [], "text": ch}
            for cid, ch in zip(ids, chunks)
        ]
        step_size = 32
        for start in range(0, len(batch_items), step_size):
            sub = batch_items[start:start + step_size]
            written = vector_store.upsert_many(sub, model_id=embed_model)
            ok += written
            if written > 0:
                vec_ok_ids.extend(int(it["chunk_id"]) for it in sub[:written])
            done_n = min(len(batch_items), start + step_size)
            _emit(library_id, fid, "vectorized", round(55 + 40 * done_n / len(batch_items), 1))
        summary = re.sub(r"\s+", " ", text[:500])
        entry_id = uid("ke-")
        with transaction():
            knowledge_repo.insert_uploaded_entry(entry_id, library_id, Path(filename).stem, summary,
                                                 json.dumps(tags or [], ensure_ascii=False),
                                                 f"上传文件：{filename}", scope, owner, team, project,
                                                 lib.get("domain") or "知识库", "", "", file_id=fid)
            docs = knowledge_repo.count_entries(library_id)
            prev_vecs = int(lib.get("vectors") or 0)
            vectors = knowledge_repo.count_chunks(library_id) if (ok > 0 or prev_vecs > 0) else 0
            knowledge_repo.set_library_counts(library_id, docs, vectors)
        _emit(library_id, fid, "ready", 100)
        if ok == 0:
            knowledge_repo.set_ingest_error(fid, "向量通道不可用，已写入 FTS 降级索引")
        return {"file_id": fid, "library_id": library_id, "chunks": len(chunks), "vectors": ok,
                "entry_id": entry_id, "step": "ready", "degraded": ok == 0}
    except Exception as exc:
        # 失败回滚清理：移除已写入的 chunk/FTS/向量与磁盘原文，杜绝残留幽灵片段
        try:
            with transaction():
                knowledge_repo.delete_chunks_of_file(fid)
        except Exception:
            pass
        if vec_ok_ids:
            try:
                vector_store.delete(vec_ok_ids, model_id=embed_model)
            except Exception:
                pass
        try:
            if dest.exists():
                dest.unlink()
        except Exception:
            pass
        _emit(library_id, fid, "error", 0, str(exc))
        raise err("VECTOR_INGEST_FAILED", f"入库失败：{exc}") from exc


def index_entry_text(
    entry_id: str,
    library_id: str,
    title: str,
    summary: str,
    tags: list[str] | None = None,
) -> dict:
    """将审批沉淀/升级生成的纯条目索引进 kb_chunk + kb_fts + vector_store。

    使新批准的知识不仅能被分面检索命中，也能立即被 /vector/query、/knowledge/qa 与 query_knowledge 向量/全文双通道命中。
    采用确定性合成 file_id = `ef-{entry_id}`，删除或降级条目时由 purge_entry 一并原子回收。
    """
    full_text = f"{(title or '').strip()}\n{(summary or '').strip()}".strip()
    if not full_text:
        return {"chunks": 0, "vectors": 0}
    lib = knowledge_repo.get_library(library_id) or {}
    embed_model = lib.get("embed_model") or "local-bge"
    synth_fid = f"ef-{entry_id}"
    chunks = chunk_text(
        full_text,
        int(lib.get("chunk_size") or 512),
        lib.get("chunk_strategy") or "semantic",
        int(lib["chunk_overlap"]) if lib.get("chunk_overlap") is not None else None,
    ) or [full_text]
    cids: list[int] = []
    with transaction():
        old_cids = knowledge_repo.delete_chunks_of_file(synth_fid)
        for idx, ch in enumerate(chunks):
            cid = knowledge_repo.insert_chunk(synth_fid, idx, ch, max(1, len(ch) // 2), library_id, embed_model)
            cids.append(cid)
            knowledge_repo.insert_fts_row((cid, library_id, ch))
        knowledge_repo.update_entry(entry_id, {"file_id": synth_fid})
    if old_cids:
        try:
            vector_store.delete(old_cids, model_id=None if embed_model == "local-bge" else embed_model)
        except Exception:
            pass
    written = vector_store.upsert_many(
        [{"chunk_id": cid, "library_id": library_id, "tags": tags or [], "text": ch} for cid, ch in zip(cids, chunks)],
        model_id=embed_model,
    )
    if knowledge_repo.get_library(library_id):
        with transaction():
            docs = knowledge_repo.count_entries(library_id)
            prev_vecs = int(lib.get("vectors") or 0)
            vectors = knowledge_repo.count_chunks(library_id) if (written > 0 or prev_vecs > 0) else 0
            knowledge_repo.set_library_counts(library_id, docs, vectors)
    return {"file_id": synth_fid, "chunks": len(cids), "vectors": written}


def purge_entry(entry_id: str) -> dict:
    """统一级联删除单条知识条目（API 删除与知识降级批准共用，彻底杜绝残留分块、向量与图谱悬空引用）。"""
    e = knowledge_repo.get_entry(entry_id)
    if not e:
        raise err("NOT_FOUND", "条目不存在")
    lid = e["library_id"]
    fid = (e.get("file_id") or "").strip()
    frec = knowledge_repo.get_file(fid) if (fid and not fid.startswith("ef-")) else None
    if not frec and not fid:
        src = (e.get("source") or "").strip()
        if src.startswith("上传文件："):
            frec = knowledge_repo.find_file_by_name(lid, src[len("上传文件："):].strip())
            if frec:
                fid = frec["file_id"]
    target_fids = [x for x in dict.fromkeys([fid, f"ef-{entry_id}"]) if x]
    by_model: dict[str, list[int]] = {}
    for tf in target_fids:
        for row in knowledge_repo.chunks_of_file_with_model(tf):
            by_model.setdefault(row["embed_model"], []).append(int(row["chunk_id"]))
    deleted_chunk_ids: list[int] = []
    with transaction():
        knowledge_repo.delete_entry(entry_id)
        knowledge_repo.delete_entry_tags(entry_id)
        for tf in target_fids:
            deleted_chunk_ids.extend(knowledge_repo.delete_chunks_of_file(tf))
            if not tf.startswith("ef-"):
                knowledge_repo.delete_file(tf)
        if knowledge_repo.get_library(lid):
            docs = knowledge_repo.count_entries(lid)
            vectors = knowledge_repo.count_chunks(lid)
            knowledge_repo.set_library_counts(lid, docs, vectors)
    try:
        from .. import taxonomy
        taxonomy.clear_entity("kb_entry", entry_id)
    except Exception:
        pass
    try:
        from ...repo import graph_repo
        graph_repo.remove_entry_ref(entry_id)
    except Exception:
        pass
    for mid, ids in by_model.items():
        try:
            vector_store.delete(ids, model_id=None if mid == "local-bge" else mid)
        except Exception:
            pass
    try:
        from . import multimodal
        multimodal.purge_by_entry(entry_id)
    except Exception:
        pass
    if frec and frec.get("raw_path"):
        try:
            rp = Path(frec["raw_path"])
            if rp.exists() and rp.is_file():
                rp.unlink()
        except Exception:
            pass
    try:
        from . import catalog
        catalog.invalidate()
    except Exception:
        pass
    return {"ok": True, "entry_id": entry_id, "deleted_chunks": len(deleted_chunk_ids)}


def purge_library(library_id: str) -> dict:
    """统一原子删除整个知识库：级联清理条目、分块、FTS、文本向量、多模态样本向量、图谱引用、分类标签与磁盘目录。"""
    import shutil
    lib = knowledge_repo.get_library(library_id)
    if not lib:
        raise err("NOT_FOUND", "知识库不存在")
    chunks = knowledge_repo.chunks_of_library(library_id)
    by_model: dict[str, list[int]] = {}
    for c in chunks:
        by_model.setdefault(c["embed_model"], []).append(int(c["chunk_id"]))
    ids = [int(c["chunk_id"]) for c in chunks]
    entry_ids = [r["entry_id"] for r in knowledge_repo.list_entries(library_id)]
    files = knowledge_repo.files_of_library(library_id)
    # 先在事务外清理多模态样本（内部会删 Milvus 多模态向量与无引用图片）
    mm_deleted = 0
    try:
        from . import multimodal
        mm_deleted = multimodal.purge_by_library(library_id)
    except Exception:
        pass
    with transaction():
        knowledge_repo.delete_chunks(ids)
        knowledge_repo.delete_entry_tags_of_library(library_id)
        knowledge_repo.delete_entries_of_library(library_id)
        knowledge_repo.delete_files_of_library(library_id)
        try:
            from .. import taxonomy
            knowledge_repo.purge_orphan_entry_links()
            taxonomy.clear_entity("kb_library", library_id)
        except Exception:
            pass
        try:
            from ...repo import graph_repo
            for eid in entry_ids:
                graph_repo.remove_entry_ref(eid)
        except Exception:
            pass
        knowledge_repo.delete_library(library_id)
    for model_id, cids in by_model.items():
        try:
            vector_store.delete(cids, model_id=None if model_id == "local-bge" else model_id)
        except Exception:
            pass
    for f in files:
        try:
            if f.get("raw_path"):
                Path(f["raw_path"]).unlink(missing_ok=True)
        except Exception:
            pass
    try:
        d = DATA_DIR / "knowledge" / library_id
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass
    events.publish("knowledge.library.deleted", {"library_id": library_id, "name": lib.get("name")},
                   producer="KnowledgeService")
    try:
        from . import catalog
        catalog.invalidate()
    except Exception:
        pass
    return {"ok": True, "deleted_chunks": len(ids), "deleted_multimodal": mm_deleted}
