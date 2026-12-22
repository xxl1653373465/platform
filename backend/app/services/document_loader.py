"""对话多模态附件加载、大结果头尾智能截断与上下文 Token 估算服务（自 GridStarAgent 合并优化）。

核心能力：
1. **多格式附件解析与控预算**：
   - 图片（`.png/.jpg/.jpeg/.webp/.gif/.bmp`）：用 Pillow 自动缩放到长边 ≤ 1568、短边 ≤ 768 并转 JPEG（质量 85），
     单轮最多 4 张图片、共享 12MB 编码预算，避免原图撑爆请求体；
   - 文档与代码（`.pdf/.docx/.xlsx/.pptx/.md/.txt/.csv/.json/.yaml/.yml/.py/.js/.ts/.cpp/.h/.bat/.ini/.xml`）：
     提取结构化文本，单文件上限 10MB，单轮文本合计上限 12 万字符（超长走头尾保留截断）。
2. **「图片只活一轮」**：
   - 本轮请求把图片打包进临时请求消息的 `image_url` data URI；
   - 落库消息正文保持纯文本，仅在 `meta.attachments` 存轻量元数据（`att_id/name/kind/size`），
     后续轮次还原历史时不会重复携带几 MB 的 base64 图片数据。
3. **大工具回执 Head + Tail 智能截断**：
   - 保留前 65%（结构与关键字段）+ 后 35%（末尾汇总指标与报错信息），解决原纯前缀截断丢掉尾部错误的问题。
4. **会话实时上下文窗口估算**：
   - CJK 字符按 1 token、其余字符按 4 字符 1 token，结合模型窗口计算已用/剩余/百分比，驱动前端环形用量表。
"""
from __future__ import annotations

import base64
import html
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..core.config import DATA_DIR
from ..core.db import now, uid
from ..core.errors import err
from ..repo import chat_repo
from . import llm_config

CHAT_UPLOADS_DIR = DATA_DIR / "uploads" / "chat"
CHAT_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
DOC_EXTS = {
    ".pdf", ".docx", ".xlsx", ".pptx",
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".log",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml",
    ".py", ".js", ".mjs", ".ts", ".html", ".css", ".cpp", ".c", ".h", ".hpp", ".bat", ".ps1", ".sh",
}

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENTS_PER_TURN = 6
MAX_IMAGES_PER_TURN = 4
MAX_TEXT_CHARS_PER_FILE = 40_000
MAX_TOTAL_TEXT_CHARS = 120_000
MAX_IMAGE_LONG_EDGE = 1568
MAX_IMAGE_SHORT_EDGE = 768
MAX_TOTAL_IMAGE_BYTES = 12 * 1024 * 1024

_ATT_ID_RE = re.compile(r"^att-[a-z0-9_-]{4,40}$")


def smart_truncate_text(text: str, max_chars: int = 12000, label: str = "内容") -> str:
    """头尾保留智能截断：前 65% + 后 35%，保留结尾处的报错栈与汇总状态。"""
    s = str(text or "")
    if max_chars <= 0 or len(s) <= max_chars:
        return s
    head_len = max(200, int(max_chars * 0.65))
    tail_len = max(120, max_chars - head_len)
    omitted = len(s) - head_len - tail_len
    if omitted <= 80:
        return s
    return (
        f"{s[:head_len]}\n"
        f"...[{label}过长，中间已省略 {omitted} 字符，仅保留首尾关键信息]...\n"
        f"{s[-tail_len:]}"
    )


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(
        1 for ch in text
        if "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" or "\uac00" <= ch <= "\ud7af"
    )
    return cjk + max(0, len(text) - cjk) // 4


def _decode_bytes(raw: bytes) -> str:
    if b"\x00" in raw[:4096]:
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                dec = raw.decode(enc)
                if "\x00" not in dec[:256]:
                    return dec
            except UnicodeDecodeError:
                continue
        raise err("VALIDATION_ERROR", "不支持上传未知二进制文件")
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_docx(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _extract_xlsx(raw: bytes) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    blocks: list[str] = []
    try:
        for sheet in wb.worksheets[:12]:
            lines = []
            for row in sheet.iter_rows(max_row=400, values_only=True):
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if vals:
                    lines.append(" | ".join(vals[:30]))
            if lines:
                blocks.append(f"## 工作表：{sheet.title}\n" + "\n".join(lines))
    finally:
        wb.close()
    return "\n\n".join(blocks)


def _extract_pptx(raw: bytes) -> str:
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        slides = sorted(
            (n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"\d+", s).group(0)),  # type: ignore[union-attr]
        )
        blocks = []
        for idx, sp in enumerate(slides[:60], 1):
            root = ET.fromstring(zf.read(sp))
            texts = [t.text.strip() for t in root.iter(f"{a_ns}t") if t.text and t.text.strip()]
            if texts:
                blocks.append(f"## 幻灯片 {idx}\n" + "\n".join(texts))
        return "\n\n".join(blocks)


def _extract_pdf(raw: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    pages = []
    for idx, p in enumerate(reader.pages[:120], 1):
        txt = (p.extract_text() or "").strip()
        if txt:
            pages.append(f"[第 {idx} 页]\n{txt}")
    return "\n\n".join(pages)


def _compress_image(raw: bytes) -> tuple[bytes, str, int, int]:
    """把图片压缩归一化到视觉模型友好尺寸（长边≤1568、短边≤768 JPEG）。"""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            long_e, short_e = max(w, h), min(w, h)
            scale = 1.0
            if long_e > MAX_IMAGE_LONG_EDGE:
                scale = min(scale, MAX_IMAGE_LONG_EDGE / float(long_e))
            if short_e * scale > MAX_IMAGE_SHORT_EDGE:
                scale = min(scale, MAX_IMAGE_SHORT_EDGE / float(short_e))
            if scale < 1.0:
                nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            else:
                nw, nh = w, h
            if im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85, optimize=True)
            return buf.getvalue(), "image/jpeg", nw, nh
    except Exception:
        # Pillow 无法解码时保底按原字节保存（调用方已限制后缀与大小）
        return raw, "image/png", 0, 0


def save_attachment(filename: str, raw: bytes) -> dict:
    """保存并解析单个上传附件，返回可供前端预览与发消息引用的元数据。"""
    if not raw:
        raise err("VALIDATION_ERROR", "附件内容为空")
    if len(raw) > MAX_FILE_BYTES:
        raise err("VALIDATION_ERROR", f"单个附件最大允许 {MAX_FILE_BYTES // (1024 * 1024)} MB")
    clean_name = Path(filename or "file").name.strip() or "file"
    ext = Path(clean_name).suffix.lower()
    if ext not in IMAGE_EXTS and ext not in DOC_EXTS:
        raise err("VALIDATION_ERROR", f"暂不支持 {ext or '无后缀'} 类型附件（支持常见图片、PDF、Office、CSV、Markdown 与代码文本）")

    att_id = uid("att-")
    if ext in IMAGE_EXTS:
        comp_bytes, mime, w, h = _compress_image(raw)
        bin_path = CHAT_UPLOADS_DIR / f"{att_id}.jpg"
        bin_path.write_bytes(comp_bytes)
        est_tokens = max(85, ((w or 768) * (h or 768)) // 750)
        meta = {
            "att_id": att_id,
            "name": clean_name,
            "kind": "image",
            "mime": mime,
            "size": len(raw),
            "stored_size": len(comp_bytes),
            "width": w,
            "height": h,
            "est_tokens": est_tokens,
            "preview_url": f"/api/v1/chat/attachments/{att_id}/raw",
            "created_at": now(),
        }
    else:
        try:
            if ext == ".pdf":
                text = _extract_pdf(raw)
            elif ext == ".docx":
                text = _extract_docx(raw)
            elif ext == ".xlsx":
                text = _extract_xlsx(raw)
            elif ext == ".pptx":
                text = _extract_pptx(raw)
            else:
                text = _decode_bytes(raw)
        except Exception as exc:
            if hasattr(exc, "code"):
                raise
            raise err("VALIDATION_ERROR", f"解析附件 {clean_name} 失败：{exc}")
        text = smart_truncate_text(text.strip(), MAX_TEXT_CHARS_PER_FILE, label=clean_name)
        txt_path = CHAT_UPLOADS_DIR / f"{att_id}.txt"
        txt_path.write_text(text, encoding="utf-8")
        meta = {
            "att_id": att_id,
            "name": clean_name,
            "kind": "document",
            "mime": "text/plain",
            "size": len(raw),
            "char_count": len(text),
            "est_tokens": estimate_tokens(text),
            "excerpt": text[:160].replace("\n", " "),
            "created_at": now(),
        }
    (CHAT_UPLOADS_DIR / f"{att_id}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def load_attachment_meta(att_id: str) -> dict | None:
    aid = str(att_id or "").strip()
    if not _ATT_ID_RE.match(aid):
        return None
    mp = CHAT_UPLOADS_DIR / f"{aid}.meta.json"
    if not mp.is_file():
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def raw_image_path(att_id: str) -> tuple[Path, str]:
    meta = load_attachment_meta(att_id)
    if not meta or meta.get("kind") != "image":
        raise err("NOT_FOUND", "图片附件不存在")
    p = CHAT_UPLOADS_DIR / f"{meta['att_id']}.jpg"
    if not p.is_file():
        raise err("NOT_FOUND", "图片文件已清理")
    return p, str(meta.get("mime") or "image/jpeg")


def resolve_turn_attachments(att_ids: list | None) -> tuple[list[dict], str, list[dict]]:
    """解析本轮附件列表。

    返回 `(public_metas, doc_context_block, vision_image_parts)`：
    - `public_metas`：存入 `chat_message.meta.attachments` 的轻量摘要；
    - `doc_context_block`：拼入本轮请求文本的文档正文（含文件名标记）；
    - `vision_image_parts`：仅在本轮发送给多模态 LLM 的 `image_url` data URI 块（「图片只活一轮」）。
    """
    ids = [str(x).strip() for x in (att_ids or []) if str(x).strip()][:MAX_ATTACHMENTS_PER_TURN]
    if not ids:
        return [], "", []

    public_metas: list[dict] = []
    doc_sections: list[str] = []
    image_parts: list[dict] = []
    used_text = 0
    used_img_bytes = 0
    img_count = 0

    for aid in ids:
        meta = load_attachment_meta(aid)
        if not meta:
            continue
        pub = {k: meta[k] for k in ("att_id", "name", "kind", "size", "est_tokens") if k in meta}
        if meta.get("preview_url"):
            pub["preview_url"] = meta["preview_url"]
        if meta.get("char_count") is not None:
            pub["char_count"] = meta["char_count"]
        public_metas.append(pub)

        if meta.get("kind") == "image":
            if img_count >= MAX_IMAGES_PER_TURN:
                continue
            img_path = CHAT_UPLOADS_DIR / f"{aid}.jpg"
            if not img_path.is_file():
                continue
            raw_img = img_path.read_bytes()
            if used_img_bytes + len(raw_img) > MAX_TOTAL_IMAGE_BYTES:
                continue
            b64 = base64.b64encode(raw_img).decode("ascii")
            mime = meta.get("mime") or "image/jpeg"
            image_parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
                "_name": meta.get("name", "image.jpg"),
            })
            used_img_bytes += len(raw_img)
            img_count += 1
        else:
            txt_path = CHAT_UPLOADS_DIR / f"{aid}.txt"
            if not txt_path.is_file():
                continue
            remain = MAX_TOTAL_TEXT_CHARS - used_text
            if remain <= 200:
                continue
            txt = smart_truncate_text(txt_path.read_text(encoding="utf-8"), remain, label=meta.get("name", "附件"))
            used_text += len(txt)
            doc_sections.append(f"### 附件：{meta.get('name', aid)}\n{txt}")

    doc_block = ""
    if doc_sections:
        doc_block = "<attachments>\n" + "\n\n".join(doc_sections) + "\n</attachments>"
    return public_metas, doc_block, image_parts


def attach_vision_to_last_user(messages: list[dict], image_parts: list[dict]) -> list[dict]:
    """把本轮图片块挂到请求列表最后一条 role=user 消息上（返回新列表，不改原历史）。"""
    if not image_parts or not messages:
        return messages
    clean_parts = [{"type": "image_url", "image_url": p["image_url"]} for p in image_parts]
    out = [dict(m) for m in messages]
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("role") == "user":
            orig_text = out[i].get("content")
            if isinstance(orig_text, str):
                out[i] = {
                    **out[i],
                    "content": [{"type": "text", "text": orig_text or "请查看所附图片。"}, *clean_parts],
                }
            break
    return out


def flatten_multimodal_messages(messages: list[dict]) -> tuple[list[dict], bool]:
    """当上游纯文本模型拒绝 image_url 数组格式时，自动扁平化为文本说明重试。"""
    changed = False
    out: list[dict] = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            changed = True
            texts = []
            img_cnt = 0
            for part in c:
                if isinstance(part, dict):
                    if part.get("type") == "text" and part.get("text"):
                        texts.append(str(part["text"]))
                    elif part.get("type") == "image_url":
                        img_cnt += 1
            if img_cnt:
                texts.append(f"\n[注：用户附带了 {img_cnt} 张图片，但当前所选大模型接口不支持视觉图片直读，请结合文字描述作答或提示切换视觉模型]")
            out.append({**m, "content": "\n".join(texts).strip()})
        else:
            out.append(m)
    return out, changed


def estimate_session_context(sid: str | None, model_id: str | None = None,
                             pending_tokens: int = 0) -> dict:
    """实时估算某会话当前上下文窗口占用，供前端环形进度表展示。"""
    max_tokens = 65536
    model_label = ""
    try:
        cfg = llm_config.resolve(model_id or None, kind="chat")
        model_label = cfg.get("label") or cfg.get("model") or ""
        cw = int(cfg.get("context_window") or 0)
        if cw >= 4096:
            max_tokens = cw
        else:
            mlow = str(cfg.get("model") or "").lower()
            if any(k in mlow for k in ("128k", "qwen", "deepseek", "gpt-4o", "claude", "gemini")):
                max_tokens = 131072 if ("128k" in mlow or "claude" in mlow or "gemini" in mlow) else 65536
    except Exception:
        pass

    base_overhead = 2400  # 系统提示词 + 常用工具 Schema 基准预算
    msg_tokens = 0
    turns = 0
    compressed = False
    if sid:
        rows = chat_repo.message_rows_desc(sid, 40)
        compressed = len(rows) >= 30
        for r in rows:
            if r.get("role") == "user":
                turns += 1
            msg_tokens += estimate_tokens(r.get("content") or "")
            meta_s = r.get("meta") or ""
            if "tool_calls" in meta_s:
                msg_tokens += min(1200, len(meta_s) // 5)

    used = min(max_tokens, (base_overhead if (turns or pending_tokens) else 0) + msg_tokens + max(0, int(pending_tokens)))
    left = max(0, max_tokens - used)
    pct = round((used / max_tokens) * 100, 1) if max_tokens > 0 else 0.0
    return {
        "session_id": sid or "",
        "model_label": model_label,
        "used_tokens": used,
        "max_tokens": max_tokens,
        "left_tokens": left,
        "pct": pct,
        "turns": turns,
        "compressed": compressed,
    }
