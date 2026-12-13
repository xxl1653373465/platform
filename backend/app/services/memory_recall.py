"""长期记忆召回 —— 让「用上次记忆里的参数」真的能查到。

背景（v3.50）：智能体的 memory_hints 通道此前只接了 chat_memory 的**会话**记忆，
memory_param / memory_experience / memory_ledger 三张**长期**记忆表从未被智能体
读过，也没有任何工具能查。用户说「用记忆里的参数」时模型无路可走。

召回口径：
- 参数记忆按 key/value/domain/model/part 做词项重叠打分，同分按 confidence 降序；
  published 优先于 pending（pending 是待审沉淀，标注出来让模型知道可信度）。
- 经验记忆按 title/statement/evidence 打分。
- 任务台账按 task/lesson 打分，取同类任务的教训。
只读，不写库；任何异常降级为空，不影响主流程。
"""
from __future__ import annotations

import logging

from ..repo import memory_repo

logger = logging.getLogger(__name__)


def _split_terms(query_text: str) -> tuple[list[str], list[str]]:
    from .knowledge.retrieve import _terms
    terms = [t.lower() for t in _terms(query_text or "")]
    return ([t for t in terms if len(t) >= 3], [t for t in terms if len(t) == 2])


def recall(query_text: str = "", domain: str = "", kind: str = "",
           limit: int = 6) -> dict:
    """召回长期记忆。kind 可选 param / experience / ledger，空则三类都查。"""
    strong, weak = _split_terms(query_text)
    has_query = bool(strong or weak)

    def score(blob: str) -> int:
        b = (blob or "").lower()
        return sum(4 for t in strong if t in b) + sum(1 for t in weak if t in b)

    def domain_ok(row: dict) -> bool:
        if not domain:
            return True
        d = (row.get("domain") or "").strip()
        return (not d) or (domain in d) or (d in domain)

    out: dict = {"param": [], "experience": [], "ledger": []}
    try:
        if kind in ("", "param"):
            scored = []
            for p in memory_repo.list_params():
                if not domain_ok(p):
                    continue
                s = score(f"{p.get('key', '')} {p.get('value', '')} {p.get('domain', '')} "
                          f"{p.get('model', '')} {p.get('part', '')}")
                if has_query and s <= 0:
                    continue
                scored.append((s, p))
            # published 优先，其次相关度，其次置信度
            scored.sort(key=lambda x: (x[1].get("status") != "published", -x[0],
                                       -(x[1].get("confidence") or 0)))
            out["param"] = [p for _, p in scored[:limit]]
        if kind in ("", "experience"):
            scored = []
            for e in memory_repo.list_experiences():
                if not domain_ok(e):
                    continue
                s = score(f"{e.get('title', '')} {e.get('statement', '')} {e.get('evidence', '')}")
                if has_query and s <= 0:
                    continue
                scored.append((s, e))
            scored.sort(key=lambda x: -x[0])
            out["experience"] = [e for _, e in scored[:limit]]
        if kind in ("", "ledger"):
            scored = []
            for row in memory_repo.list_ledger():
                if not domain_ok(row):
                    continue
                blob = " ".join(str(v) for k, v in row.items()
                                if k not in ("id", "updated_at") and isinstance(v, str))
                s = score(blob)
                if has_query and s <= 0:
                    continue
                scored.append((s, row))
            scored.sort(key=lambda x: -x[0])
            out["ledger"] = [row for _, row in scored[:limit]]
    except Exception as exc:
        logger.warning("长期记忆召回失败：%s", exc)
    return out


def render_recall(res: dict, max_chars: int = 1600) -> str:
    """渲染成注入文本 / 工具回执。参数值不截断，便于直接传参。"""
    lines: list[str] = []
    params = res.get("param") or []
    if params:
        lines.append("### 参数记忆（可直接引用，注意 status）")
        for p in params[:6]:
            st = p.get("status") or ""
            conf = p.get("confidence")
            tag = f"[{st}" + (f" 置信度{conf}" if conf is not None else "") + "]"
            ctx = "/".join(str(p[k]) for k in ("domain", "model", "part") if p.get(k))
            lines.append(f"- {p.get('key', '')} = {p.get('value', '')} {tag}"
                         + (f"（{ctx}）" if ctx else ""))
    exps = res.get("experience") or []
    if exps:
        lines.append("### 经验记忆")
        for e in exps[:4]:
            body = (e.get("statement") or "").strip().replace("\n", " ")[:200]
            lines.append(f"- {e.get('title', '')}：{body}")
    led = res.get("ledger") or []
    if led:
        lines.append("### 同类任务台账")
        for row in led[:3]:
            # memory_ledger 实际列：task_id/result/lesson/reusable_params
            lesson = (row.get("lesson") or row.get("result") or "").strip().replace("\n", " ")[:200]
            rp = (row.get("reusable_params") or "").strip().replace("\n", " ")[:160]
            line = f"- 任务 {row.get('task_id', '')}：{lesson}"
            if rp:
                line += f"｜可复用参数：{rp}"
            lines.append(line)
    text = "\n".join(lines)
    return text[:max_chars]


def recall_prompt(query_text: str, domain: str = "", limit: int = 4) -> str:
    """供主循环自动注入：无命中返回空串。"""
    try:
        return render_recall(recall(query_text, domain=domain, limit=limit))
    except Exception:
        return ""


__all__ = ["recall", "render_recall", "recall_prompt"]
