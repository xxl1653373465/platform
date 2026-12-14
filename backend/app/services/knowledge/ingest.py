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
    # 拒绝二进制文件落入 latin-1 乱码切块（如未支持的 .xls/.doc/压缩包）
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
                tags: list[str] | None = None, file_id: str | None = None) -> dict:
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
        ok = 0
        for i, (cid, ch) in enumerate(zip(ids, chunks)):
            if vector_store.upsert(cid, library_id, tags or [], ch, model_id=embed_model):
                ok += 1
                vec_ok_ids.append(cid)
            if (i + 1) % 8 == 0 or i == len(chunks) - 1:
                _emit(library_id, fid, "vectorized", round(55 + 40 * (i + 1) / len(chunks), 1))
        summary = re.sub(r"\s+", " ", text[:500])
        entry_id = uid("ke-")
        with transaction():
            knowledge_repo.insert_uploaded_entry(entry_id, library_id, Path(filename).stem, summary,
                                                 json.dumps(tags or [], ensure_ascii=False),
                                                 f"上传文件：{filename}", scope, "当前用户", "气动组", "",
                                                 lib.get("domain") or "知识库", "", "", file_id=fid)
            docs = knowledge_repo.count_entries(library_id)
            vectors = knowledge_repo.count_chunks(library_id)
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
