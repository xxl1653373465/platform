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
from urllib.parse import urlparse

from ..repo import tool_repo
from . import runtime_cfg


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


def _norm_ep(ep: str) -> str:
    """端点归一化：判定「同一个后端」。/sse 后缀、尾斜杠、localhost 别名视为同一。"""
    ep = (ep or "").strip().rstrip("/")
    if ep.endswith("/sse"):
        ep = ep[:-4].rstrip("/")
    return ep.replace("://localhost", "://127.0.0.1")


def _ns_tool_id(name: str, suffix: str, used: set[str]) -> str:
    """为跨后端同名工具生成命名空间 ID（首个保留原名，其余 name__来源ID）。

    模型可见名即 OpenAI function name，只允许 [A-Za-z0-9_-] 且 ≤64 字符，
    故后缀取 client_id/service_id 并净化；仍冲突时追加数字尾缀。
    """
    s = re.sub(r"[^A-Za-z0-9_-]", "_", suffix or "x")
    tid = f"{name}__{s}"[:64]
    base, i = tid, 2
    while tid in used:
        tail = f"_{i}"
        tid = base[:64 - len(tail)] + tail
        i += 1
    return tid


def list_remote_tools(only_connected: bool = True, dedup: bool = True) -> list[dict]:
    """MCP 客户端发现的远程工具 + GridStar 直注工具（实时读库）。

    客户端被删除或停用后，这里的工具随之消失——这正是「感知删除」的实现。

    多后端共存（1313 + 1314 + 更多）：
    - 同一后端（端点归一化后相同）被注册成多个客户端 → 按 (端点, 名) 去重，
      只保留一份，避免同名工具重复几十次撑爆提示词；
    - 不同后端的同名工具 → 首个保留原名，其余得 `名__来源ID` 命名空间 ID，
      同时进入能力清单、按各自端点路由；执行时 tool_exec 经 remote_name
      映射回真实 MCP 工具名。模型可见名统一为 tool_id。
    - 逐工具停用按 (端点, 名) 记录：停用一个客户端不误伤其他后端的同名工具，
      同一后端的同名工具也不会被别的客户端「补回」（停了却还在）。
    """
    out: list[dict] = []
    used_ids: set[str] = set()
    bare_owner: dict[str, str] = {}        # 原名 -> 首个占用者的归一化端点
    emitted: set[tuple[str, str]] = set()  # (端点, 名) 已产出
    blocked: set[tuple[str, str]] = set()  # (端点, 名) 被显式停用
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
        ep = _norm_ep(c.get("endpoint") or "")
        for n in names:
            name = n if isinstance(n, str) else (n.get("name") or "")
            if not name:
                continue
            if name == "CallGridStarFunction":
                # 通用转发是内部执行通道，不暴露给模型：防止绕过工具白名单/
                # 挂载隔离按名直调任意 GridStar 函数。
                continue
            if name in off:
                blocked.add((ep, name))
                continue
            if (ep, name) in blocked or (ep, name) in emitted:
                continue
            tid = name
            if name in bare_owner and bare_owner[name] != ep and dedup:
                tid = _ns_tool_id(name, c["client_id"], used_ids)
            else:
                bare_owner.setdefault(name, ep)
            used_ids.add(tid)
            emitted.add((ep, name))
            meta = n if isinstance(n, dict) else {}
            desc = meta.get("description", "")
            label = name
            if tid != name:
                label = f"{name}（{c['name']}）"
                desc = f"[后端：{c['name']}] {desc}"
            out.append({"tool_id": tid, "label": label, "remote_name": name,
                        "client_id": c["client_id"], "client_name": c["name"],
                        "endpoint": c.get("endpoint") or "",
                        "transport": c.get("transport") or "sse",
                        "auth": c.get("auth") or "none",
                        "token": c.get("token") or "",
                        "origin": "mcp", "enabled": 1, "domain": "mcp",
                        "description": desc,
                        "schema": meta.get("inputSchema") or meta.get("input_schema") or {}})
    # GridStar 直注工具（tool 表 gs_function 非空）：GridStar.exe 新注册的函数
    # 在前端登记名称与参数 schema 后即进入可调用清单，无需新增 MCP 封装。
    # 执行时 tool_exec 翻译为 CallGridStarFunction 通用转发（via_generic 标记）。
    # 路由按所属 MCP 服务的端点：第二个后端（如 :1314）注册独立服务/封装实例后，
    # 挂在其下的直注工具自动发往对应端点；未配端点时兜底本地托管实例。
    # 同后端已有同名 MCP 封装时让位（静态封装优先）；跨后端同名则命名空间共存。
    for t in tool_repo.discover_tools(only_enabled=True):
        fn = (t.get("gs_function") or "").strip()
        if not fn or fn == "CallGridStarFunction":
            continue
        try:
            schema = json.loads(t.get("schema_json") or "{}")
        except Exception:
            schema = {}
        svc = tool_repo.get_mcp_service(t.get("mcp_service_id") or "") or {}
        proto = (svc.get("protocol") or "mcp").strip().lower()
        ep_raw = (svc.get("endpoint") or "").strip().rstrip("/")
        if proto == "http-rpc":
            if ep_raw.isdigit() and 1 <= int(ep_raw) <= 65535:
                ep_raw = f"http://127.0.0.1:{ep_raw}"
            elif ep_raw and "://" not in ep_raw and ":" in ep_raw:
                ep_raw = "http://" + ep_raw
            ep_raw = ep_raw or runtime_cfg.http_url()
        else:
            if ep_raw and urlparse(ep_raw).path in ("", "/"):
                ep_raw += "/sse"
            ep_raw = ep_raw or runtime_cfg.mcp_sse()
        ep = _norm_ep(ep_raw)
        if (ep, fn) in emitted or (ep, fn) in blocked:
            continue
        tid = fn
        if fn in bare_owner and bare_owner[fn] != ep and dedup:
            tid = _ns_tool_id(fn, t.get("mcp_service_id") or "gs", used_ids)
        else:
            bare_owner.setdefault(fn, ep)
        used_ids.add(tid)
        emitted.add((ep, fn))
        label = t.get("label") or fn
        desc = t.get("description") or ""
        if tid != fn:
            src = svc.get("name") or "直注"
            label = f"{label}（{src}）"
            desc = f"[后端：{src}] {desc}"
        out.append({"tool_id": tid, "label": label, "remote_name": fn,
                    "client_id": "", "client_name": svc.get("name") or ("HTTP 直调" if proto == "http-rpc" else "GridStar 直注"),
                    "endpoint": ep_raw, "origin": "platform", "enabled": 1,
                    "domain": t.get("domain") or "mesh",
                    "via_generic": proto != "http-rpc",
                    "via_http_rpc": proto == "http-rpc",
                    "protocol": proto,
                    "description": desc, "schema": schema})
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
        res_list = _extract_resources(r.get("steps_json"))
        r["resource_count"] = len(res_list)
        r["file_count"] = len(res_list) + (1 if (r.get("source_path") or r["has_content"]) else 0)
    return rows


def match_skills(text: str, limit: int = 3, skills: list[dict] | None = None,
                 boost_ids: set[str] | None = None) -> list[dict]:
    """按用户问题匹配 Skill：触发词/名称/标签优先，其次中英文分词与意图词根。

    纯规则、可解释、离线；命中即返回证据词，便于界面展示「为什么选它」。
    支持外部传入已查好的 skills 列表以消除 discover() 内的重复全表查询。
    """
    hay = (text or "").lower()
    if not hay.strip():
        return []
    # 查询侧分词：中英文强/弱词项 + 中文意图对应的英文词根（让中文问句能命中英文命名的 Skill）
    q_strong: list[str] = []
    q_weak: list[str] = []
    for w in re.findall(r"[a-z0-9_.\-]{2,}", hay):
        (q_strong if len(w) >= 3 else q_weak).append(w)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", hay):
        if len(run) <= 6:
            q_strong.append(run)
        else:
            q_strong.extend(run[i:i + 3] for i in range(len(run) - 2))
        q_weak.extend(run[i:i + 2] for i in range(len(run) - 1))
    for zh, roots in _INTENT_ROOTS.items():
        if zh in hay:
            q_strong.extend(r for r in roots if len(r) >= 3)
    q_strong = list(dict.fromkeys(q_strong))[:24]
    q_weak = list(dict.fromkeys(q_weak))[:24]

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
        elif name:
            # 英文连字符/下划线命名的 Skill（如 missile-cfd-meshing-workflow）按词段匹配
            name_hits = [w for w in q_strong if len(w) >= 3 and w in name]
            if name_hits:
                score += min(4, 2 * len(name_hits))
                ev.extend(name_hits[:2])
        for tag in s.get("tags") or []:
            if tag and tag.lower() in hay:
                score += 2; ev.append(tag)
        for ft in s.get("facet_tags") or []:
            fn = (ft.get("name") or "").strip()
            fc = (ft.get("code") or "").strip().lower()
            if fn and len(fn) >= 2 and fn.lower() in hay:
                score += 2; ev.append(fn)
            elif fc and len(fc) >= 3 and fc in hay:
                score += 2; ev.append(fn or fc)
        desc = (s.get("description") or "").lower()
        dom = (s.get("domain") or "").lower()
        blob = f"{name} {dom} {desc}"
        # 双向真实 2/3-gram 与词根命中（替代旧版整段连续中文永不命中的逻辑），设上限防长描述噪声
        desc_score = 0
        for t in q_strong:
            if t in blob:
                desc_score += 2; ev.append(t)
                if desc_score >= 6:
                    break
        if desc_score < 4:
            for t in q_weak:
                if t in blob:
                    desc_score += 1; ev.append(t)
                    if desc_score >= 4:
                        break
        score += desc_score
        # P1-6：人工挂载的 Skill 优先——即使关键词分低于未挂载项，也不能被 [:limit] 挤掉。
        if boost_ids and (s.get("skill_id") in boost_ids or s.get("name") in boost_ids):
            score += 100
            ev.insert(0, "已挂载")
        if score > 0:
            scored.append({**s, "match_score": score, "evidence": list(dict.fromkeys(ev))[:5]})
    scored.sort(key=lambda x: -x["match_score"])
    return scored[:limit]


def skill_body(skill_id: str) -> dict:
    """读取单个 Skill 的完整正文，供智能体注入或界面预览（支持 skill_id 或精确名称兜底）。"""
    key = (skill_id or "").strip()
    if not key:
        return {}
    s = tool_repo.get_skill(key) or tool_repo.get_skill_by_name(key)
    if not s:
        return {}
    real_id = s["skill_id"]
    s["steps"] = _as_list(s.get("steps_json"))
    s["tags"] = _as_list(s.get("tags"))
    try:
        from . import taxonomy
        s["facet_tags"] = taxonomy.tags_of("skill", real_id)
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
             top_skills: int = 3, include_remote: bool = True,
             boost_skill_ids: set[str] | None = None) -> dict:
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
        matched = match_skills(query_text, top_skills, skills=skills,
                               boost_ids=boost_skill_ids) if query_text else []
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
        # 模型可见名统一为 tool_id（跨后端同名时为命名空间 ID），与 schema/路由一致
        "remote_all_names": [t["tool_id"] for t in remote],
        "skills": skills, "matched_skills": matched,
        "categories": cats, "facets": fs, "degraded": degraded,
        "live": True,  # 标记：本清单为实时查询结果，非缓存
    }


def boost_skill_tools(caps: dict) -> dict:
    """按裁剪后最终保留的 Skill（优先 matched_skills，否则挂载的 skills）重新置顶其点名工具。"""
    src_skills = caps.get("matched_skills") or caps.get("skills") or []
    skill_tools = _skill_tool_names(src_skills)
    if not skill_tools:
        return caps

    def _key(t: dict) -> int:
        n1 = (t.get("tool_id") or "").lower()
        n2 = (t.get("remote_name") or "").lower()
        return 0 if (n1 in skill_tools or n2 in skill_tools) else 1

    out = dict(caps)
    if out.get("tools"):
        out["tools"] = sorted(out["tools"], key=_key)
    if out.get("remote_tools"):
        out["remote_tools"] = sorted(out["remote_tools"], key=_key)
    return out


def build_capability_prompt(d: dict) -> str:
    """把发现结果拼成提示词片段。

    只给「能力清单」，不给执行结果——避免模型误以为工具已经跑过。
    显式输出 skill_id，确保模型调 read_skill(skill_id=...) 时直接命中准确标识。
    """
    lines: list[str] = []
    matched = d.get("matched_skills") or []
    all_skills = d.get("skills") or []
    matched_ids = {s.get("skill_id") for s in matched}
    if matched:
        lines.append("【可用 Skill（按当前问题匹配，执行专项流程前用 read_skill(skill_id=...) 读全文）】")
        for s in matched:
            sid = s.get("skill_id") or ""
            body = (s.get("content") or s.get("description") or "").strip().replace("\n", " ")
            res_n = int(s.get("resource_count") or 0)
            extra = f"，含 {res_n} 个配套文档" if res_n else ""
            lines.append(f"- skill_id=`{sid}`｜{s['name']}（触发：{s.get('trigger') or '—'}{extra}）：{body[:360]}")
            if s.get("steps"):
                lines.append("  步骤：" + " → ".join(str(x) for x in s["steps"][:8]))
        others = [s for s in all_skills if s.get("skill_id") not in matched_ids][:8]
        if others:
            lines.append("其余已注册 Skill（按需 read_skill）：" + "、".join(
                f"`{s['skill_id']}`({s['name']})" for s in others
            ))
    elif all_skills:
        lines.append("【已注册 Skill（涉及对应流程时调 read_skill(skill_id=...) 读取正文）】")
        for s in all_skills[:12]:
            desc = (s.get("description") or "").strip().replace("\n", " ")
            lines.append(f"- skill_id=`{s['skill_id']}`｜{s['name']}" + (f"：{desc[:80]}" if desc else ""))
    if d.get("tools"):
        lines.append("【平台已纳管工具（共 %d 个，全部真实可用）】" % d.get("tool_total", 0))
        for t in d["tools"][:12]:
            lines.append(f"- {t['tool_id']}：{(t.get('description') or t.get('label') or '')[:80]}")
    remote_all = d.get("remote_all_names") or [t["tool_id"] for t in (d.get("remote_tools") or [])]
    if remote_all:
        loaded = [t["tool_id"] for t in (d.get("remote_tools") or [])]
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


def _extract_resources(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, dict):
        return list(v.get("resources") or [])
    try:
        p = json.loads(v)
        if isinstance(p, dict):
            return list(p.get("resources") or [])
    except Exception:
        pass
    return []


def skill_resources(skill_id: str) -> list[str]:
    """列出某个 Skill 包内的资源文件相对路径（供渐进披露按需读取）。"""
    s = tool_repo.get_skill_steps(skill_id)
    if not s:
        return []
    return _extract_resources(s.get("steps_json"))
