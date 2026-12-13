"""能力注册中心（Capability Registry）。

解决的问题
----------
原来智能体的提示词里没有任何工具/Skill 信息：
- 新增了工具或 Skill，智能体「看不见」，不会用；
- 删除了工具，智能体可能还在推荐它；
- Skill 只是登记表里的一行名字，正文从不被读取。

本模块提供**每轮实时发现**的统一入口：
    discover()  →  {tools, skills, categories, knowledge_facets}

约定（解耦要点）
----------------
1. **不缓存清单**。每次调用都实时查库，因此界面上新增/删除/停用后，
   下一次对话立刻生效，不需要重启服务、不需要改代码。
2. **只读聚合，不改他人数据**。本模块只 SELECT，写入由各 API 负责。
3. **按场景裁剪**。discover(query=...) 会按用户问题相关性排序并限量，
   避免把 144 个工具全塞进提示词把上下文撑爆。
4. 任何一路失败都降级为空列表并记 degraded，不影响其余能力发现。
"""
from __future__ import annotations

import json
import re

from ..repo import tool_repo


# 中文意图 → 英文工具名词根映射。
# 作用：让「查询面对象」这类中文提问也能把 GetAllObjectByType 排到前面。
# 纯规则、离线、可解释；新增领域词只改这张表，不动排序逻辑。
_INTENT_ROOTS: dict[str, tuple[str, ...]] = {
    "查询": ("get", "query", "list", "examine"),
    "查看": ("get", "query", "list", "examine"),
    "列出": ("getall", "list"),
    "对象": ("object", "getall"),
    "面": ("face", "surface", "object"),
    "体": ("block", "volume", "object"),
    "导入": ("import", "open"),
    "打开": ("open", "spd"),
    "工程": ("spd", "project", "working"),
    "保存": ("save", "export"),
    "导出": ("export", "save"),
    "面网格": ("gensurfacemesh", "surface"),
    "体网格": ("genvolumemesh", "volume"),
    "空间网格": ("genvolumemesh", "volume"),
    "网格": ("mesh", "grid"),
    "水密": ("watertight", "dealwatertight"),
    "自由边": ("edge", "checkgridedge", "watertight"),
    "补洞": ("hole", "watertight"),
    "缝合": ("stitch", "watertight"),
    "各向异性": ("anisotropy", "anisotropic"),
    "边界层": ("boundary", "layer", "anisotropy"),
    "质量": ("check", "examine", "quality"),
    "检查": ("check", "examine"),
    "边界": ("boundary", "bc"),
    "部件": ("part", "segment", "object"),
    "分割": ("segment", "split"),
    "导弹": ("missile",),
    "飞机": ("aircraft", "wing", "nacelle"),
    "删除": ("delete", "remove", "clear"),
    "撤销": ("undo",),
    "重做": ("redo",),
}


# ------------------------------------------------------------------ 工具发现
def list_tools(domain: str = "", category: str = "", only_enabled: bool = True) -> list[dict]:
    """实时工具清单。含平台登记工具与 MCP 客户端发现的远程工具。

    平台工具（tool 表）是「已纳管、可编排」的；
    MCP 发现的远程工具是「可调用但未纳管」的，两者都返回，用 origin 区分。
    """
    out: list[dict] = []
    for r in tool_repo.discover_tools(domain, category, only_enabled):
        try:
            r["schema"] = json.loads(r.get("schema_json") or "{}")
        except Exception:
            r["schema"] = {}
        r["origin"] = "platform"
        r["tags"] = _as_list(r.get("tags"))
        out.append(r)
    return out


def list_remote_tools(only_connected: bool = True, dedup: bool = True) -> list[dict]:
    """MCP 客户端发现的远程工具（实时读 discovered_tools_json）。

    客户端被删除或停用后，这里的工具随之消失——这正是「感知删除」的实现。

    两处修复（移植智能体循环时发现）：
    1. **按工具名去重**。同一个 GridStar 服务被注册成多个 MCP 客户端时，
       同名工具会重复出现几十次（实测 2592 条里大量重名），
       既撑爆提示词又让模型困惑。按 name 保留最新注册的一份。
    2. **带上 inputSchema**。原实现只取 name/description，
       参数结构丢失后模型不知道该怎么传参，干脆不调工具。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for c in tool_repo.list_clients():
        if only_connected and c.get("status") != "connected":
            continue
        # v3.24 #70 客户端级启用开关：停用后其远程工具立刻退出能力清单（与原型同口径）。
        # 老数据没有 enabled 列时按启用处理，不因迁移而误停用既有客户端。
        if c.get("enabled") is not None and not c.get("enabled"):
            continue
        try:
            names = json.loads(c.get("discovered_tools_json") or "[]")
        except Exception:
            names = []
        # v3.24 #70 逐工具停用名单：只剔工具、不停整个客户端。
        try:
            off = set(json.loads(c.get("disabled_tools_json") or "[]"))
        except Exception:
            off = set()
        for n in names:
            name = n if isinstance(n, str) else (n.get("name") or "")
            if not name:
                continue
            if name in off:
                # v3.24 #70 被**显式停用**的工具要占位（seen），否则同一个 GridStar
                # 被注册成多个客户端时，去重会从另一个客户端把同名工具补回来，
                # 表现为「停了却还在」。显式停用是人的决定，优先级高于「保留最新一份」。
                seen.add(name)
                continue
            if dedup and name in seen:
                continue
            seen.add(name)
            meta = n if isinstance(n, dict) else {}
            out.append({"tool_id": name, "label": name, "remote_name": name,
                        "client_id": c["client_id"], "client_name": c["name"],
                        "endpoint": c.get("endpoint") or "",
                        "origin": "mcp", "enabled": 1, "domain": "mcp",
                        "description": meta.get("description", ""),
                        "schema": meta.get("inputSchema") or meta.get("input_schema") or {}})
    return out


# ------------------------------------------------------------------ Skill 发现
def list_skills(domain: str = "", only_enabled: bool = True) -> list[dict]:
    """实时 Skill 清单，含正文与步骤。"""
    rows = tool_repo.discover_skills(domain, only_enabled)
    # 统一分类标签单独放 facet_tags，不覆盖既有 tags（自由文本标签，匹配逻辑在用）
    try:
        from . import taxonomy
        ft = taxonomy.tags_of_many("skill", [r["skill_id"] for r in rows])
    except Exception:
        ft = {}
    for r in rows:
        r["steps"] = _as_list(r.get("steps_json"))
        r["tags"] = _as_list(r.get("tags"))
        r["has_content"] = bool((r.get("content") or "").strip())
        r["facet_tags"] = ft.get(r["skill_id"], [])
    return rows


def match_skills(text: str, limit: int = 3, skills: list[dict] | None = None) -> list[dict]:
    """按用户问题匹配 Skill：触发词命中优先，其次名称/标签/描述。

    纯规则、可解释、离线；命中即返回证据词，便于界面展示「为什么选它」。
    支持外部传入已查好的 skills 列表以消除 discover() 内的重复全表查询。
    """
    hay = (text or "").lower()
    scored = []
    pool = skills if skills is not None else list_skills()
    for s in pool:
        score, ev = 0, []
        for trig in re.split(r"[,，;；\s]+", s.get("trigger") or ""):
            t = trig.strip().lower()
            if t and len(t) >= 2 and t in hay:
                score += 3; ev.append(trig.strip())
        name = (s.get("name") or "").lower()
        if name and name in hay:
            score += 4; ev.append(s["name"])
        for tag in s["tags"]:
            if tag and tag.lower() in hay:
                score += 2; ev.append(tag)
        desc = (s.get("description") or "").lower()
        # 描述里的中文词做二元 gram 命中，避免整段描述全字符串匹配永不命中
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", desc)[:12]:
            if run in hay:
                score += 1; ev.append(run)
        if score > 0:
            scored.append({**s, "match_score": score, "evidence": list(dict.fromkeys(ev))[:5]})
    scored.sort(key=lambda x: -x["match_score"])
    return scored[:limit]


def skill_body(skill_id: str) -> dict:
    """读取单个 Skill 的完整正文，供智能体注入或界面预览。"""
    s = tool_repo.get_skill(skill_id)
    if not s:
        return {}
    s["steps"] = _as_list(s.get("steps_json"))
    s["tags"] = _as_list(s.get("tags"))
    try:
        from . import taxonomy
        s["facet_tags"] = taxonomy.tags_of("skill", skill_id)
    except Exception:
        s["facet_tags"] = []
    return s


def _skill_tool_names(skills: list[dict]) -> set[str]:
    """从命中 Skill 的**完整正文**里抽出被点名的工具名（小写）。

    两个坑（v3.50 实测）：
    1. discover/match_skills 返回的是轻量列表，content 与 steps **都是空的**
       （正文只在 read_skill / skill_body 时才加载），直接读 s["content"] 恒为空。
    2. 不能用 \\b 作词边界：Python re 的 Unicode 模式下中文也算 \\w，
       「用ImportCADFile导入」里中文与字母之间没有边界，\\b 匹配不到。
       改用「前后不接 ASCII 字母数字」的显式断言。
    """
    names: set[str] = set()
    for s in skills or []:
        # list_skills() 本身已带完整 content/steps；仅当调用方传入轻量对象缺正文时才回退查库，消除 N+1
        body: dict = {}
        if not (s.get("content") or s.get("steps")) and s.get("skill_id"):
            try:
                body = skill_body(s["skill_id"]) or {}
            except Exception:
                body = {}
        blob = " ".join([
            str(s.get("content") or body.get("content") or ""),
            str(s.get("description") or body.get("description") or ""),
            " ".join(str(x) for x in (s.get("steps") or body.get("steps") or [])),
        ])
        for w in re.findall(r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9]{5,}(?![A-Za-z0-9])", blob):
            if any(c.islower() for c in w) and any(c.isupper() for c in w[1:]):
                names.add(w.lower())
    return names


# ------------------------------------------------------------------ 统一发现
def discover(query_text: str = "", domain: str = "", top_tools: int = 12,
             top_skills: int = 3, include_remote: bool = True) -> dict:
    """智能体每轮调用：实时发现可用能力 + 按场景裁剪。

    返回结构稳定，前端与提示词构造都依赖它：
      tools / remote_tools / skills / matched_skills / categories / facets / degraded
    """
    degraded: list[str] = []
    try:
        tools = list_tools(domain=domain)
    except Exception:
        tools = []; degraded.append("tools_unavailable")
    try:
        remote = list_remote_tools() if include_remote else []
    except Exception:
        remote = []; degraded.append("mcp_unavailable")
    try:
        skills = list_skills(domain=domain)
    except Exception:
        skills = []; degraded.append("skills_unavailable")
    try:
        matched = match_skills(query_text, top_skills, skills=skills) if query_text else []
    except Exception:
        matched = []

    # 工具按与问题的相关性排序：命中名称/描述的排前面，其余保持原序。
    # 不做硬过滤——用户问「有哪些工具」时也要能列出全部。
    if query_text:
        hay = query_text.lower()
        terms = [w for w in re.findall(r"[A-Za-z_]{3,}", hay)]
        terms += re.findall(r"[\u4e00-\u9fff]{2,}", hay)[:8]
        # 中文意图 → 英文工具名词根。用户说「查询面对象」时，
        # 中文词匹配不到 GetAllObjectByType，导致该工具排不进前 N 个、
        # 模型看不到它就不会调。这里补一层规则映射（离线、可解释）。
        for zh, roots in _INTENT_ROOTS.items():
            if zh in hay:
                terms.extend(roots)

        # v3.50：命中 Skill 正文/步骤里点名的工具**强制置顶**。
        # 原实现只按用户问句的词根排序，导弹 12 阶段流程需要的 ImportCADFile /
        # DealWatertight / UGUGSp 等排不进前 N 名，模型看不到就报「缺少工具」。
        # Skill 是流程的权威定义，它点名的工具必须常驻候选集。
        skill_tools = _skill_tool_names(matched)

        def rel(t: dict) -> int:
            name = (t.get("tool_id") or "").lower()
            rname = (t.get("remote_name") or "").lower()
            blob = f"{name} {rname} {t.get('label','')} {t.get('description','')}".lower()
            score = sum(1 for w in terms if w and w in blob)
            # 词根命中工具名本身权重更高（描述里偶然出现不算强相关）
            score += sum(2 for w in terms if w and len(w) >= 4 and w in name)
            if name in skill_tools or rname in skill_tools:
                score += 1000
            return score
        tools = sorted(tools, key=lambda t: -rel(t))
        remote = sorted(remote, key=lambda t: -rel(t))

    cats = sorted({(t.get("category") or t.get("domain") or "未分类") for t in tools})
    try:
        from .knowledge import facets
        fs = [{"facet_id": f["facet_id"], "name": f["name"], "entry_count": f["entry_count"]}
              for f in facets.list_facets()]
    except Exception:
        fs = []; degraded.append("facets_unavailable")

    return {
        "tools": tools[:top_tools], "tool_total": len(tools),
        "remote_tools": remote[:top_tools], "remote_total": len(remote),
        # v3.50：全量工具名（不受 top_tools 截断）。提示词据此告知模型
        # 「平台一共有这些工具」，避免它把未加载 schema 的工具误判为不存在。
        "tool_all_names": [t["tool_id"] for t in tools],
        "remote_all_names": [t.get("remote_name") or t["tool_id"] for t in remote],
        "skills": skills, "matched_skills": matched,
        "categories": cats, "facets": fs, "degraded": degraded,
        "live": True,  # 标记：本清单为实时查询结果，非缓存
    }


def build_capability_prompt(d: dict) -> str:
    """把发现结果拼成提示词片段。

    只给「能力清单」，不给执行结果——避免模型误以为工具已经跑过。
    """
    lines: list[str] = []
    if d.get("matched_skills"):
        lines.append("【可用 Skill（按当前问题匹配，含正文要点）】")
        for s in d["matched_skills"]:
            body = (s.get("content") or s.get("description") or "").strip().replace("\n", " ")
            lines.append(f"- {s['name']}（触发：{s.get('trigger') or '—'}）：{body[:400]}")
            if s.get("steps"):
                lines.append("  步骤：" + " → ".join(str(x) for x in s["steps"][:8]))
    elif d.get("skills"):
        lines.append("【已注册 Skill】" + "、".join(s["name"] for s in d["skills"][:8]))
    if d.get("tools"):
        lines.append("【平台已纳管工具（共 %d 个，全部真实可用）】" % d.get("tool_total", 0))
        for t in d["tools"][:12]:
            lines.append(f"- {t['tool_id']}：{(t.get('description') or t.get('label') or '')[:80]}")
    remote_all = d.get("remote_all_names") or [t["tool_id"] for t in (d.get("remote_tools") or [])]
    if remote_all:
        loaded = [t.get("remote_name") or t["tool_id"] for t in (d.get("remote_tools") or [])]
        loaded_set = set(loaded)
        rest = [n for n in remote_all if n not in loaded_set]
        lines.append("【MCP 远程工具（共 %d 个，**全部真实可用**）】" % d.get("remote_total", len(remote_all)))
        if loaded:
            lines.append("本轮已加载调用 schema（%d 个，可直接调用）：%s"
                         % (len(loaded), "、".join(loaded)))
        if rest:
            lines.append("其余已纳管工具（%d 个，尚未加载 schema，**不是不存在**）：%s"
                         % (len(rest), "、".join(rest)))
    if not lines:
        return ""
    lines.append(
        "注意：以上为**实时查询**结果。上述已加载与其余已纳管清单里的工具都真实存在——"
        "若需要的工具尚未加载 schema，用 load_tools 按名加载后即可调用，"
        "**不要声称「缺少工具」或「工具不可用」**。只有清单外的名字才视为不存在，不要编造。")
    return "\n".join(lines)


def _as_list(v) -> list:
    """兼容多种历史写法：JSON 数组 / 逗号分隔串 / None / {steps,resources} 对象。

    最后一种来自文件导入的 Skill：steps_json 里同时存了步骤与资源清单，
    这里取出 steps 数组，避免把整个 dict 当成一个「步骤」渲染进提示词。
    """
    if not v:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return v.get("steps") or []
    try:
        p = json.loads(v)
        if isinstance(p, dict):
            return p.get("steps") or []
        return p if isinstance(p, list) else [p]
    except Exception:
        return [x.strip() for x in re.split(r"[,，]", str(v)) if x.strip()]


def skill_resources(skill_id: str) -> list[str]:
    """列出某个 Skill 包内的资源文件相对路径（供渐进披露按需读取）。"""
    s = tool_repo.get_skill_steps(skill_id)
    if not s:
        return []
    try:
        p = json.loads(s.get("steps_json") or "[]")
        if isinstance(p, dict):
            return p.get("resources") or []
    except Exception:
        pass
    return []
