"""知识库目录与路由 —— 让「提到专业问题就去对应的库查详细内容」成立。

为什么需要目录 + 路由（v3.50 实测结论）
--------------------------------------
1. 原智能体知识通道只走 facets.resolve_for(domain/part/stage)，**必须先识别出
   领域词**才查；「面网格质量怎么样」这类没有领域词的问题直接返回空。
2. 全库 hybrid 也不够：14 个库里 **10 个 chunk=0**（只有种子条目，没有正文），
   它们的 vectors 列是入库时填的假数字。路由到这些库走 hybrid 会一无所获，
   必须同时走 facets 条目通道拿标题+摘要 —— 所以是「目录 + 路由 + 双通道」。
3. 目录把「每个库有什么」直接告诉模型（库名 + 描述 + 条目标题 + 正文段数），
   模型据此自己选库调 query_knowledge(library=...)，零额外 LLM 调用、可解释。

路由打分用「库名 + 描述 + 领域 + 条目标题」做词项重叠：条目标题往往与用户
问题几乎一字不差（「水密公差 0.004 的适用场景」），是最强的路由信号。
"""
from __future__ import annotations

import re
import threading
import time

from ...repo import knowledge_repo

# 目录变化不频繁（建库/入库才变），60s 缓存避免每轮重复聚合查询；加锁防失效瞬间并发击穿
_TTL = 60.0
_lock = threading.Lock()
_cache: dict = {"ts": 0.0, "rows": []}


def library_catalog(force: bool = False) -> list[dict]:
    """库目录：库名/描述/领域/条目数/正文段数/条目标题。"""
    now = time.monotonic()
    with _lock:
        if not force and _cache["rows"] and now - _cache["ts"] < _TTL:
            return _cache["rows"]
    rows = []
    try:
        for r in knowledge_repo.library_catalog_rows():
            lid = r["library_id"]
            try:
                titles = knowledge_repo.entry_titles_of(lid, 8)
            except Exception:
                titles = []
            rows.append({
                "library_id": lid,
                "name": r.get("name") or lid,
                "description": (r.get("description") or "").strip(),
                "domain": r.get("domain") or "",
                "entries": int(r.get("entries") or 0),
                "chunks": int(r.get("chunks") or 0),
                "titles": titles,
            })
    except Exception:
        rows = []
    with _lock:
        _cache.update(ts=now, rows=rows)
    return rows


def invalidate() -> None:
    """建库/入库/删库后调用，让目录立即反映变化。"""
    with _lock:
        _cache.update(ts=0.0, rows=[])


def render_catalog(max_chars: int = 2600, allowed_libs: list[str] | None = None) -> str:
    """渲染成系统提示词里的「知识库目录」。

    allowed_libs:
      - None 表示不限制（全平台知识库目录）；
      - list（含空列表 []）表示严格仅渲染该智能体挂载的白名单库，空列表返回空串。
    标注正文段数很关键：模型据此知道该库能不能查到原文——
    chunks=0 的库只有条目摘要，需要更详细内容时不要指望它。
    """
    libs = library_catalog()
    if allowed_libs is not None:
        allow = set(allowed_libs)
        if not allow:
            return ""
        libs = [lib for lib in libs if lib["library_id"] in allow]
    if not libs:
        return ""
    lines = ["按问题相关性选库，用 query_knowledge(library=\"库id\", query=\"问题\") 检索；"
             "不指定 library 则全库检索。「正文」为可检索原文段数，0 表示只有条目摘要。"]
    used = len(lines[0])
    for lib in libs:
        head = (f"- {lib['library_id']} {lib['name']}"
                f"（条目 {lib['entries']}｜正文 {lib['chunks']} 段）")
        if lib["description"]:
            head += f"：{lib['description'][:90]}"
        if used + len(head) > max_chars:
            break
        lines.append(head)
        used += len(head)
        if lib["titles"]:
            tl = "    条目：" + " / ".join(t["title"] for t in lib["titles"][:6])
            if used + len(tl) <= max_chars:
                lines.append(tl)
                used += len(tl)
    return "\n".join(lines)


def route(text: str, limit: int = 3) -> list[str]:
    """按问题内容选库：库名/描述/领域/条目标题的词项重叠打分。

    返回 library_id 列表（可能为空 → 调用方退全库）。强判别项（≥3 字）权重更高，
    避免 2-gram 把无关库也拉进来。
    """
    from .retrieve import _terms

    terms = _terms(text or "")
    if not terms:
        return []
    strong = [t.lower() for t in terms if len(t) >= 3]
    weak = [t.lower() for t in terms if len(t) == 2]
    scored: list[tuple[int, str]] = []
    for lib in library_catalog():
        blob = " ".join([
            lib["name"], lib["description"], lib["domain"],
            " ".join(t["title"] for t in lib["titles"]),
        ]).lower()
        if not blob.strip():
            continue
        score = sum(3 for t in strong if t in blob) + sum(1 for t in weak if t in blob)
        if score > 0:
            scored.append((score, lib["library_id"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [lid for _, lid in scored[:limit]]


def library_names_map() -> dict[str, str]:
    """library_id → 库名，供渲染命中来源。"""
    return {lib["library_id"]: lib["name"] for lib in library_catalog()}


def resolve_library(name_or_id: str) -> str | None:
    """把模型给的库名/库 id 解析成 library_id（大小写与空格宽容）。"""
    def _norm(s: str) -> str:
        # 去全部空白：库名「GridStar 工具参数库」模型常写成「GridStar工具参数库」
        return re.sub(r"\s+", "", (s or "")).lower()

    key = _norm(name_or_id)
    if not key:
        return None
    libs = library_catalog()
    for lib in libs:
        if _norm(lib["library_id"]) == key or _norm(lib["name"]) == key:
            return lib["library_id"]
    # 退一步：包含匹配（模型可能只写了「工具参数库」而全名是「GridStar 工具参数库」）
    for lib in libs:
        if key in _norm(lib["name"]) or key in _norm(lib["library_id"]):
            return lib["library_id"]
    return None


__all__ = ["library_catalog", "render_catalog", "route", "invalidate",
           "library_names_map", "resolve_library"]
