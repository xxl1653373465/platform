"""智能体内置工具定义与分派子模块（自 loop.py 拆分）。

包含：
- INTERNAL_TOOLS / CALL_AGENT_TOOL 声明与 is_internal_tool()
- _handle_internal()：计划管理、Skill 正文与资源读取、知识检索/详读、长期记忆召回
"""
from __future__ import annotations

import re
from typing import Any, Callable

from ...repo import tool_repo
from .. import capability
from .loop_knowledge import _group_libs, _knowledge_cached
from .session import AgentSession

# P0-2：Skill 正文上限。原 6000 字硬截断会切掉主流程 Skill 的「硬闸门 / 完成标准」。
# 提到 12000 覆盖现有最长正文（sk-1 为 9880 字），超限时给分节读取引导。
SKILL_BODY_MAX_CHARS = 12000


def _sanitize_skill_body(body: str) -> str:
    """清除历史正文里已废弃的 enable_tool_group 指引。

    平台没有该工具（能力实时发现），但线上 skill 表的旧正文仍含此写法，
    sync_builtin_skill_packages 又明确不覆盖已有正文；若不在注入时改写，
    模型会照读后调用不存在的工具、白耗一轮。仓库内 Skill 文件已同步清理。
    """
    # 限制不跨行，避免残缺的 enable_tool_group( 吞掉后续正常正文
    body = re.sub(r"`?enable_tool_group\([^)\n]*\)`?",
                  "平台已实时提供全部工具，无需分组开关", body or "")
    body = re.sub(r"（(?:MCP[，,])?\s*`?missile`?\s*分组[，,]\s*"
                  r"(?:调用前先\s*)?平台已实时提供全部工具，无需分组开关）",
                  "（平台已实时提供全部工具，无需分组开关）", body)
    body = re.sub(r"（MCP[，,]\s*需\s*平台已实时提供全部工具，无需分组开关）",
                  "（MCP，平台已实时提供全部工具，无需分组开关）", body)
    return body


# ---------------------------------------------------------------- 内部工具声明
INTERNAL_TOOLS = [
    {"type": "function", "function": {
        "name": "update_plan",
        "description": ("建立分层任务计划（计划→阶段→步骤）。**整个任务只调用一次**："
                        "确定为多步任务后立即建立，之后推进状态一律用 update_node_status。"
                        "重复调用不会重建计划：系统按 id/标题合并并保留已完成进度，"
                        "结构未变时直接忽略。不要为了「更新状态」而重提计划。"),
        "parameters": {"type": "object", "properties": {
            "plan_id": {"type": "string", "description": "计划唯一标识，建立后保持不变"},
            "title": {"type": "string", "description": "计划标题"},
            "phases": {"type": "array", "description": "阶段列表", "items": {
                "type": "object", "properties": {
                    "id": {"type": "string"}, "title": {"type": "string"},
                    "note": {"type": "string"},
                    "acceptance": {"type": "string",
                                   "description": "可选。该阶段的可验收标准（如「面网格最小角>10°」），供终局评审核对"},
                    "status": {"type": "string",
                               "enum": ["pending", "in_progress", "done", "failed", "skipped"],
                               "description": "可选。已完成的阶段可直接标 done；只允许前进，不会把已完成改回待开始"},
                    "children": {"type": "array", "description": "该阶段的步骤", "items": {
                        "type": "object", "properties": {
                            "id": {"type": "string"}, "title": {"type": "string"},
                            "note": {"type": "string"},
                            "acceptance": {"type": "string",
                                           "description": "可选。该步骤的可验收标准，供终局评审核对"},
                            "status": {"type": "string",
                                       "enum": ["pending", "in_progress", "done", "failed", "skipped"],
                                       "description": "可选。已做完的步骤可直接标 done"}},
                        "required": ["id", "title"]}}},
                "required": ["id", "title"]}}},
            "required": ["plan_id", "title", "phases"]}}},
    {"type": "function", "function": {
        "name": "update_node_status",
        "description": ("更新计划节点状态——**这是推进计划的唯一方式**。"
                        "子节点全部完成后系统自动推进父节点。"
                        "**批量优先**：要改多个节点时用 nodes 数组一次提交，"
                        "不要为每个节点各发一次调用（会产生大量并行调用与重复日志）。"
                        "**只提交状态真的变了的节点**：已是目标状态的节点系统会忽略，"
                        "重复提交纯属浪费轮次。每完成一个步骤更新一次即可，"
                        "不要在每轮开头把已标过的节点再标一遍。"),
        "parameters": {"type": "object", "properties": {
            "node_id": {"type": "string", "description": "单节点 id（与 nodes 二选一）"},
            "status": {"type": "string",
                       "enum": ["pending", "in_progress", "done", "failed", "skipped"],
                       "description": "配合 node_id 使用"},
            "note": {"type": "string"},
            "nodes": {"type": "array",
                      "description": "批量更新（推荐）：一次提交多个节点的状态变化",
                      "items": {"type": "object", "properties": {
                          "node_id": {"type": "string"},
                          "status": {"type": "string",
                                     "enum": ["pending", "in_progress", "done",
                                              "failed", "skipped"]},
                          "note": {"type": "string"}},
                          "required": ["node_id", "status"]}}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "load_tools",
        "description": ("按名加载工具的调用 schema。能力清单里列出的所有远程工具都真实存在，"
                        "但本轮只加载了其中一部分的 schema；需要的工具若尚未加载 schema，"
                        "先用本工具加载，下一轮即可直接调用。**不要因为工具未加载就声称缺少工具。**"),
        "parameters": {"type": "object", "properties": {
            "names": {"type": "array", "items": {"type": "string"},
                      "description": "工具名列表，取自能力清单（精确名）"}},
            "required": ["names"]}}},
    {"type": "function", "function": {
        "name": "read_skill",
        "description": "读取一个 Skill 的完整正文与步骤。使用专项流程前必须先读。",
        "parameters": {"type": "object", "properties": {
            "skill_id": {"type": "string", "description": "Skill 标识，取自能力清单"}},
            "required": ["skill_id"]}}},
    {"type": "function", "function": {
        "name": "read_skill_resource",
        "description": ("读取 Skill 包内的资源文件（如 references/参数基线.md）。"
                        "路径必须用 read_skill 返回的清单里的精确相对路径。"),
        "parameters": {"type": "object", "properties": {
            "skill_id": {"type": "string"},
            "path": {"type": "string", "description": "包内相对路径"}},
            "required": ["skill_id", "path"]}}},
    {"type": "function", "function": {
        "name": "query_knowledge",
        "description": ("检索知识库，取回处理方法、经验教训、参数基线、判据与**文档原文**。"
                        "涉及专业问题/参数/缺陷/流程时先查，避免凭空给参数。"
                        "query 用自然语言描述问题即可（不需要先识别领域）；"
                        "library 取自系统提示的「知识库目录」，按问题相关性选库，"
                        "不填则全库检索。返回带 entry_id / chunk_id，"
                        "需要更完整内容时用 read_knowledge_entry / read_knowledge_chunk。"),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string",
                      "description": "自然语言问题，如「面网格最小角质量闸门是多少」"},
            "library": {"type": "string",
                        "description": "库 id 或库名，取自知识库目录，如 kb-tool / 工具参数库"},
            "top_k": {"type": "integer", "description": "返回条数，默认 5，最大 12"},
            "domain": {"type": "string", "description": "（可选）领域，如 导弹/飞机/船舶"},
            "part": {"type": "string", "description": "（可选）部件，如 弹身/弹翼/进气道"},
            "stage": {"type": "string", "description": "（可选）阶段或缺陷，如 水密/自由边"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "read_knowledge_entry",
        "description": ("读一条知识条目的完整内容（参数基线/判据/方法）。"
                        "query_knowledge 给的摘要不足以确定数值时，用 entry_id 读全文再传参。"),
        "parameters": {"type": "object", "properties": {
            "entry_id": {"type": "string", "description": "取自 query_knowledge 返回的 entry_id"}},
            "required": ["entry_id"]}}},
    {"type": "function", "function": {
        "name": "read_knowledge_chunk",
        "description": ("读知识库文档原文的某一段及其上下文（前后各 window 段）。"
                        "query_knowledge 返回的原文片段被截断、需要看完整表格或前后文时用。"),
        "parameters": {"type": "object", "properties": {
            "chunk_id": {"type": "integer", "description": "取自 query_knowledge 返回的 chunk_id"},
            "window": {"type": "integer", "description": "前后各取几段，默认 2，最大 5"}},
            "required": ["chunk_id"]}}},
    {"type": "function", "function": {
        "name": "write_note",
        "description": ("草稿纸：把长工具回执里被截断的精确数值、对象 ID、失败根因"
                        "按 key 存到本会话，跨轮保留。工具结果过长或需要记住关键参数时用；"
                        "之后用 read_note 取回，避免反复查同一工具或丢失中间数值。"),
        "parameters": {"type": "object", "properties": {
            "key": {"type": "string", "description": "草稿键，如『弹体直径』『自由边根因』"},
            "value": {"type": "string", "description": "要保存的精确内容（≤4000 字）"}},
            "required": ["key", "value"]}}},
    {"type": "function", "function": {
        "name": "read_note",
        "description": ("读回本会话草稿纸。key 留空则列出所有已存键。"
                        "上下文压缩后需要精确数值/对象 ID 时用它取回。"),
        "parameters": {"type": "object", "properties": {
            "key": {"type": "string", "description": "草稿键；留空列出全部键"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "propose_memory",
        "description": ("主动沉淀记忆：把本轮确认的参数/经验/教训提交待审（不直接发布）。"
                        "涉及可复用数值、踩坑教训、同类任务结论时用；人工批准后进入长期记忆。"
                        "提交时务必给出 evidence（工具回执或知识条目 id）供审批核对。"),
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["param", "experience", "ledger"],
                     "description": "记忆类型：param 参数 / experience 经验 / ledger 台账"},
            "key": {"type": "string", "description": "param 的键名，如『弹体直径』"},
            "value": {"type": "string", "description": "要沉淀的内容（参数值或经验陈述）"},
            "evidence": {"type": "string", "description": "依据：工具回执摘要或知识条目 id"},
            "domain": {"type": "string", "description": "（可选）领域，如 导弹"},
            "scope": {"type": "string", "description": "（可选）适用范围，默认全平台"}},
            "required": ["kind", "value", "evidence"]}}},
    {"type": "function", "function": {
        "name": "recall_memory",
        "description": ("查长期记忆：历史沉淀的参数值、经验教训、同类任务台账。"
                        "用户说「用上次/之前/记忆里的参数」，或要复用历史成功经验时用。"
                        "返回带 status（published 已发布可信 / pending 待审）与置信度，"
                        "引用时说明来源；与知识库冲突时以知识库正文为准并提示用户。"),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "自然语言描述，如「弹身面网格 首层高度」"},
            "kind": {"type": "string", "enum": ["param", "experience", "ledger"],
                     "description": "只查某一类；不填则三类都查"},
            "domain": {"type": "string", "description": "（可选）领域，如 导弹"},
            "limit": {"type": "integer", "description": "每类返回条数，默认 6，最大 12"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "search_multimodal_kb",
        "description": ("多模态知识库检索（以文搜图 / 以图搜图）：检索历史 GridStar 几何缺陷截图、合格基准图或飞行器三维外形图。"
                        "可传 query 自然语言检索，或设 capture_gridstar=true 直接抓拍当前 GridStar 视口做视觉相似检索。"),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索描述，如『导弹尾翼根部破面孔洞』『空天飞机三角翼外形』"},
            "capture_gridstar": {"type": "boolean", "description": "是否抓拍当前 GridStar 窗口做以图搜图/图文混合检索，默认 false"},
            "asset_type": {"type": "string", "enum": ["defect", "normal", "model_geometry", "document"],
                           "description": "（可选）过滤资产类型"},
            "vehicle_category": {"type": "string", "description": "（可选）过滤飞行器类别：aircraft/missile/spaceplane/rocket/uav/helicopter"},
            "defect_type": {"type": "string", "description": "（可选）过滤缺陷类型，如 hole/badface/overlap/curvegap"},
            "top_k": {"type": "integer", "description": "返回条数，默认 5，最大 10"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "verify_gridstar_defect",
        "description": ("缺陷识别交叉验证：抓拍当前 GridStar 视口（或指定已入库样本 item_id），"
                        "在多模态知识库中检索相似历史案例并与检测结果对比验证准确率，识别疑似误报/错分/新缺陷并写入核验台账。"),
        "parameters": {"type": "object", "properties": {
            "predicted_label": {"type": "string", "description": "检测器报出的缺陷类别，如 hole / overlap / badface / normal"},
            "confidence": {"type": "number", "description": "检测器置信度（0~1），默认 0.75"},
            "capture_gridstar": {"type": "boolean", "description": "是否现场抓拍 GridStar 窗口，默认 true"},
            "item_id": {"type": "integer", "description": "（可选）使用已入库的多模态样本 item_id 替代现场抓拍"},
            "file_name": {"type": "string", "description": "（可选）关联数模文件名"},
            "vehicle_category": {"type": "string", "description": "（可选）飞行器类别"},
            "hint_text": {"type": "string", "description": "（可选）部位或视觉现象补充说明"}},
            "required": ["predicted_label"]}}},
    {"type": "function", "function": {
        "name": "classify_gridstar_model",
        "description": ("网格生成前飞行器模型识别：通过抓拍当前 GridStar 视口（或指定多模态样本 item_id）"
                        "用多模态向量模型识别当前三维几何是飞机(aircraft)、导弹(missile)、空天飞机(spaceplane)、"
                        "运载火箭(rocket)、无人机(uav)还是直升机(helicopter)，并自动推荐匹配的网格生成工作流 Skill 与参数预设。"),
        "parameters": {"type": "object", "properties": {
            "capture_gridstar": {"type": "boolean", "description": "是否现场抓拍当前 GridStar 窗口，默认 true"},
            "item_id": {"type": "integer", "description": "（可选）指定已入库样本 item_id 替代现场抓拍"},
            "hint_text": {"type": "string", "description": "（可选）文件名或几何特征提示"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "ask_user",
        "description": "向用户提问。需要用户确认或补充信息时调用，调用后本轮暂停等待回复。",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"},
                        "description": "2-6 个可选项"}}, "required": ["question"]}}},
]

# 总调度专属内部工具：委派子任务给注册表里的其他智能体。
# 只在 agent_def.is_dispatcher=1 时暴露，普通智能体看不到（防止越权互调）。
CALL_AGENT_TOOL = {"type": "function", "function": {
    "name": "call_agent",
    "description": ("把一个明确的子任务委派给专业智能体执行。它会带着自己挂载的工具与 Skill "
                    "独立完成任务并返回结论。agent_id 必须取自下方智能体目录。"
                    "若同一轮有多个互不依赖的子任务，可在同一轮并发发起多个 call_agent 自动并行执行。"),
    "parameters": {"type": "object", "properties": {
        "agent_id": {"type": "string", "description": "目标智能体 id，取自智能体目录"},
        "task": {"type": "string",
                 "description": "子任务描述：目标、输入（文件/对象/参数）、期望产出"},
        "parallel": {"type": "boolean",
                     "description": "是否允许与同轮其他 call_agent 并行执行，默认 true；存在强先后依赖时设为 false"}},
        "required": ["agent_id", "task"]}}}

_INTERNAL_NAMES = {t["function"]["name"] for t in INTERNAL_TOOLS} | {"call_agent"}


def is_internal_tool(name: str) -> bool:
    return name in _INTERNAL_NAMES


def _handle_internal(
    tc: dict,
    session: AgentSession | Any,
    agent: dict | None = None,
    knowledge_fetcher: Callable[..., tuple[str, dict]] | None = None,
) -> dict | None:
    """执行内部工具。返回给前端的事件，同时其 message 会注入下一轮。"""
    name, args = tc["name"], tc.get("args") or {}
    # L1：session=None（如离线单测/直接调用）时不崩，plan 类工具给出明确提示。
    planner = getattr(session, "planner", None) if session is not None else None

    if name in ("update_plan", "update_node_status") and planner is None:
        return {"type": "warning", "message": "当前无会话计划上下文，无法操作计划节点。"}

    if name == "update_plan":
        assert planner is not None
        msg = planner.create_plan(args.get("plan_id", ""), args.get("title", ""),
                                  args.get("phases") or [])
        return {"type": "plan_update", "message": msg,
                "plan": planner.plan.to_dict() if planner.plan else None}

    if name == "update_node_status":
        assert planner is not None
        items = args.get("nodes")
        if isinstance(items, list) and items:
            msgs, changed = [], 0
            for it in items[:40]:
                if not isinstance(it, dict):
                    continue
                nid = str(it.get("node_id") or "")
                st = str(it.get("status") or "")
                if not nid or not st:
                    continue
                before = planner.signature()
                m = planner.update_node(nid, st, str(it.get("note") or ""))
                msgs.append(m)
                if planner.signature() != before:
                    changed += 1
            msg = (f"批量更新 {len(msgs)} 个节点（{changed} 个状态实际变化）："
                   + "；".join(msgs[:12]))
            if len(msgs) > 12:
                msg += f"…（其余 {len(msgs) - 12} 条略）"
            return {"type": "plan_update", "message": msg, "batch": len(msgs),
                    "plan": planner.plan.to_dict() if planner.plan else None}
        nid = args.get("node_id", "")
        if not nid:
            return {"type": "plan_update",
                    "message": "Error: 需要 node_id + status，或用 nodes 数组批量提交",
                    "plan": planner.plan.to_dict() if planner.plan else None}
        msg = planner.update_node(nid, args.get("status", ""), args.get("note", ""))
        return {"type": "plan_update", "message": msg, "node_id": nid,
                "plan": planner.plan.to_dict() if planner.plan else None}

    if name == "read_skill":
        from .. import agent_registry
        raw_sid = (args.get("skill_id") or "").strip()
        s = capability.skill_body(raw_sid)
        if not s or (s.get("enabled") is not None and not s.get("enabled")):
            return {"type": "skill", "message": f"未找到或已停用 Skill：{raw_sid}", "skill_id": raw_sid}
        sid = s["skill_id"]
        skills_mode = agent_registry.effective_mode(agent, "skills")
        skills_wl = set((agent or {}).get("skills") or [])
        if agent and skills_mode == "mounted" and sid not in skills_wl and s.get("name") not in skills_wl:
            return {"type": "skill", "message": f"当前智能体未挂载 Skill：{sid}", "skill_id": sid}
        raw_body = _sanitize_skill_body(s.get("content") or s.get("description") or "")
        # P0-2：原 6000 字硬截断会把主流程 Skill 的「硬闸门 / 完成标准」整段切掉
        # （missile-cfd-meshing-workflow 正文 9880 字，截断点正好落在硬闸门中间）。
        # 上限提到 12000，并在超限时明确告知剩余内容去哪读。
        body = raw_body[:SKILL_BODY_MAX_CHARS]
        if len(raw_body) > SKILL_BODY_MAX_CHARS:
            body += (f"\n\n…（正文共 {len(raw_body)} 字符，已显示前 {SKILL_BODY_MAX_CHARS} 字；"
                     "其余内容请用 read_skill_resource 读取 resources/ 下的参考文件）")
        steps = s.get("steps") or []
        text = f"Skill「{s.get('name')}」（skill_id={sid}）正文：\n{body}"
        if steps:
            text += "\n步骤：" + " → ".join(str(x) for x in steps[:12])
        res = capability.skill_resources(sid)
        if res:
            text += ("\n可用资源文件（用 read_skill_resource 按需读取）：\n"
                     + "\n".join(f"- {r}" for r in res[:20]))
        return {"type": "skill", "skill_id": sid, "name": s.get("name"),
                "resources": res, "message": text}

    if name == "read_skill_resource":
        from .. import agent_registry, skill_pkg
        raw_sid, rel = (args.get("skill_id") or "").strip(), (args.get("path") or "").replace("\\", "/").strip()
        s = capability.skill_body(raw_sid)
        if not s or (s.get("enabled") is not None and not s.get("enabled")):
            return {"type": "skill", "message": f"未找到或已停用 Skill：{raw_sid}"}
        sid = s["skill_id"]
        skills_mode = agent_registry.effective_mode(agent, "skills")
        skills_wl = set((agent or {}).get("skills") or [])
        if agent and skills_mode == "mounted" and sid not in skills_wl and s.get("name") not in skills_wl:
            return {"type": "skill", "message": f"当前智能体未挂载 Skill：{sid}"}
        row = tool_repo.get_skill_source_path(sid)
        base_dir = skill_pkg.resolve_skill_dir(sid, s.get("name") or "", (row or {}).get("source_path") or "")
        if base_dir is None:
            return {"type": "skill", "message": f"Skill {sid} 无资源目录（非文件导入）"}
        if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
            return {"type": "skill", "message": f"非法资源路径：{rel}"}
        base = base_dir.resolve()
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return {"type": "skill", "message": "资源路径越出 Skill 目录，已拒绝"}
        if not target.is_file():
            return {"type": "skill", "message": f"资源不存在：{rel}"}
        try:
            content = target.read_text(encoding="utf-8", errors="replace")[:8000]
        except Exception as exc:
            return {"type": "skill", "message": f"读取失败：{exc}"}
        return {"type": "skill", "skill_id": sid, "path": rel,
                "message": f"资源 {rel} 内容：\n{content}"}

    if name == "query_knowledge":
        from .. import agent_registry
        kmode, klibs = agent_registry.knowledge_scope(agent)
        if kmode == "off":
            return {"type": "knowledge", "groups": {},
                    "message": (f"智能体「{(agent or {}).get('name', '')}」已关闭知识检索（rag_mode=off），"
                                "当前不检索知识库。如需开启请在智能体配置中修改 rag_mode。")}
        if kmode == "mounted" and not klibs:
            return {"type": "knowledge", "groups": {},
                    "message": (f"智能体「{(agent or {}).get('name', '')}」未挂载任何知识库，"
                                "无法检索知识库。请在「工具与服务 → 智能体」为其挂载知识库或切换为全平台知识库。")}
        q = str(args.get("query") or "").strip()
        extra_dims = [str(args.get(k) or "").strip() for k in ("domain", "part", "stage")]
        extra_dims = [x for x in extra_dims if x and x not in q]
        if extra_dims:
            q = (q + " " + " ".join(extra_dims)).strip()
        lib = str(args.get("library") or "").strip()
        if lib and kmode == "mounted":
            from ..knowledge import catalog
            lid = catalog.resolve_library(lib)
            allow = list(klibs or [])
            if not lid or lid not in allow:
                return {"type": "knowledge", "groups": {},
                        "message": (f"当前智能体仅允许检索已挂载的知识库（{'、'.join(allow)}），"
                                    f"无权检索「{lib}」。请留空 library 或从允许范围内选择。")}
        try:
            top_k = max(1, min(12, int(args.get("top_k") or 5)))
        except (TypeError, ValueError):
            top_k = 5
        if not q and not lib:
            return {"type": "knowledge", "groups": {},
                    "message": "Error: query 不能为空——用自然语言描述要查的问题。"}
        text, groups = _knowledge_cached(
            q or lib, limit=top_k, agent=agent, library=lib,
            session=session, fetcher=knowledge_fetcher, explicit=True,
        )
        if not groups:
            return {"type": "knowledge", "groups": {},
                    "message": (f"知识库暂无「{q or lib}」相关沉淀。可换措辞重试，"
                                "或去掉 library 做全库检索。"
                                "这只说明平台没有这条沉淀，**不是让你拒答**："
                                "概念/原理类问题可用自身知识回答，并注明「通用知识，非平台依据」；"
                                "但本平台的具体数值仍**不要编造**，查不到就 ask_user 确认。")}
        ids = [f"{e['entry_id']}（{e.get('title', '')}）"
               for k in ("param", "gate", "method", "experience", "reference")
               for e in (groups.get(k) or [])[:4] if e.get("entry_id")]
        cids = [str(c.get("chunk_id")) for c in (groups.get("chunk") or [])]
        tip = ""
        if ids:
            tip += "\n\n需要完整内容用 read_knowledge_entry：" + "、".join(ids[:6])
        if cids:
            tip += "\n需要原文上下文用 read_knowledge_chunk，chunk_id：" + "、".join(cids[:8])
        return {"type": "knowledge", "message": text + tip, "libs": _group_libs(groups),
                "groups": {k: len(v) for k, v in groups.items()}}

    if name == "read_knowledge_entry":
        from ...repo import knowledge_repo
        from .. import agent_registry
        kmode, klibs = agent_registry.knowledge_scope(agent)
        if kmode == "off" or (kmode == "mounted" and not klibs):
            return {"type": "knowledge", "groups": {},
                    "message": "当前智能体无权读取知识库条目（未挂载知识库或已关闭检索）。"}
        eid = str(args.get("entry_id") or "").strip()
        e = knowledge_repo.get_entry(eid) if eid else None
        if not e:
            return {"type": "knowledge", "groups": {},
                    "message": f"Error: 找不到知识条目 {eid}（id 取自 query_knowledge 回执）"}
        if kmode == "mounted" and e.get("library_id") not in set(klibs or []):
            return {"type": "knowledge", "groups": {},
                    "message": f"当前智能体未挂载知识库 {e.get('library_id', '')}，无权读取条目 {eid}。"}
        body = (e.get("summary") or e.get("content") or "").strip()
        head = (f"条目「{e.get('title', '')}」（entry_id={eid}，"
                f"库 {e.get('library_id', '')}，领域 {e.get('domain') or '未标注'}）")
        meta = "；".join(f"{k}={e[k]}" for k in ("part", "model", "source") if e.get(k))
        out = head + (f"\n{meta}" if meta else "") + "\n\n" + (body or "（该条目没有正文）")
        try:
            cids: list[str] = []
            fid = (e.get("file_id") or "").strip()
            if fid and not fid.startswith("ef-"):
                cids = [str(c["chunk_id"]) for c in knowledge_repo.chunk_ids_of_file(fid, 6)]
            if not cids and (e.get("source") or "").startswith("上传文件："):
                fname = (e.get("source") or "")[len("上传文件："):].strip()
                frec = knowledge_repo.find_file_by_name(e.get("library_id", ""), fname)
                if frec:
                    cids = [str(c["chunk_id"]) for c in knowledge_repo.chunk_ids_of_file(frec["file_id"], 6)]
            if not cids:
                files = knowledge_repo.files_matching_title(e.get("library_id", ""), e.get("title", ""))
                for f in files:
                    cids += [str(c["chunk_id"]) for c in
                             knowledge_repo.chunk_ids_of_file(f["file_id"], 4)]
            if cids:
                out += ("\n\n该条目来自上传文档，完整原文可用 read_knowledge_chunk 读，"
                        "chunk_id：" + "、".join(cids[:8]))
        except Exception:
            pass
        return {"type": "knowledge", "message": out[:8000], "entry_id": eid, "groups": {}}

    if name == "read_knowledge_chunk":
        from ...repo import knowledge_repo
        from .. import agent_registry
        kmode, klibs = agent_registry.knowledge_scope(agent)
        if kmode == "off" or (kmode == "mounted" and not klibs):
            return {"type": "knowledge", "groups": {},
                    "message": "当前智能体无权读取知识库原文（未挂载知识库或已关闭检索）。"}
        raw_cid = args.get("chunk_id")
        try:
            cid = int(raw_cid) if raw_cid is not None else 0
        except (TypeError, ValueError):
            cid = 0
        if cid <= 0:
            return {"type": "knowledge", "groups": {},
                    "message": "Error: chunk_id 必须是正整数（取自 query_knowledge 回执）"}
        try:
            window = max(0, min(5, int(args.get("window") or 2)))
        except (TypeError, ValueError):
            window = 2
        rows = knowledge_repo.chunk_with_neighbors(cid, window)
        if not rows:
            return {"type": "knowledge", "groups": {},
                    "message": f"Error: 找不到原文段 chunk_id={cid}"}
        if kmode == "mounted":
            allow_set = set(klibs or [])
            if any((r.get("library_id") or "") not in allow_set for r in rows):
                return {"type": "knowledge", "groups": {},
                        "message": f"当前智能体未挂载该原文所属知识库，无权读取 chunk_id={cid}。"}
        from ..knowledge import catalog
        names = catalog.library_names_map()
        segs = []
        for r in rows:
            mark = "←当前段" if r["chunk_id"] == cid else ""
            lid = r.get("library_id") or ""
            lib = names.get(lid, lid)
            segs.append(f"[chunk_id={r['chunk_id']} {lib}]{mark}\n{(r.get('text') or '').strip()}")
        return {"type": "knowledge", "chunk_id": cid, "groups": {},
                "message": ("知识库原文（含上下文）：\n\n" + "\n\n".join(segs))[:8000]}

    if name == "propose_memory":
        from ...core.db import uid as _uid
        from ...repo import memory_repo as _mrepo
        from .. import approvals as _approvals
        kind = str(args.get("kind") or "param")
        if kind not in ("param", "experience", "ledger"):
            return {"type": "memory", "message": f"不支持的记忆类型：{kind}"}
        value = str(args.get("value") or "").strip()
        evidence = str(args.get("evidence") or "").strip()
        if not value or not evidence:
            return {"type": "memory", "message": "propose_memory 需要非空 value 与 evidence（依据）"}
        key = str(args.get("key") or "").strip() or value[:20]
        scope_val = str(args.get("scope") or "全平台")[:100]
        dom_val = str(args.get("domain") or "")[:50]
        submitter_name = (agent or {}).get("name") or "OrchestratorAgent"
        try:
            if kind == "param":
                pid = _uid("mp-")
                _mrepo.add_param(
                    pid, key=key, value=value[:400], scope=scope_val,
                    source_task=evidence[:200], confidence=0.85,
                    domain=dom_val, model="", part="",
                    owner=submitter_name, team="", project="",
                )
                _approvals.create_pending(
                    "memory", title=f"[Agent沉淀] 参数：{key}"[:120],
                    summary=f"{key} = {value[:400]}\n依据：{evidence[:300]}"[:900],
                    tags=["agent", "param"], source=evidence[:200] or "智能体主动沉淀",
                    scope=scope_val, submitter=submitter_name, rule="agent_propose",
                    domain=dom_val, type_="param", target=pid,
                )
            else:
                _approvals.create_pending(
                    "memory", title=f"[Agent沉淀] {key}"[:120],
                    summary=f"{value[:500]}\n依据：{evidence[:300]}"[:900],
                    tags=["agent", kind], source=evidence[:200] or "智能体主动沉淀",
                    scope=scope_val, submitter=submitter_name, rule="agent_propose",
                    domain=dom_val, type_="experience", target="memory",
                )
            return {"type": "memory", "message":
                    f"已提交待审记忆（{kind}）：{key}。人工批准后进入已发布长期记忆。"}
        except Exception as exc:
            return {"type": "memory", "message": f"记忆提交失败：{exc}"}

    if name in ("write_note", "read_note"):
        from ...repo import agent_repo as _ar
        from ..chat_memory import root_session_id as _root_sid
        sid = getattr(session, "id", "") or ""
        rsid = _root_sid(sid) or sid
        key = str(args.get("key") or "").strip()[:100]
        if name == "write_note":
            value = str(args.get("value") or "")[:4000]
            if not key or not value:
                return {"type": "note", "message": "write_note 需要非空 key 与 value"}
            _ar.put_note(rsid, key, value)
            return {"type": "note", "key": key,
                    "message": f"已保存到会话共享草稿纸[{key}]（{len(value)} 字），父子智能体均可用 read_note 取回。"}
        if key:
            val = _ar.get_note(rsid, key)
            if val is None and rsid != sid:
                val = _ar.get_note(sid, key)
            return {"type": "note", "key": key,
                    "message": (f"草稿纸[{key}]：\n{val}" if val is not None
                                else f"草稿纸中没有 key=「{key}」")}
        notes = _ar.list_notes(rsid)
        if not notes and rsid != sid:
            notes = _ar.list_notes(sid)
        if not notes:
            return {"type": "note", "message": "本会话共享草稿纸为空"}
        text = "\n".join(
            f"- {n['key']}（{len(n.get('value') or '')} 字）：{(n.get('value') or '').strip().replace(chr(10), ' ')[:80]}"
            for n in notes
        )
        return {"type": "note", "message": "本会话共享草稿纸键与预览：\n" + text}

    if name == "recall_memory":
        from .. import memory_recall
        from ..chat_memory import infer_session_domain
        if agent and not int(agent.get("memory_enabled", 1)):
            return {"type": "knowledge", "source": "memory", "groups": {},
                    "message": (f"智能体「{agent.get('name', '')}」已关闭长期记忆，"
                                "不召回历史参数。请改用 query_knowledge 查知识库，"
                                "或让用户在智能体配置里开启记忆。")}
        q = str(args.get("query") or "").strip()
        kind = str(args.get("kind") or "").strip()
        sid = getattr(session, "id", "") or ""
        domain = (str(args.get("domain") or "").strip()
                  or (agent or {}).get("domain", "")
                  or infer_session_domain(sid, q))
        try:
            limit = max(1, min(12, int(args.get("limit") or 6)))
        except (TypeError, ValueError):
            limit = 6
        res = memory_recall.recall(q, domain=domain, kind=kind, limit=limit)
        text = memory_recall.render_recall(res)
        counts = {k: len(v) for k, v in res.items() if v}
        if not text:
            return {"type": "knowledge", "source": "memory", "groups": {},
                    "message": (f"长期记忆里没有「{q or kind or domain}」相关沉淀。"
                                "可换措辞重试，或改用 query_knowledge 查知识库；不要编造历史参数。"
                                "两处都查不到时，概念性问题仍可用自身知识回答并注明非平台依据，"
                                "具体数值请让用户确认，不要直接回「不知道」。")}
        return {"type": "knowledge", "source": "memory", "message": text, "groups": counts}

    if name == "search_multimodal_kb":
        from .. import agent_registry
        from ..knowledge import multimodal as _mm
        kmode, klibs = agent_registry.knowledge_scope(agent)
        if kmode == "off":
            return {"type": "knowledge", "groups": {}, "message": "当前智能体已关闭知识库检索。"}
        q = str(args.get("query") or "").strip()
        do_cap = bool(args.get("capture_gridstar"))
        top_k = max(1, min(10, int(args.get("top_k") or 5)))
        filters: dict = {
            "asset_type": str(args.get("asset_type") or "").strip(),
            "vehicle_category": str(args.get("vehicle_category") or "").strip(),
            "defect_type": str(args.get("defect_type") or "").strip(),
        }
        if kmode == "mounted":
            if not klibs:
                return {"type": "knowledge", "groups": {}, "message": "当前智能体未挂载任何知识库。"}
            filters["library_id"] = list(klibs)
        raw_img: bytes | None = None
        if do_cap:
            cap = _mm.capture_gridstar_screenshot()
            if not cap.get("ok"):
                if not q:
                    return {"type": "knowledge", "groups": {},
                            "message": f"抓拍 GridStar 窗口失败：{cap.get('error')}；可改传 query 做以文搜图。"}
            else:
                raw_img = cap["bytes"]
        if raw_img and q:
            res = _mm.hybrid_search(raw_img, q, top_k=top_k, filters=filters)
        elif raw_img:
            res = _mm.search_by_image(raw_img, top_k=top_k, filters=filters)
        elif q:
            res = _mm.search_by_text(q, top_k=top_k, filters=filters)
        else:
            return {"type": "knowledge", "groups": {},
                    "message": "Error: search_multimodal_kb 需要提供 query 或设 capture_gridstar=true。"}
        hits = res.get("hits") or []
        if not hits:
            return {"type": "knowledge", "groups": {},
                    "message": "多模态知识库暂无匹配图像样本。"}
        lines = [f"多模态知识库命中 {len(hits)} 条视觉样本（模式={res.get('mode')}，模型={res.get('embed_model')}）："]
        for h in hits:
            it = h.get("item") or {}
            lines.append(
                f"- [item_id={it.get('item_id')}] 相似度={h.get('score'):.3f}｜{it.get('title','')}｜"
                f"类型={it.get('asset_type','')}｜机型={it.get('vehicle_category') or '-'}｜"
                f"缺陷={it.get('defect_type') or '-'}｜说明={(it.get('description') or '')[:120]}"
            )
        return {"type": "knowledge", "source": "multimodal",
                "groups": {"multimodal": len(hits)}, "message": "\n".join(lines)}

    if name == "verify_gridstar_defect":
        from ..knowledge import multimodal as _mm
        pred = str(args.get("predicted_label") or "").strip()
        if not pred:
            return {"type": "knowledge", "groups": {}, "message": "Error: predicted_label 不能为空。"}
        raw_conf = args.get("confidence")
        conf = float(raw_conf) if raw_conf is not None else 0.75
        raw_img = None
        if args.get("item_id"):
            try:
                p, _, _ = _mm.raw_image_file(int(args["item_id"]))
                raw_img = p.read_bytes()
            except Exception as exc:
                return {"type": "knowledge", "groups": {}, "message": f"读取样本 item_id 失败：{exc}"}
        elif args.get("capture_gridstar", True):
            cap = _mm.capture_gridstar_screenshot()
            if not cap.get("ok"):
                return {"type": "knowledge", "groups": {},
                        "message": f"抓拍 GridStar 窗口失败：{cap.get('error')}"}
            raw_img = cap["bytes"]
        if not raw_img:
            return {"type": "knowledge", "groups": {}, "message": "未获取到待核验截图。"}
        vr = _mm.verify_defect(
            raw_img,
            predicted_label=pred,
            detector_confidence=conf,
            file_name=str(args.get("file_name") or "gridstar_capture.png"),
            vehicle_category=str(args.get("vehicle_category") or ""),
            hint_text=str(args.get("hint_text") or ""),
            created_by=(agent or {}).get("name") or "Agent",
        )
        msg = (
            f"缺陷多模态交叉验证结果（record_id={vr['record_id']}）：\n"
            f"- 判定状态：{vr['status']}（一致性={'一致' if vr['is_consistent'] else '不一致'}，"
            f"需人工复核={'是' if vr['needs_human_review'] else '否'}）\n"
            f"- 检测器：{vr['predicted_label']}（置信度 {vr['detector_confidence']:.3f}） vs "
            f"知识库共识：{vr['kb_consensus_label'] or '无'}（共识度 {vr['kb_consensus_score']:.3f}，"
            f"最高相似度 {vr['top_similarity']:.3f}）\n"
            f"- 结论说明：{vr['reason']}"
        )
        return {"type": "knowledge", "source": "multimodal_verify",
                "groups": {"multimodal_verify": 1}, "message": msg}

    if name == "classify_gridstar_model":
        from ..knowledge import multimodal as _mm
        raw_img = None
        if args.get("item_id"):
            try:
                p, _, _ = _mm.raw_image_file(int(args["item_id"]))
                raw_img = p.read_bytes()
            except Exception as exc:
                return {"type": "knowledge", "groups": {}, "message": f"读取样本 item_id 失败：{exc}"}
        elif args.get("capture_gridstar", True):
            cap = _mm.capture_gridstar_screenshot()
            if not cap.get("ok"):
                return {"type": "knowledge", "groups": {},
                        "message": f"抓拍 GridStar 窗口失败：{cap.get('error')}"}
            raw_img = cap["bytes"]
        if not raw_img:
            return {"type": "knowledge", "groups": {}, "message": "未获取到 GridStar 视口截图。"}
        cr = _mm.classify_model([raw_img], hint_text=str(args.get("hint_text") or ""))
        msg = (
            f"GridStar 三维模型多模态识别结果：\n"
            f"- 识别机型：{cr['label_zh']}（{cr['predicted_category']}），置信度 {cr['confidence']:.3f}，"
            f"Top1-Top2 裕度 {cr['margin']:.3f}（需人工确认={'是' if cr['needs_confirmation'] else '否'}）\n"
            f"- 推荐工作流 Skill：`{cr['recommended_skill']}`（可立即调用 read_skill 读取完整步骤）\n"
            f"- 推荐网格预设：`{cr['recommended_mesh_preset']}`"
        )
        return {"type": "knowledge", "source": "multimodal_classify",
                "groups": {"multimodal_classify": 1}, "message": msg}

    return None
