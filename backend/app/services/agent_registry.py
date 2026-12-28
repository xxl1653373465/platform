"""智能体注册表 —— 智能体成为可管理实体（可新增/分类/挂能力/互相调用）。

用户需求（2026-12-01）：
    「智能体也可以新增，可以把当前的工具和 skill 挂到智能体下，智能体就会
      根据 skill 和工具和任务描述去干活；智能体直接能够互相调用，有一个
      总的调度智能体，能够发现和调用其他智能体；智能体也有分类，可以按
      业务和功能分。」

设计要点（解耦）
----------------
1. 数据存 agent_def 表（core/db.py 已建），本模块是唯一读写入口；
   api 层只做参数校验与权限，loop.py 只消费本模块的裁剪/目录函数。
2. **挂载语义**：tools_json / skills_json 为空数组 = 不限制（可用全平台能力）；
   非空 = 白名单，capability.discover 的结果按白名单裁剪后才进提示词。
   工具/Skill 被删除后，白名单里失效的 id 自然匹配不到 —— 实时感知删除。
3. **分类**：category=business（业务域：导弹/飞机/几何/网格…）/
   function（功能：调度/检索/沉淀…）。新增分类不需要改代码。
4. **总调度**：is_dispatcher=1 的智能体获得 call_agent 内部工具与
   实时智能体目录，可把子任务委派给其他智能体；调用深度有上限防递归。
5. 内置智能体（builtin=1）可改不可删，保证平台开箱即用。
"""
from __future__ import annotations

import json

from ..core.db import uid, transaction
from ..core.errors import err
from ..repo import agent_repo, llm_repo, tool_repo

CATEGORIES = ("business", "function")
CATEGORY_LABELS = {"business": "业务智能体", "function": "功能智能体"}
MOUNT_MODES = ("mounted", "all")
DISPATCHER_ID = "ag-dispatcher"


def effective_mode(agent: dict | None, kind: str) -> str:
    """解析智能体在某一能力维度（tools / skills / knowledge）的生效模式。

    - 显式配置了 `tools_mode` / `skills_mode` / `knowledge_mode` 时直接返回（'mounted' | 'all'）；
    - 无 agent（未选智能体）时返回 'all'；
    - 兼容不含 *_mode 键的旧测试 dict：白名单非空视作 'mounted'，为空视作 'all'。
    """
    if agent is None:
        return "all"
    m = agent.get(f"{kind}_mode")
    if m in MOUNT_MODES:
        return str(m)
    list_key = "knowledge_libs" if kind == "knowledge" else kind
    return "mounted" if agent.get(list_key) else "all"


def knowledge_scope(agent: dict | None) -> tuple[str, list[str] | None]:
    """返回智能体知识库访问范围：(mode, allowed_libs)。

    - ("off", [])          : rag_mode='off'，完全关闭知识库检索；
    - ("mounted", [...])   : 严格仅限挂载的知识库（空列表 [] = 0 个库可读）；
    - ("all", None)        : 显式允许全平台知识库（按库目录/场景自动路由）。
    """
    if agent and (agent.get("rag_mode") or "smart") == "off":
        return "off", []
    if effective_mode(agent, "knowledge") == "mounted":
        return "mounted", list((agent or {}).get("knowledge_libs") or [])
    return "all", None


def _as_list(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, list):
        return [str(x) for x in v if x]
    try:
        p = json.loads(v)
        return [str(x) for x in p if x] if isinstance(p, list) else []
    except Exception:
        return []


def _row_out(r: dict, tags: list[dict] | None = None) -> dict:
    """表行 → API/循环消费的结构（JSON 列展开为数组）。"""
    out = dict(r)
    out["tools"] = _as_list(r.get("tools_json"))
    out["skills"] = _as_list(r.get("skills_json"))
    out["rag_mode"] = r.get("rag_mode") or "smart"
    # v3.50：知识/记忆配置；v3.54：显式三路挂载模式开关（'mounted' 仅已挂载 / 'all' 全平台开放）
    out["knowledge_libs"] = _as_list(r.get("knowledge_libs_json"))
    out["tools_mode"] = r.get("tools_mode") if r.get("tools_mode") in MOUNT_MODES else "mounted"
    out["skills_mode"] = r.get("skills_mode") if r.get("skills_mode") in MOUNT_MODES else "mounted"
    out["knowledge_mode"] = r.get("knowledge_mode") if r.get("knowledge_mode") in MOUNT_MODES else "mounted"
    mem = r.get("memory_enabled")
    out["memory_enabled"] = 1 if mem is None else int(mem)
    out["domain"] = r.get("domain") or ""
    out["category_label"] = CATEGORY_LABELS.get(r.get("category") or "", r.get("category") or "")
    # 统一分类标签（跨模块共用章节）；list_agents 批量传入 tags 消除 N+1
    if tags is not None:
        out["tags"] = tags
    else:
        try:
            from . import taxonomy
            out["tags"] = taxonomy.tags_of("agent", r["agent_id"])
        except Exception:
            out["tags"] = []
    return out


# ---------------------------------------------------------------- 种子
def ensure_seed() -> None:
    """幂等种入内置智能体：总调度 + 导弹网格 + 知识检索。

    业务智能体的 Skill 挂载在种子时按名称实时解析（库里有什么挂什么），
    解析不到就留空 = 不限制，绝不因种子失败影响启动。
    """
    if agent_repo.any_agent():
        return

    def _find_skill(keyword: str) -> list[str]:
        rows = tool_repo.skill_ids_by_name(f"%{keyword}%")
        return [r["skill_id"] for r in rows]

    with transaction():
        agent_repo.insert_builtin_agent(
            DISPATCHER_ID, "总调度智能体", "function",
            "理解用户任务并拆解，把子任务委派给最合适的专业智能体协作完成。"
            "自身只有只读工具，专业流程一律委派，不自己执行。",
            "", "[]", "[]", "", 1,
            tools_mode="all", skills_mode="mounted", knowledge_mode="all")
        agent_repo.insert_builtin_agent(
            "ag-missile", "导弹网格智能体", "business",
            "负责导弹外形的 CFD 网格全流程：几何导入、水密处理、面网格、"
            "各向异性边界层、体网格与质量检查。熟悉导弹 12 阶段流程 Skill。",
            "", "[]", json.dumps(_find_skill("导弹"), ensure_ascii=False), "", 0,
            tools_mode="all", skills_mode="mounted", knowledge_mode="all")
        agent_repo.insert_builtin_agent(
            "ag-knowledge", "知识检索智能体", "function",
            "负责按领域/部件/阶段检索知识库与经验记忆，汇总处理方法、"
            "参数基线与判据，为其他智能体和用户提供有依据的答案。",
            "", "[]", "[]", "", 0,
            tools_mode="mounted", skills_mode="mounted", knowledge_mode="all")


# ---------------------------------------------------------------- 读
def list_agents(category: str = "", enabled_only: bool = True) -> list[dict]:
    rows = agent_repo.list_agent_rows(category, enabled_only)
    if not rows:
        return []
    try:
        from . import taxonomy
        tag_map = taxonomy.tags_of_many("agent", [r["agent_id"] for r in rows])
    except Exception:
        tag_map = {}
    return [_row_out(r, tags=tag_map.get(r["agent_id"], [])) for r in rows]


def get_agent(agent_id: str) -> dict | None:
    r = agent_repo.get_agent_row(agent_id)
    return _row_out(r) if r else None


def dispatcher() -> dict | None:
    """当前总调度（启用中的第一个 is_dispatcher=1）。"""
    r = agent_repo.dispatcher_row()
    return _row_out(r) if r else None


def catalog(exclude_id: str = "") -> list[dict]:
    """供调度器发现的智能体目录（不含自己，防自调用）。"""
    return [a for a in list_agents() if a["agent_id"] != exclude_id]


def catalog_prompt(items: list[dict]) -> str:
    """目录 → 提示词片段。description 就是「任务描述」，调度依据。"""
    if not items:
        return ("（当前没有其他可用智能体。你只有只读工具，无法执行专业流程——"
                "请向用户说明需要先在「智能体」页面启用对口的专业智能体。）")
    lines = []
    for a in items:
        tm = effective_mode(a, "tools")
        sm = effective_mode(a, "skills")
        km, klibs = knowledge_scope(a)
        t_desc = "全平台工具" if tm == "all" else f"{len(a['tools'])} 工具"
        s_desc = "全平台 Skill" if sm == "all" else f"{len(a['skills'])} Skill"
        k_desc = "关闭知识库" if km == "off" else ("全平台知识库" if km == "all" else f"{len(klibs or [])} 知识库")
        scope = f"{t_desc} / {s_desc} / {k_desc}"
        lines.append(f"- **{a['agent_id']}**｜{a['name']}（{a['category_label']}，{scope}）："
                     f"{(a.get('description') or '无描述')[:120]}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 能力裁剪
def filter_caps(caps: dict, agent: dict) -> dict:
    """按智能体三路挂载模式裁剪 capability.discover 的结果。

    - tools_mode='mounted'：严格仅保留 tools_wl（空列表 = 0 个工具，彻底隔离）；
    - skills_mode='mounted'：严格仅保留 skills_wl（空列表 = 0 个 Skill，彻底隔离）；
    - *_mode='all'：显式允许全平台对应能力。
    """
    tools_mode = effective_mode(agent, "tools")
    skills_mode = effective_mode(agent, "skills")
    tools_wl = set(agent.get("tools") or [])
    skills_wl = set(agent.get("skills") or [])
    out = dict(caps)
    if tools_mode == "mounted":
        def _hit(t: dict) -> bool:
            return (t.get("tool_id") in tools_wl or
                    t.get("remote_name") in tools_wl or
                    t.get("label") in tools_wl)
        out["tools"] = [t for t in caps.get("tools") or [] if _hit(t)]
        out["remote_tools"] = [t for t in caps.get("remote_tools") or [] if _hit(t)]
        # 同步裁剪全量名单，防止白名单外工具经提示词暴露或 load_tools 绕过限制
        out["tool_all_names"] = [n for n in caps.get("tool_all_names") or [] if n in tools_wl]
        out["remote_all_names"] = [n for n in caps.get("remote_all_names") or [] if n in tools_wl]
        out["tool_total"] = len(out["tools"])
        out["remote_total"] = len(out["remote_tools"])
        out["categories"] = sorted({(t.get("category") or t.get("domain") or "未分类")
                                    for t in out["tools"]})
    if skills_mode == "mounted":
        out["skills"] = [s for s in caps.get("skills") or []
                         if s.get("skill_id") in skills_wl or s.get("name") in skills_wl]
        out["matched_skills"] = [s for s in caps.get("matched_skills") or []
                                 if s.get("skill_id") in skills_wl or s.get("name") in skills_wl]
    return out


def dispatcher_caps(caps: dict) -> dict:
    """总调度只保留**只读**工具（v3.50）。

    背景缺陷：6 个智能体的 tools_json 全是 []，而「白名单为空 = 不限制」，
    于是总调度拿到了全平台 144 个工具（含 MissileSurfMeshGenerate 等写操作），
    加上 dispatcher_prompt 里「单步操作自己调工具更快」的措辞，它就自己
    开跑了导弹网格全流程——本该委派给 ag-missile。

    这里把边界硬化：调度是大管家，只允许查状态（Get/Query/Check/Examine…），
    生成/处理/导出类写操作一律委派。全量名单同步裁剪，避免提示词里
    列出它其实无权调用的工具，也防止 load_tools 绕过限制。
    """
    from .agent.tool_exec import is_readonly

    def _ro(t: dict) -> bool:
        return is_readonly(t.get("remote_name") or t.get("tool_id") or "")

    out = dict(caps)
    out["tools"] = [t for t in caps.get("tools") or [] if _ro(t)]
    out["remote_tools"] = [t for t in caps.get("remote_tools") or [] if _ro(t)]
    out["tool_all_names"] = [n for n in caps.get("tool_all_names") or [] if is_readonly(n)]
    out["remote_all_names"] = [n for n in caps.get("remote_all_names") or [] if is_readonly(n)]
    out["tool_total"] = len(out["tool_all_names"])
    out["remote_total"] = len(out["remote_all_names"])
    out["categories"] = sorted({(t.get("category") or t.get("domain") or "未分类")
                                for t in out["tools"]})
    return out


def persona_prompt(agent: dict) -> str:
    """智能体专属人设段（拼在平台系统提示词之后）。"""
    ag_name = agent.get("name") or agent.get("agent_id") or "智能体"
    cat_lbl = agent.get("category_label") or agent.get("category") or "专业智能体"
    lines = [f"\n## 你的身份\n你是「{ag_name}」（{cat_lbl}）。"
             f"{agent.get('description') or ''}"]
    if (effective_mode(agent, "tools") == "mounted"
            or effective_mode(agent, "skills") == "mounted"
            or effective_mode(agent, "knowledge") == "mounted"):
        lines.append("你只允许使用已挂载给你的工具、Skill 与知识库（上方清单与目录已按挂载严格裁剪），"
                     "未挂载的能力视为不存在，不要尝试越权调用或编造结果。")
    if agent.get("system_prompt"):
        lines.append(f"\n## 专属工作准则\n{agent['system_prompt']}")
    if not agent.get("is_dispatcher"):
        lines.append(
            "\n## 协同与记忆交接规范\n"
            "- 若上下文附带 `<handoff_context>` 或【会话上下文】/【会话共享草稿纸】，请优先复用其中已确认的数模路径、工况参数与前序对象 ID，不要重复向用户追问已知参数。\n"
            "- 执行过程中产出的关键中间值（如部件分组名、几何尺寸、自由边数量、产物路径、对象 ID），请用 `write_note` 写入共享草稿纸，确保总调度与下游智能体拿到精确值。\n"
            "- 回复结论请简明结构化：列出已完成动作、核心定量指标、产物/依据 ID；若缺少必填参数且知识库与记忆均无依据，直接调用 `ask_user` 给出明确问题与可选项。"
        )
    return "\n".join(lines)


def dispatcher_prompt(items: list[dict]) -> str:
    """总调度的协作指引 + 实时目录。"""
    return ("\n## 多智能体协作（你是总调度）\n"
            "你可以用 call_agent 把子任务委派给下列专业智能体，它们会带着自己挂载的"
            "工具与 Skill 独立执行并返回结构化回执：\n"
            + catalog_prompt(items) +
            "\n\n## 你的边界（硬约束）\n"
            "你是**大管家**，不是执行者。你只有**只读**工具（查状态/查对象/检查），"
            "**没有**生成、处理、导出类写操作工具——那些能力在专业智能体手里。\n"
            "因此：涉及几何导入、水密处理、面/体网格生成、各向异性、导出、求解等"
            "**任何专业流程，一律用 call_agent 委派，不得自己尝试执行**。\n"
            "即使某一步看起来很简单（比如「只生成一次面网格」），也必须委派——"
            "你没有那个工具，自己干只会失败或编造结果。\n\n"
            "协作规则：\n"
            "1. **清晰委派（task 四要素）**：选对口的专业智能体，在 `task` 中写清"
            "①目标动作、②输入路径/对象 ID、③已确认参数与约束、④期望产出与验收判据。"
            "只有「当前工程是什么状态」这类纯查询才自己用只读工具回答。\n"
            "2. **并行与串行编排**：互不依赖的子任务（如「检索知识库/记忆参数基线」与「状态核查/多部件独立分析」）"
            "**应在同一轮同时发起多个 `call_agent` 并行执行（默认 `parallel=true`）**；"
            "有严格先后依赖的工序（如先水密修复→再表面网格→再体网格）设 `parallel=false` 或按轮次核验前序结果后再推进下一步，不要原样重复委派。\n"
            "3. **核验真实执行证据与 `ask_user` 联动**：以子智能体回执中的「实际已执行工具与回执」为准核验完成度；"
            "若子智能体返回「待用户确认问题（ask_user）」，先看同行子智能体或已有上下文是否已给出答案——"
            "已有则补充参数后重新委派，未有则**立即调用 `ask_user`** 把问题与建议选项转达给用户，绝不自行猜测数值。\n"
            "4. **失败调整与兜底**：子智能体失败时，结合其失败回执调整参数描述或切换对口智能体重新委派，"
            "不要自己接手写操作；连续两次失败则向用户说明卡点与建议方案。\n"
            "5. **统一汇总输出**：不要为子流程细节自建冗长 update_plan；全部子任务完成后，由你整合各智能体的定量指标、产物路径与知识/记忆依据，向用户输出一份条理清晰的最终答复。")


# ---------------------------------------------------------------- 写（供 API 层）
def save_agent(body: dict, agent_id: str | None = None) -> str:
    name = (body.get("name") or "").strip()
    if not name:
        raise err("VALIDATION_ERROR", "name 必填")
    category = body.get("category", "business")
    if category not in CATEGORIES:
        raise err("VALIDATION_ERROR", f"category 只能是 {'/'.join(CATEGORIES)}")
    tools = body.get("tools")
    skills = body.get("skills")
    for label, v in (("tools", tools), ("skills", skills)):
        if v is not None and not isinstance(v, list):
            raise err("VALIDATION_ERROR", f"{label} 必须是 id 数组")
    model_id = body.get("model_id") or ""
    if model_id and not llm_repo.model_exists(model_id):
        raise err("VALIDATION_ERROR", f"绑定的模型不存在：{model_id}")
    # v3.50：知识/记忆配置。rag_mode 此前根本没被保存过（界面上改了也不生效）。
    rag_mode = body.get("rag_mode")
    if rag_mode is not None and rag_mode not in ("smart", "always", "off"):
        raise err("VALIDATION_ERROR", "rag_mode 只能是 smart/always/off")
    for mk in ("tools_mode", "skills_mode", "knowledge_mode"):
        mv = body.get(mk)
        if mv is not None and mv not in MOUNT_MODES:
            raise err("VALIDATION_ERROR", f"{mk} 只能是 mounted/all")
    knowledge_libs = body.get("knowledge_libs")
    if knowledge_libs is not None and not isinstance(knowledge_libs, list):
        raise err("VALIDATION_ERROR", "knowledge_libs 必须是知识库 id 数组")
    if knowledge_libs:
        from ..repo import knowledge_repo
        known = {r["library_id"] for r in knowledge_repo.list_libraries()}
        bad = [x for x in knowledge_libs if x not in known]
        if bad:
            raise err("VALIDATION_ERROR", f"知识库不存在：{'、'.join(bad)}")

    aid = agent_id or uid("ag-")
    old = agent_repo.get_agent_row(aid) if agent_id else None
    if agent_id and not old:
        raise err("NOT_FOUND", "智能体不存在")
    # 显式传 null / 老库该列为 NULL 时都要兜底成 1，否则 int(None) 直接抛异常
    mem_raw = body.get("memory_enabled")
    if mem_raw is None:
        mem_raw = (old or {}).get("memory_enabled")
    memory_enabled = 1 if mem_raw is None else int(mem_raw)
    domain = body.get("domain")
    if domain is None:
        domain = (old or {}).get("domain") or ""
    # 三路挂载模式：新建智能体默认全部为 'mounted'（严格按挂载隔离）；编辑未传时沿用旧值
    tools_mode = body.get("tools_mode") or ((old or {}).get("tools_mode") if old else None) or "mounted"
    skills_mode = body.get("skills_mode") or ((old or {}).get("skills_mode") if old else None) or "mounted"
    knowledge_mode = body.get("knowledge_mode") or ((old or {}).get("knowledge_mode") if old else None) or "mounted"
    with transaction():
        if old:
            agent_repo.update_agent_row(
                aid, name, category, body.get("description", old["description"]),
                body.get("system_prompt", old["system_prompt"]),
                json.dumps(tools if tools is not None else _as_list(old["tools_json"]), ensure_ascii=False),
                json.dumps(skills if skills is not None else _as_list(old["skills_json"]), ensure_ascii=False),
                model_id or (old["model_id"] or ""),
                int(body.get("is_dispatcher", old["is_dispatcher"])),
                int(body.get("enabled", old["enabled"])),
                rag_mode or (old.get("rag_mode") or "smart"),
                json.dumps(knowledge_libs if knowledge_libs is not None
                           else _as_list(old.get("knowledge_libs_json")), ensure_ascii=False),
                memory_enabled, domain,
                tools_mode=tools_mode, skills_mode=skills_mode, knowledge_mode=knowledge_mode)
        else:
            agent_repo.insert_agent_row(
                aid, name, category, body.get("description", ""),
                body.get("system_prompt", ""),
                json.dumps(tools or [], ensure_ascii=False),
                json.dumps(skills or [], ensure_ascii=False),
                model_id, int(body.get("is_dispatcher", 0)),
                int(body.get("enabled", 1)),
                rag_mode or "smart",
                json.dumps(knowledge_libs or [], ensure_ascii=False),
                memory_enabled, domain,
                tools_mode=tools_mode, skills_mode=skills_mode, knowledge_mode=knowledge_mode)
    # 统一分类：智能体也挂全平台共用章节（与知识库/记忆/MCP/Skill 同一套）。
    # 独立 try：分类失败不影响智能体注册本身。
    if body.get("tag_ids") is not None:
        try:
            from . import taxonomy
            taxonomy.set_tags("agent", aid, body.get("tag_ids") or [])
        except Exception:
            pass
    return aid


def delete_agent(agent_id: str) -> None:
    a = agent_repo.get_agent_row(agent_id)
    if not a:
        raise err("NOT_FOUND", "智能体不存在")
    if a["builtin"]:
        raise err("VALIDATION_ERROR", "内置智能体可停用/修改，但不能删除")
    agent_repo.delete_agent_row(agent_id)
    try:
        from . import taxonomy
        taxonomy.clear_entity("agent", agent_id)
    except Exception:
        pass
