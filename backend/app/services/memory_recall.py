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


# 轻量 CFD 领域同义词扩展（离线可解释，解决「边界层设置」召回不到「y_plus / 第一层高度」的字面盲区）
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "边界层": ("y_plus", "y+", "第一层", "首层", "增长率", "各向异性", "aniso"),
    "附面层": ("y_plus", "y+", "第一层", "首层", "增长率", "边界层"),
    "各向异性": ("边界层", "第一层", "首层", "增长率", "y_plus"),
    "首层": ("第一层", "y_plus", "y+", "边界层"),
    "第一层": ("首层", "y_plus", "y+", "边界层"),
    "水密": ("自由边", "公差", "补洞", "缝合", "watertight"),
    "自由边": ("水密", "公差", "缝合", "watertight"),
    "面网格": ("最小角", "长宽比", "网格尺寸", "surface"),
    "体网格": ("空间网格", "增长率", "正交", "volume"),
    "质量": ("最小角", "长宽比", "偏斜", "闸门", "判据"),
}

# 中英文领域等价映射：避免 agent.domain="missile" 与记忆表 domain="导弹" 失配
_DOMAIN_EQUIV: dict[str, tuple[str, ...]] = {
    "导弹": ("导弹", "missile"),
    "missile": ("导弹", "missile"),
    "飞机": ("飞机", "aircraft", "plane"),
    "aircraft": ("飞机", "aircraft", "plane"),
    "空天飞机": ("空天飞机", "spaceplane", "aerospace"),
    "spaceplane": ("空天飞机", "spaceplane", "aerospace"),
    "aerospace": ("空天飞机", "spaceplane", "aerospace"),
    "火箭": ("火箭", "运载火箭", "rocket"),
    "运载火箭": ("火箭", "运载火箭", "rocket"),
    "rocket": ("火箭", "运载火箭", "rocket"),
}

# 泛指「调取记忆/上次参数」的元词：用户在追问「用上次记忆里的参数继续」时并不包含具体参数名，
# 若把这些元词当作硬匹配词会导致所有参数得 0 分被过滤。
_GENERIC_RECALL_TRIGGERS: tuple[str, ...] = (
    "记忆", "上次", "之前", "以前", "历史", "老参数", "默认参数", "历史参数", "基线参数", "经验库", "台账",
)
_META_STOPWORDS: frozenset[str] = frozenset({
    "记忆", "上次", "之前", "以前", "历史", "经验", "参数", "继续", "沿用", "默认",
    "按照", "采用", "使用", "帮我", "一下", "里的", "里面", "刚才", "设置", "配置",
})


def _domain_variants(domain: str) -> tuple[str, ...]:
    d = (domain or "").strip().lower()
    if not d:
        return ()
    for k, vals in _DOMAIN_EQUIV.items():
        if k in d or d in k:
            return tuple(v.lower() for v in vals)
    return (d,)


def _clean_meta_noise(raw: str) -> str:
    """剥离『按上次记忆里的参数继续』等口头调取记忆外壳，避免中文连续切词产生『忆里/的参/数继』噪声词。"""
    import re
    s = re.sub(
        r"(?:请|帮我|直接|继续|沿用|按照|按|采用|使用|调取|参考|读取|用)*"
        r"(?:上次|之前|以前|刚才|历史|默认|已有|平台|库里|记忆库|记忆|经验库|台账)+"
        r"(?:里|中|内|面|的)*"
        r"(?:记忆|历史参数|默认参数|基线参数|参数|经验|设置|配置|方案|数据)*"
        r"(?:里|中|内|面|的)*",
        " ",
        raw,
    )
    s = re.sub(r"(?:继续|接着|下一步|执行|生成|处理|一下|吧|呢)+", " ", s)
    return s.strip()


def _split_terms(query_text: str) -> tuple[list[str], list[str], bool]:
    from .knowledge.retrieve import _terms
    raw = (query_text or "").lower()
    is_generic_intent = any(w in raw for w in _GENERIC_RECALL_TRIGGERS)
    cleaned = _clean_meta_noise(raw) if is_generic_intent else raw
    terms = [t.lower() for t in _terms(cleaned)] if cleaned else []
    content_terms = [t for t in terms if t not in _META_STOPWORDS]
    strong = [t for t in content_terms if len(t) >= 3]
    weak = [t for t in content_terms if len(t) == 2]
    for k, exps in _SYNONYMS.items():
        if k in raw:
            for e in exps:
                if len(e) >= 3 and e not in strong:
                    strong.append(e)
                elif len(e) == 2 and e not in weak:
                    weak.append(e)
    return strong, weak, is_generic_intent


def recall(query_text: str = "", domain: str = "", kind: str = "",
           limit: int = 6, published_only: bool = False) -> dict:
    """召回长期记忆。kind 可选 param / experience / ledger，空则三类都查。

    published_only=True 时仅召回已发布（已审批）的参数与经验，供自动预注入防污染；
    显式调 recall_memory 工具时默认 False，同时展示 published 与 pending（标注 status）。
    """
    strong, weak, is_generic_intent = _split_terms(query_text)
    dom_vars = _domain_variants(domain)
    # 若查询仅含「用上次记忆里的参数继续」这类泛指元词，转入按领域基线召回（若有领域或显式触发记忆词）
    allow_zero_score = (not strong and not weak) and (bool(dom_vars) or is_generic_intent or not (query_text or "").strip())
    has_query = bool(strong or weak)

    def field_score(head: str, body: str) -> int:
        """P1-5：字段加权——键/标题命中比正文命中更能说明相关性。"""
        h, b = (head or "").lower(), (body or "").lower()
        head_hit = sum(6 for t in strong if t in h) + sum(2 for t in weak if t in h)
        body_hit = sum(3 for t in strong if t in b) + sum(1 for t in weak if t in b)
        dom_bonus = 2 if (dom_vars and any(dv in h for dv in dom_vars)) else 0
        return head_hit + body_hit + (dom_bonus if (head_hit or body_hit or allow_zero_score) else 0)

    def domain_ok(row: dict) -> bool:
        if not dom_vars:
            return True
        d = (row.get("domain") or "").strip().lower()
        if not d or d in ("通用", "general", "all", "全平台"):
            return True
        return any((dv in d) or (d in dv) for dv in dom_vars)

    out: dict = {"param": [], "experience": [], "ledger": []}
    try:
        if kind in ("", "param"):
            scored = []
            for p in memory_repo.list_params():
                if published_only and p.get("status") != "published":
                    continue
                if not domain_ok(p):
                    continue
                s = field_score(
                    f"{p.get('key', '')} {p.get('domain', '')} {p.get('model', '')} {p.get('part', '')}",
                    f"{p.get('value', '')}")
                if has_query and s <= 0:
                    continue
                if not has_query and not allow_zero_score:
                    continue
                scored.append((s, p))
            # published 优先，其次相关度，其次置信度
            scored.sort(key=lambda x: (x[1].get("status") != "published", -x[0],
                                       -(x[1].get("confidence") or 0)))
            out["param"] = [p for _, p in scored[:limit]]
        if kind in ("", "experience"):
            scored = []
            for e in memory_repo.list_experiences():
                if published_only and e.get("status") != "published":
                    continue
                if not domain_ok(e):
                    continue
                s = field_score(e.get("title", ""),
                                f"{e.get('statement', '')} {e.get('evidence', '')}")
                if has_query and s <= 0:
                    continue
                if not has_query and not allow_zero_score:
                    continue
                scored.append((s, e))
            scored.sort(key=lambda x: (x[1].get("status") != "published", -x[0]))
            out["experience"] = [e for _, e in scored[:limit]]
        if kind in ("", "ledger"):
            scored = []
            for row in memory_repo.list_ledger():
                if not domain_ok(row):
                    continue
                blob = " ".join(str(v) for k, v in row.items()
                                if k not in ("id", "updated_at") and isinstance(v, str))
                s = field_score(row.get("task_id", ""), blob)
                if has_query and s <= 0:
                    continue
                if not has_query and not allow_zero_score:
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


def recall_prompt(query_text: str, domain: str = "", limit: int = 4,
                  published_only: bool = True) -> str:
    """供主循环自动注入：默认只注入已发布记忆（防待审未核实参数污染），无命中返回空串。"""
    try:
        return render_recall(recall(query_text, domain=domain, limit=limit,
                                    published_only=published_only))
    except Exception:
        return ""


__all__ = ["recall", "render_recall", "recall_prompt"]
