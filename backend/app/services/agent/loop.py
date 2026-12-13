"""智能体主循环：LLM 工具调用 → 执行 → 反思 → 再决策。

移植自 DeepAgent/deep_agent/agent.py（1237 行），保留其全部关键工程设计，
按平台实际情况做了三处替换与两处修复：

替换
----
1. 工具来源：GetToolGroups 分组机制 → capability.discover() 实时查库。
   平台新增/删除工具后下一轮立即生效，不需要 enable_tool_group。
2. 知识来源：原本空置的 knowledge 通道 → facets.resolve_for() 四组结构化知识。
3. Skill 读取：磁盘 SkillRegistry → 平台 skill 表（capability.skill_body）。

修复
----
4. checkpoint 真正接线：原实现创建了管理器却从未 save()，这里在阶段完成时落盘。
5. max_reflection_rounds / auto_correct 从配置真正生效（原为硬编码常量）。

保留的关键设计（不要改动）
--------------------------
- 注入与 history 严格分离，每轮注入不累积，避免上下文膨胀。
- 外部工具用 role=tool 回填；内部工具结果用 role=user 注入，不伪造 tool 消息。
- 未执行的调用补占位 tool 结果，防止 role 序列断裂被 OpenAI 拒绝。
- 计划未完成时 auto_continue 强制续跑，防止模型早停。
- 轮次 + 时间双重预算，超限做一次无工具收尾总结而非硬截断。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import AsyncIterator

from ...core.db import uid
from ...repo import tool_repo
from .. import capability
from .llm_stream import stream_chat
from .planner import STATUS_PENDING, STATUS_IN_PROGRESS
from .reflection import ReflectionLoop, ReflectionVerdict
from .context import render_knowledge
from .tool_exec import ToolExecutor, split_into_batches, to_openai_schema
from .session import AgentSession, MAX_TOOL_CONTENT
from . import checkpoint

logger = logging.getLogger(__name__)

# v3.49：原 24 轮 / 240s（4 分钟）对网格/脏几何等多工具长任务过紧，任务尚未完成
# 就撞顶被强制收尾（用户看到「预算/轮次已用尽」提前断开）。提高到 120 轮 / 1800s（30 分钟）
# 作为安全上限——正常任务经「无工具且计划完成」路径自然收尾，远早于触顶；上限仅防失控。
MAX_TURNS = 120
MAX_AUTO_CONTINUE = 6
DEFAULT_BUDGET_SECONDS = 1800.0
MAX_LLM_RETRIES = 3

_HARD_FAILURES = (ReflectionVerdict.TOOL_ERROR, ReflectionVerdict.NEEDS_RETRY,
                  ReflectionVerdict.BLOCKED, ReflectionVerdict.NEEDS_USER)


# ---------------------------------------------------------------- 内部工具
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
                    "status": {"type": "string",
                               "enum": ["pending", "in_progress", "done", "failed", "skipped"],
                               "description": "可选。已完成的阶段可直接标 done；只允许前进，不会把已完成改回待开始"},
                    "children": {"type": "array", "description": "该阶段的步骤", "items": {
                        "type": "object", "properties": {
                            "id": {"type": "string"}, "title": {"type": "string"},
                            "note": {"type": "string"},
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
        "description": ("按名加载工具的调用 schema。能力清单的「全量清单」里的工具都真实存在，"
                        "但本轮只加载了其中一部分的 schema；需要的工具若不在「已加载」列表里，"
                        "先用本工具加载，下一轮即可直接调用。**不要因为工具未加载就声称缺少工具。**"),
        "parameters": {"type": "object", "properties": {
            "names": {"type": "array", "items": {"type": "string"},
                      "description": "工具名列表，取自能力清单的全量清单（精确名）"}},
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
                    "独立完成任务并返回结论。agent_id 必须取自下方智能体目录。"),
    "parameters": {"type": "object", "properties": {
        "agent_id": {"type": "string", "description": "目标智能体 id，取自智能体目录"},
        "task": {"type": "string",
                 "description": "子任务描述：目标、输入（文件/对象/参数）、期望产出"}},
        "required": ["agent_id", "task"]}}}

_INTERNAL_NAMES = {t["function"]["name"] for t in INTERNAL_TOOLS} | {"call_agent"}

# 智能体互调的硬预算：子智能体轮次/时长上限 + 全局调用深度上限（防递归失控）。
SUB_AGENT_MAX_TURNS = 12
SUB_AGENT_MAX_SECONDS = 120.0
MAX_CALL_DEPTH = 3


def is_internal_tool(name: str) -> bool:
    return name in _INTERNAL_NAMES


async def _run_sub_agent(target: dict, task: str, parent_sid: str,
                         executor: ToolExecutor, depth: int,
                         call_id: str = "", on_event=None):
    """执行一次 call_agent：子智能体独立会话跑完整循环，返回结论文本。

    - 子会话独立落库（parent 会话 id + 目标 id 派生），审计可按会话回放；
    - 子智能体不能再委派（call_agent 仅顶层暴露），叠加深度上限双保险；
    - 复用父执行器的 sandbox 与路由，但反思计数独立，失败不污染父级熔断。

    v3.28：新增 `on_event` 回调，把子循环内部事件**原样交给父级转发**。
    改动前这里只留 text_chunk/error/done，其余事件（tool_call/tool_result/
    knowledge/skill/reflection…）在循环体内被丢弃，父级 SSE 只收到
    agent_call/agent_result 两帧 → 前端管道里子智能体是个空壳节点，
    用户看不到它内部跑了哪些工具。回调不传时行为与改动前完全一致（解耦）。
    """
    from .session import AgentSession
    from .reflection import ReflectionLoop

    sub_sid = f"{parent_sid}--{target['agent_id']}"
    sub_session = AgentSession.load_or_create(sub_sid, title=task[:30], max_depth=2)
    sub_refl = ReflectionLoop(enabled=True, max_rounds=3, auto_correct=True)
    sub_executor = ToolExecutor(sub_refl, parallel_enabled=executor.parallel_enabled,
                                session_id=sub_sid, sandbox=executor.sandbox)
    texts: list[str] = []
    error_msg = ""
    turns = 0
    sub_elapsed = 0
    async for ev in run_agent_loop(
        task, sub_session, sub_executor, sub_refl,
        agent=target,          # 子智能体人设 + 挂载裁剪 + 绑定模型（loop 内解析）
        allow_dispatch=False,  # 子级不再暴露 call_agent
        call_depth=depth + 1,
        max_turns=SUB_AGENT_MAX_TURNS, max_seconds=SUB_AGENT_MAX_SECONDS,
        parent_sid=parent_sid,
    ):
        et = ev.get("type")
        if et == "text_chunk":
            texts.append(ev.get("delta", ""))
        elif et == "error":
            error_msg = ev.get("message", "")
        elif et == "done":
            turns = ev.get("turns", 0)
            sub_elapsed = ev.get("elapsed_ms", 0)
        # 子过程转发：正文片段也转发（包成 sub_event 后只进子泳道，不会混入父级正文气泡），
        # 让子智能体的答复实时可见，回应「子智能体不回复、像在静默执行」。
        # reasoning_chunk（内部思考）与 done 不转发：done 由父级自己发，转发会让前端提前收管道。
        if on_event is not None and et not in ("reasoning_chunk", "done"):
            try:
                await on_event(ev)
            except Exception:      # 转发失败绝不能打断子循环本身
                logger.debug("子事件转发失败（忽略）", exc_info=True)
    sub_session.persist()
    answer = "".join(texts).strip()
    return {"agent_id": target["agent_id"], "name": target["name"],
            "answer": answer or error_msg or "（子智能体未返回文本结论）",
            "ok": not error_msg, "turns": turns, "session_id": sub_sid,
            "elapsed_ms": sub_elapsed}


def _continue_prompt(planner, done: int, total: int, count: int, limit: int) -> str:
    """计划未完成时的强制续跑提示。"""
    return "\n".join([
        "<auto_continue>",
        f"## 任务尚未完成：{done}/{total}（剩余 {total - done} 步）",
        f"这是第 {count}/{limit} 次自动继续。**必须继续执行直到全部节点完成。**",
        "请立即：1) 看下方计划找到待开始/进行中的节点；2) 调工具执行下一步；"
        "3) 用 update_node_status 更新**本轮真正发生变化**的节点"
        "（多个节点用 nodes 数组一次批量提交，已标过的不要重标）；"
        "4) 全部完成后才能停止。",
        planner.render_plan_snapshot() if planner else "",
        "</auto_continue>",
    ])


def _diagnostic_prompt(failures: list[dict]) -> str:
    """失败后的排查引导（平台版：指向只读查询工具而非 DeepAgent 的终端工具）。"""
    if not failures:
        return ""
    lines = ["<diagnostic_guide>",
             "## 上一步有工具失败，请先排查再重试：",
             "1. 用只读工具（Get/Query/List/Check）确认工程状态与对象 ID 是否有效；",
             "2. 用 query_knowledge 查该缺陷的处理方法与参数基线；",
             "3. 必要时 read_skill 读对应流程 Skill；",
             "4. **修改参数后**再重试，不要原样重复。", "", "本次失败摘要："]
    for f in failures:
        lines.append(f"- **{f.get('name', '?')}**：{f.get('error', '')[:200]}")
        lines.extend(f"  - {s}" for s in (f.get("suggestions") or [])[:3])
    lines.append("</diagnostic_guide>")
    return "\n".join(lines)


def _detect_scene(text: str) -> dict:
    """场景识别转调平台唯一权威实现 services/scene.py。

    原实现在此处自建词表，只认「导弹」不认「弹身/弹翼」，与 chat.py 静默漂移，
    导致同一问题两条路线取到的知识不同。现统一为一份词表，杜绝再次分叉。
    """
    from ..scene import detect_scene
    return detect_scene(text)


def _group_libs(groups: dict) -> list[str]:
    """命中来源库名（去重排序），供前端知识节点显示「路由到了哪个库」。"""
    ids: set[str] = {str(c["library_id"]) for c in (groups.get("chunk") or [])
                     if c.get("library_id")}
    for k in ("param", "gate", "method", "experience", "reference"):
        for e in (groups.get(k) or []):
            if e.get("library_id"):
                ids.add(str(e["library_id"]))
    if not ids:
        return []
    try:
        from ..knowledge import catalog
        names = catalog.library_names_map()
    except Exception:
        names = {}
    return [names.get(x, x) for x in sorted(ids)]


def _relevant_chunks(text: str, chunks: list[dict]) -> list[dict]:
    """丢掉与问题无词项重叠的正文段。

    中文 2-gram 的 OR 匹配面很宽，「今天天气怎么样」也能蹭到网格文档（实测）。
    要求至少命中一个强判别项（≥3 字）或 3 个以上 2-gram，否则视为噪声。
    向量通道命中的段（带 vector_score）豁免——语义相似可能不含原词。
    """
    try:
        from ..knowledge.retrieve import _terms
        terms = _terms(text or "")
    except Exception:
        return chunks
    strong = [t.lower() for t in terms if len(t) >= 3]
    weak = [t.lower() for t in terms if len(t) == 2]
    if not strong and not weak:
        return chunks
    out = []
    for c in chunks:
        if c.get("vector_score"):
            out.append(c)
            continue
        blob = (c.get("text") or "").lower()
        if any(t in blob for t in strong) or sum(1 for t in weak if t in blob) >= 3:
            out.append(c)
    return out


def _knowledge_for(text: str, limit: int = 3, agent: dict | None = None,
                   library: str = "") -> tuple[str, dict]:
    """双通道知识检索（v3.50）：条目摘要 + 知识库原文。

    为什么必须双通道（实测）：14 个库里 **10 个 chunk=0**，只有种子条目没有
    正文（它们的 vectors 列是入库时填的假数字）。只走 hybrid 会一无所获；
    只走 facets 又拿不到上传文档的原文。所以两条都查、合并注入。

    为什么去掉 domain 硬关卡：原实现 `if not scene.get("domain"): return ""`
    让 gate 的 fts_probe 分支完全失效——「面网格质量怎么样」这类没有领域词的
    专业问题直接返回空。现在只要有实质内容就查，选库交给路由。

    选库优先级：显式 library 参数 > 智能体配置 > 库目录按内容路由 > 场景领域 > 全库。
    命中不足自动扩全库，避免路由选错导致漏检。

    返回的 groups 里额外带 "chunk" 键（正文段列表），保持「组名→列表」形状，
    前端与 checkpoint 的 {k: len(v)} 统计口径一行不用改。
    """
    try:
        from ..knowledge import facets, gate, retrieve, catalog
        decision = gate.decide(text, agent)
        if decision["action"] == "skip" and not library:
            return "", {}
        scene = decision.get("scene") or {}
        top_k = max(limit, int(decision.get("top_k") or 4))

        # ---- 选库 ----
        scope: list[str] | None = None
        route_reason = "全库"
        if library:
            lid = catalog.resolve_library(library)
            if lid:
                scope, route_reason = [lid], f"指定库 {lid}"
        if not scope:
            cfg = (agent or {}).get("knowledge_libs") or []
            if cfg:
                scope, route_reason = list(cfg), "智能体配置"
        if not scope:
            routed = catalog.route(text)
            if routed:
                scope, route_reason = routed, "库目录路由"
            elif decision.get("scope"):
                scope, route_reason = decision["scope"], "场景领域"
        logger.debug("知识选库：%s → %s", route_reason, scope or "全库")

        groups: dict = {}
        # ---- 通道 A：facets 条目（覆盖 chunk=0 的种子库）----
        # 不再要求必须有 domain：resolve_for 现在按 query 相关性打分并剔除零分项，
        # 没有领域词也能只取真正相关的条目。
        try:
            res = facets.resolve_for(domain=scene.get("domain", ""),
                                     part=scene.get("part", ""),
                                     stage=scene.get("stage", ""), limit=limit,
                                     query_text=text, library_ids=scope)
            groups = dict(res.get("groups") or {})
        except Exception as exc:
            logger.debug("条目通道降级：%s", exc)

        # ---- 通道 B：hybrid 正文 ----
        chunks: list[dict] = []
        try:
            res = retrieve.hybrid(text, library_ids=scope, top_k=top_k)
            items, _ = gate.filter_items(res.get("items") or [], decision["action"])
            chunks = list(items)
            if len(chunks) < 2 and scope:
                res2 = retrieve.hybrid(text, None, top_k=top_k)
                more, _ = gate.filter_items(res2.get("items") or [], decision["action"])
                seen = {c.get("chunk_id") for c in chunks}
                chunks += [c for c in more if c.get("chunk_id") not in seen]
        except Exception as exc:
            logger.debug("正文通道降级：%s", exc)

        chunks = _relevant_chunks(text, chunks)[:top_k]
        if chunks:
            groups["chunk"] = chunks
        if not groups:
            return "", {}
        names = catalog.library_names_map()
        return render_knowledge(groups, chunks, names), groups
    except Exception as exc:
        logger.warning("知识检索失败：%s", exc)
        return "", {}


def _knowledge_cached(text: str, limit: int = 3, agent: dict | None = None,
                      library: str = "", session=None) -> tuple[str, dict]:
    """带会话级缓存的知识检索。

    同一会话里同一问题会被反复查（模型多次调 query_knowledge、子智能体继承
    父会话），每次都打 FTS + 向量既慢又浪费。key 含归一化问题、选中库、
    limit 与智能体配置的库，避免不同口径互相污染。
    """
    if session is None:
        return _knowledge_for(text, limit=limit, agent=agent, library=library)
    key = "|".join([
        " ".join((text or "").split()).lower(), library or "", str(limit),
        ",".join((agent or {}).get("knowledge_libs") or []),
    ])
    hit = session.kb_cache.get(key)
    if hit is not None:
        return hit
    res = _knowledge_for(text, limit=limit, agent=agent, library=library)
    if len(session.kb_cache) < 64:      # 上限防长会话内存膨胀
        session.kb_cache[key] = res
    return res


def _pick_remote(remote: list[dict], limit: int, must: set[str]) -> list[dict]:
    """按相关性取前 limit 个，但 must（load_tools 申请过的）强制保留。

    每轮都按当前问句重排，上一轮能调的工具这一轮可能掉出前 N 名。
    模型显式申请过的工具必须常驻，否则它会再次报「工具不可用」。
    """
    if not must:
        return remote[:limit]

    def _n(t: dict) -> str:
        return (t.get("remote_name") or t.get("tool_id") or "").lower()

    forced = [t for t in remote if _n(t) in must]
    rest = [t for t in remote if _n(t) not in must]
    return (forced + rest)[:max(limit, len(forced))]


async def run_agent_loop(
    user_message: str,
    session: AgentSession,
    executor: ToolExecutor,
    reflection: ReflectionLoop,
    *,
    model: str = "",
    base_url: str = "",
    api_key: str = "",
    max_turns: int = MAX_TURNS,
    max_seconds: float = DEFAULT_BUDGET_SECONDS,
    max_depth: int = 3,
    # v3.50：16 → 48。144 个远程工具全量 schema 约 25k token，每轮全塞太贵；
    # 48 个（中位 469 字符）约 7k token，配合「全量列名 + load_tools 按需加载」
    # 既覆盖单轮流程所需，又不让模型误判工具不存在。
    top_tools: int = 48,
    model_id: str = "",
    agent: dict | None = None,
    allow_dispatch: bool | None = None,
    call_depth: int = 0,
    parent_sid: str = "",
) -> AsyncIterator[dict]:
    """智能体主循环。以 SSE 事件流形式 yield 结果。

    Args:
        model_id: 平台模型配置中心的模型 id（llm_model 表），空=默认模型。
                  与显式 model/base_url/api_key 三参互斥：三参齐全时不查库。
        agent:    agent_def 行（agent_registry.get_agent 的结构）。
                  提供人设提示词 + 按挂载裁剪能力范围。
        allow_dispatch: 是否暴露 call_agent。None=自动（agent.is_dispatcher 决定）。
        call_depth: 当前互调深度（0=用户直接发起），配合 MAX_CALL_DEPTH 防递归。

    Yields 事件类型：
        text_chunk / reasoning_chunk / tool_call / tool_result /
        plan_update / reflection / ask_user / warning / error / done /
        agent_call / agent_result（总调度委派子智能体时）
    """
    # 模型解析优先级：显式三参 > model_id/智能体绑定 > llm_config 默认。
    # 显式三参齐全时完全不查库（冒烟测试 FakeLLM 依赖此行为）。
    stream_kwargs: dict = {}
    if not (base_url and model):
        from .. import llm_config
        mid = model_id or (agent or {}).get("model_id") or ""
        try:
            cfg = llm_config.resolve(mid or None, kind="chat")
            stream_kwargs = {"model_id": cfg.get("model_id") or None}
            if not base_url:
                base_url = cfg["base_url"]
            if not api_key:
                api_key = cfg["api_key"]
            if not model:
                model = cfg["model"]
            stream_kwargs["extra_headers"] = cfg.get("headers") or {}
        except Exception as exc:
            logger.warning("模型配置解析失败，回退显式参数：%s", exc)

    # 总调度判定：显式 allow_dispatch 优先；否则看智能体注册表的 is_dispatcher。
    is_dispatcher = bool(allow_dispatch) if allow_dispatch is not None else \
        bool((agent or {}).get("is_dispatcher"))
    if call_depth >= MAX_CALL_DEPTH:
        is_dispatcher = False   # 深度兜底：即使配置异常也不允许无限互调

    t_start = time.monotonic()
    turn = 0
    tool_call_count = 0
    auto_continue_count = 0
    total_in = total_out = 0
    pending_output: list[str] = []
    # load_tools 申请过的工具名（小写）：本次运行内常驻 schema，不被相关性重排挤掉
    loaded_extra: set[str] = set()
    history = session.history
    planner = session.planner
    ctx = session.context
    # 计划状态指纹：plan_update 只在**结构/状态真的变了**时才下发。
    # 原来每轮末尾无条件发一帧，加上每次内部工具各一帧，一轮 29 次调用能刷出
    # 60+ 条「制定/更新执行计划」日志，其中绝大多数计划一个字都没变。
    plan_sig = planner.signature()

    history.append({"role": "user", "content": user_message})

    # 首轮取一次场景知识（后续可由 query_knowledge 工具按需再取）
    kb_text, kb_groups = _knowledge_cached(user_message, agent=agent, session=session)
    if kb_groups:
        yield {"type": "knowledge", "libs": _group_libs(kb_groups),
               "groups": {k: len(v) for k, v in kb_groups.items()}}

    while turn < max_turns:
        turn += 1
        if time.monotonic() - t_start > max_seconds:
            yield {"type": "warning",
                   "message": f"已达本轮时间上限（{int(max_seconds)}s），先汇总已完成部分。"}
            break

        # ---- 实时能力发现（每轮重查，新增/删除立即生效）----
        # v3.50：**始终**放大候选集再裁剪。原实现只在 mounted 时放大，而 6 个
        # 智能体的 tools_json 全是 []，总调度 mounted=False 就直接拿 top_tools
        # 个工具；导弹智能体因挂了 1 个 Skill 而 mounted=True，放大到 200 后
        # 又被截回 16，提示词再 [:12] —— 144 个真实工具里模型只看见 12 个名字，
        # 于是报「缺少工具」（ImportCADFile/DealWatertight/UGUGSp 全被截掉）。
        from .. import agent_registry
        mounted = bool((agent or {}).get("tools") or (agent or {}).get("skills"))
        caps = capability.discover(user_message, top_tools=max(top_tools, 200), top_skills=3)
        if agent and mounted:
            caps = agent_registry.filter_caps(caps, agent)
        if is_dispatcher:
            # 大管家只拿只读工具，专业写操作必须委派（防越权自己跑流程）
            caps = agent_registry.dispatcher_caps(caps)
        # 截断只影响「本轮加载多少 schema」，全量名单仍进提示词；
        # load_tools 申请过的工具强制常驻，不会被下一轮的相关性重排挤掉。
        caps["remote_tools"] = _pick_remote(caps.get("remote_tools") or [],
                                            top_tools, loaded_extra)
        caps["tools"] = (caps.get("tools") or [])[:top_tools]
        cap_prompt = capability.build_capability_prompt(caps)
        remote = caps.get("remote_tools") or []
        mcp_tools = to_openai_schema(remote)
        # 刷新工具路由：同名工具去重后，调用要发往它所属的那个 MCP 客户端
        executor.routes = {t["tool_id"]: t.get("endpoint", "") for t in remote if t.get("endpoint")}
        all_tools = mcp_tools + INTERNAL_TOOLS

        # ---- 总调度：暴露 call_agent + 实时智能体目录 ----
        roster: list[dict] = []
        if is_dispatcher:
            roster = agent_registry.catalog(exclude_id=(agent or {}).get("agent_id", ""))
            all_tools = all_tools + [CALL_AGENT_TOOL]

        yield {"type": "capabilities", "tool_total": caps.get("tool_total", 0),
               "remote_total": caps.get("remote_total", 0),
               "exposed": len(mcp_tools),
               "skills": [s["name"] for s in (caps.get("matched_skills") or [])],
               "agent": (agent or {}).get("name", ""),
               "sub_agents": [a["agent_id"] for a in roster],
               "live": True}

        # 知识库目录：让模型知道「每个库有什么」，自己选库检索（60s 缓存，开销可忽略）
        try:
            from ..knowledge import catalog as kb_catalog
            kb_cat = kb_catalog.render_catalog()
        except Exception:
            kb_cat = ""
        system_prompt = ctx.build_system_prompt(cap_prompt, knowledge_catalog=kb_cat)
        if agent:
            system_prompt += agent_registry.persona_prompt(agent)
        if is_dispatcher:
            system_prompt += agent_registry.dispatcher_prompt(roster)

        # ---- 本轮注入（不写入 history）----
        # v3.26 接入会话记忆；v3.50 补上**长期**记忆三表——此前智能体从未读过
        # memory_param / memory_experience / memory_ledger，用户说「用记忆里的
        # 参数」时模型无路可走。
        mem_parts: list[str] = []
        try:
            from ..chat_memory import session_memory_prompt
            sm = session_memory_prompt(ctx.session_id)
            if sm:
                mem_parts.append(sm)
        except Exception:
            pass
        if not agent or int(agent.get("memory_enabled", 1)):
            try:
                from .. import memory_recall
                lt = memory_recall.recall_prompt(user_message,
                                                 domain=(agent or {}).get("domain", ""))
                if lt:
                    mem_parts.append(lt)
            except Exception:
                pass
        mem_hints = "\n".join(mem_parts) or None
        injection = ctx.build_context_injection(
            planner=planner, reflection_results=None,
            knowledge_results=kb_text or None, memory_hints=mem_hints,
            turn=turn, tool_calls_count=tool_call_count, reflection_loop=reflection)
        blocks = [b for b in (injection, "\n\n".join(pending_output)) if b]
        pending_output.clear()
        # v3.26：历史过长时压缩旧消息为摘要（保留最近轮次原文），防 token 爆炸
        if len(history) > 30:
            try:
                from ..chat_memory import compress_history
                history[:] = compress_history(ctx.session_id, history, model_id=model_id or None)
            except Exception:
                history[:] = history[-20:]  # 降级：硬截断
        req_messages = history + ([{"role": "user", "content": "\n\n".join(blocks)}] if blocks else [])

        # ---- 调 LLM（含重试与截断自愈）----
        text_acc = ""
        tool_calls: list[dict] = []
        stop_reason = "stop"
        llm_retry = 0
        fatal = False
        while llm_retry < MAX_LLM_RETRIES:
            text_acc, tool_calls, stop_reason = "", [], "stop"
            retryable_err = False
            try:
                async for ev in stream_chat(
                    req_messages, tools=all_tools, system_prompt=system_prompt,
                    base_url=base_url or None, api_key=api_key or None, model=model or None,
                    max_tokens=4096, **stream_kwargs,
                ):
                    et = ev["type"]
                    if et == "text_chunk":
                        text_acc += ev["delta"]
                        yield ev
                    elif et in ("reasoning_chunk", "warning"):
                        yield ev
                    elif et == "tool_call":
                        tool_calls.append({"id": ev["id"], "name": ev["name"],
                                           "args": ev["args"],
                                           "truncated_args": ev.get("truncated_args", False)})
                        # B3：补 turn，供前端管道按轮次分组（不改任何既有字段）
                        yield {**ev, "turn": turn}
                    elif et == "usage":
                        total_in += ev.get("input", 0)
                        total_out += ev.get("output", 0)
                    elif et == "done":
                        stop_reason = ev.get("stop_reason", "stop")
                    elif et == "error":
                        if ev.get("retryable", True):
                            retryable_err = True
                        else:
                            yield {"type": "error", "code": "llm_error",
                                   "message": "调用大模型失败，请检查接口地址与 API Key。",
                                   "detail": ev.get("message", ""), "retryable": False}
                            fatal = True
                        break
            except Exception:
                logger.exception("LLM 调用异常")
                retryable_err = True

            if fatal:
                break
            # 截断自愈：参数被截断时用更大的 max_tokens 重来一次
            if stop_reason == "length" and any(tc.get("truncated_args") for tc in tool_calls):
                yield {"type": "warning", "message": "工具参数被截断，正在用更大输出上限重试…"}
                try:
                    text_acc, tool_calls = "", []
                    async for ev in stream_chat(
                        req_messages, tools=all_tools, system_prompt=system_prompt,
                        base_url=base_url or None, api_key=api_key or None, model=model or None,
                        max_tokens=8192, **stream_kwargs,
                    ):
                        if ev["type"] == "text_chunk":
                            text_acc += ev["delta"]
                            yield ev
                        elif ev["type"] == "tool_call":
                            tool_calls.append({"id": ev["id"], "name": ev["name"],
                                               "args": ev["args"],
                                               "truncated_args": ev.get("truncated_args", False)})
                            yield ev
                        elif ev["type"] == "done":
                            stop_reason = ev.get("stop_reason", "stop")
                except Exception:
                    logger.exception("截断重试失败")
                break
            if not retryable_err:
                break
            llm_retry += 1
            if llm_retry < MAX_LLM_RETRIES:
                await asyncio.sleep(min(2.0 * (2 ** (llm_retry - 1)), 30.0))
                yield {"type": "warning",
                       "message": f"大模型响应异常，正在重试（{llm_retry}/{MAX_LLM_RETRIES}）…"}

        if fatal:
            yield {"type": "done", "stop_reason": "llm_error", "turns": turn}
            return

        # ---- 无工具调用：检查计划是否真完成 ----
        if not tool_calls:
            incomplete = planner.plan is not None and not planner.is_complete()
            if incomplete and auto_continue_count < MAX_AUTO_CONTINUE:
                auto_continue_count += 1
                assert planner.plan is not None  # incomplete 已保证 plan 存在
                if text_acc:
                    history.append({"role": "assistant", "content": text_acc})
                done, total = planner.plan.progress()
                # B1（v3.27）：这是给 LLM 的内部续跑提示，不是用户说的话。
                # 打 internal 标记，persist 会把它按「内部上下文」落库，
                # 对话列表默认过滤掉，避免在问答页渲染成用户气泡。
                history.append({"role": "user", "internal": True,
                                "content": _continue_prompt(planner, done, total,
                                                            auto_continue_count, MAX_AUTO_CONTINUE)})
                yield {"type": "warning",
                       "message": f"任务尚未完成（{done}/{total}），自动继续"
                                  f"（{auto_continue_count}/{MAX_AUTO_CONTINUE}）",
                       "plan": planner.plan.to_dict()}
                continue
            if text_acc:
                history.append({"role": "assistant", "content": text_acc})
            session.persist()
            yield _done(planner, turn, t_start, total_in, total_out, stop_reason)
            return

        internal = [tc for tc in tool_calls if is_internal_tool(tc["name"])]
        external = [tc for tc in tool_calls if not is_internal_tool(tc["name"])]
        tool_call_count += len(tool_calls)

        # ---- ask_user：本轮暂停 ----
        ask = next((tc for tc in internal if tc["name"] == "ask_user"), None)
        if ask:
            args = ask.get("args") or {}
            yield {"type": "ask_user", "id": ask["id"],
                   "question": args.get("question", ""),
                   "options": args.get("options") or []}
            if text_acc:
                history.append({"role": "assistant", "content": text_acc})
            session.persist()
            yield _done(planner, turn, t_start, total_in, total_out, "waiting_user")
            return

        # ---- 内部工具 ----
        internal_outputs: list[str] = []
        for tc in internal:
            # load_tools：把「清单内但本轮未加载 schema」的工具加入常驻集合。
            # 只接受当前能力清单里的名字——调度的清单已被 dispatcher_caps 裁成
            # 只读，所以它无法借本工具绕过边界去拿写操作工具。
            if tc["name"] == "load_tools":
                args = tc.get("args") or {}
                want = [str(n).strip() for n in (args.get("names") or []) if str(n).strip()]
                allow = {n.lower(): n for n in (caps.get("remote_all_names") or [])}
                allow.update({n.lower(): n for n in (caps.get("tool_all_names") or [])})
                ok = [allow[w.lower()] for w in want if w.lower() in allow]
                bad = [w for w in want if w.lower() not in allow]
                loaded_extra.update(n.lower() for n in ok)
                msg = (f"已加载 {len(ok)} 个工具的调用 schema：{'、'.join(ok) or '无'}；"
                       "下一轮即可直接调用，不要再声称缺少工具。")
                if bad:
                    msg += f" 不在平台清单内（视为不存在）：{'、'.join(bad)}"
                internal_outputs.append(f"[load_tools] {msg}")
                continue
            # call_agent 是异步的（要跑子智能体循环），单独处理。
            if tc["name"] == "call_agent":
                args = tc.get("args") or {}
                aid, task = args.get("agent_id", ""), (args.get("task") or "").strip()
                target = agent_registry.get_agent(aid)
                # v3.28：call_id 作为父子关联键。前端用它把子事件挂到对应子智能体节点，
                # 同一智能体被调两次也不会串台。agent_name/task 一并下发，
                # 修掉「后端发 task、前端读 message」导致子任务描述永远为空的旧 bug。
                cid = tc.get("id") or uid("ac")
                t_sub = time.time()
                yield {"type": "agent_call", "id": cid, "agent_id": aid,
                       "agent_name": (target or {}).get("name", "") or aid,
                       "task": task[:300], "turn": turn}
                if not target or not target.get("enabled"):
                    msg = f"智能体不存在或已停用：{aid}。可用目录：" + \
                        "、".join(a["agent_id"] for a in roster)
                    yield {"type": "agent_result", "id": cid, "agent_id": aid, "ok": False,
                           "answer": msg, "turns": 0, "session_id": "",
                           "duration_ms": int((time.time() - t_sub) * 1000)}
                    internal_outputs.append(f"[call_agent] {msg}")
                    continue
                if not task:
                    msg = "task 不能为空：请写清子任务的目标、输入与期望产出。"
                    yield {"type": "agent_result", "id": cid, "agent_id": aid, "ok": False,
                           "answer": msg, "turns": 0, "session_id": "",
                           "duration_ms": int((time.time() - t_sub) * 1000)}
                    internal_outputs.append(f"[call_agent] {msg}")
                    continue

                # 子过程**实时**转发：子循环跑在独立 task 里，事件经队列即时吐给父级 SSE。
                # （攒完再发会让子管道「跑完才整块出现」，看不到运行过程，等于没改。）
                # 包成独立事件类型 sub_event，父级正文/统计/工具计数一行不用改，
                # 只有管道渲染器认识它（解耦）。
                sub_q: asyncio.Queue = asyncio.Queue()

                async def _fwd(ev, _q=sub_q):
                    await _q.put(("ev", ev))

                # B023 经核实为误报：父循环收到 res 才 break、finally 收掉子 task
                # 后才进下一轮，闭包当轮创建当轮消费，无晚绑定问题。
                async def _runner(_q=sub_q):
                    assert target is not None  # noqa: B023 外层守卫已排除 None（闭包当轮消费）
                    try:
                        r = await _run_sub_agent(target, task, session.id,  # noqa: B023
                                                 executor, call_depth,
                                                 call_id=cid, on_event=_fwd)  # noqa: B023
                    except Exception as exc:
                        logger.exception("子智能体执行异常")
                        r = {"agent_id": aid, "name": target["name"],  # noqa: B023
                             "answer": f"子智能体执行异常：{type(exc).__name__}: {exc}",
                             "ok": False, "turns": 0, "session_id": "", "elapsed_ms": 0}
                    await _q.put(("res", r))

                sub_task = asyncio.create_task(_runner())
                res = None
                try:
                    while True:
                        kind, payload = await sub_q.get()
                        if kind == "ev":
                            yield {"type": "sub_event", "call_id": cid,
                                   "agent_id": aid, "agent_name": target["name"],
                                   "event": payload}
                        else:
                            res = payload
                            break
                finally:
                    # 客户端断连时父生成器被关闭 → 必须收掉子 task，不留孤儿协程
                    if not sub_task.done():
                        sub_task.cancel()
                    try:
                        await sub_task
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        logger.debug("子任务收尾异常（忽略）", exc_info=True)
                if res is None:
                    res = {"agent_id": aid, "name": target["name"], "answer": "子智能体未返回结果",
                           "ok": False, "turns": 0, "session_id": "", "elapsed_ms": 0}
                yield {"type": "agent_result", "id": cid, **{k: res[k] for k in
                       ("agent_id", "name", "ok", "turns", "session_id")},
                       "duration_ms": res.get("elapsed_ms") or int((time.time() - t_sub) * 1000),
                       "answer": res["answer"][:4000]}
                internal_outputs.append(
                    f"[call_agent→{res['name']}] {'成功' if res['ok'] else '失败'}"
                    f"（{res['turns']} 轮）：\n{res['answer'][:3000]}")
                continue
            ev = _handle_internal(tc, session, agent)
            if ev is None:
                continue
            # 计划类事件去重：模型重提同一份计划、或把节点标成它已是的状态时，
            # 回执仍要注入下一轮（模型需要知道结果），但不再往前端刷一帧。
            if ev.get("type") == "plan_update":
                sig = planner.signature()
                if sig == plan_sig:
                    internal_outputs.append(f"[{tc['name']}] {ev.get('message', '')}")
                    continue
                plan_sig = sig
            yield ev
            internal_outputs.append(f"[{tc['name']}] {ev.get('message', '')}")
            # 阶段完成即落断点（原 DeepAgent 从未调用 save，这里真正接线）
            if ev.get("type") == "plan_update":
                checkpoint.save_if_phase_done(session, turn, t_start, kb_groups)

        # ---- 外部工具：分批 → 执行 → 反思 ----
        results: list[dict] = []
        failed = False
        if external:
            batches = split_into_batches(external)
            executed: set[str] = set()

            leaf = planner.active_leaf()
            auto_leaf_id = leaf.id if leaf else None
            was_pending = bool(leaf and leaf.status == STATUS_PENDING)
            if was_pending:
                assert leaf is not None and planner.plan is not None  # was_pending 蕴含两者存在
                planner.update_node(leaf.id, STATUS_IN_PROGRESS)
                sig = planner.signature()
                if sig != plan_sig:
                    plan_sig = sig
                    yield {"type": "plan_update", "plan": planner.plan.to_dict()}

            for batch in batches:
                try:
                    brs = await executor.execute_batch(batch, turn)
                except Exception as exc:
                    logger.exception("工具批次异常")
                    brs = [{"id": c["id"], "name": c["name"], "args": c.get("args", {}),
                            "result": "", "error": f"执行异常：{exc}",
                            "duration_ms": 0, "reflection": None} for c in batch]
                for br in brs:
                    executed.add(br["id"])
                    results.append(br)
                    rr = br.get("reflection")
                    yield {"type": "tool_result", "id": br["id"], "name": br["name"],
                           "args": br["args"], "result": (br.get("result") or "")[:4000],
                           "error": br.get("error"), "duration_ms": br["duration_ms"],
                           "verdict": rr.verdict.value if rr else "success",
                           # B3：补 turn，与 tool_call 对齐
                           "turn": turn}
                    if rr and planner:
                        planner.record_tool_duration(br["duration_ms"])

                rrs = [b["reflection"] for b in brs if b.get("reflection")]
                verdict = reflection.batch_verdict(rrs)
                if rrs and verdict != ReflectionVerdict.SUCCESS:
                    text = reflection.render_reflection_context(rrs)
                    causes = list(dict.fromkeys(r.root_cause for r in rrs if r.root_cause))
                    sugg = list(dict.fromkeys(s for r in rrs for s in r.suggestions))
                    yield {"type": "reflection", "verdict": verdict.value,
                           "summary": text[:400], "root_cause": "；".join(causes)[:200],
                           "suggestions": sugg[:4]}
                    if verdict in _HARD_FAILURES:
                        failed = True
                        fails = [{"name": b["name"],
                                  "error": b["reflection"].summary if b.get("reflection") else str(b.get("error", "")),
                                  "suggestions": b["reflection"].suggestions if b.get("reflection") else []}
                                 for b in brs
                                 if b.get("reflection") and b["reflection"].verdict != ReflectionVerdict.SUCCESS]
                        pending_output.append(text + "\n" + _diagnostic_prompt(fails))
                        break

            # 未执行的补占位，保证 role 序列合法
            for tc in external:
                if tc["id"] not in executed:
                    results.append({"id": tc["id"], "name": tc["name"], "args": tc.get("args", {}),
                                    "result": "", "error": "未执行：前序步骤失败，本批已中止",
                                    "duration_ms": 0, "reflection": None})

            if failed and reflection.should_stop():
                yield {"type": "warning",
                       "message": f"已连续 {reflection.failure_streak()} 次未成功（上限 "
                                  f"{reflection.max_rounds}），停止自动重试。"}
                yield {"type": "ask_user", "id": "",
                       "question": "多次工具调用未达预期，是否调整策略？请说明期望的下一步。",
                       "options": ["重试上次操作", "跳过当前步骤继续", "检查 GridStar 状态", "我来指定操作"]}
                session.persist()
                yield _done(planner, turn, t_start, total_in, total_out, "max_reflection_exceeded")
                return

            if was_pending and not failed:
                after = planner.active_leaf()
                if after and after.id == auto_leaf_id and after.status == STATUS_IN_PROGRESS:
                    pending_output.append(
                        f"<hint>节点「{after.title}」仍为进行中。若本步已完成，"
                        f"请调用 update_node_status 标记为 done。</hint>")

        # 轮末兜底：只有计划真的变了才补发一帧（原来无条件发，等于每轮刷一条日志）
        if planner.plan:
            sig = planner.signature()
            if sig != plan_sig:
                plan_sig = sig
                yield {"type": "plan_update", "plan": planner.plan.to_dict()}

        # ---- 写回历史（严格保持 role 序列合法）----
        assistant_msg: dict = {"role": "assistant", "content": text_acc}
        ext_schema = [{"id": tc["id"], "type": "function",
                       "function": {"name": tc["name"],
                                    "arguments": json.dumps(tc["args"], ensure_ascii=False)}}
                      for tc in external]
        if ext_schema:
            assistant_msg["tool_calls"] = ext_schema
        history.append(assistant_msg)
        for br in results:
            content = br.get("result") or br.get("error") or "(工具未返回内容)"
            if len(content) > MAX_TOOL_CONTENT:
                content = content[:MAX_TOOL_CONTENT] + "\n...[结果过长已截断]"
            history.append({"role": "tool", "tool_call_id": br.get("id", ""), "content": content})
        if internal_outputs:
            # B1（v3.27）：内部工具（ask_user / update_plan 等）的回执按 OpenAI
            # 协议必须以 role=user 回灌上下文，但它不是用户发言 → 打 internal 标记。
            history.append({"role": "user", "internal": True,
                            "content": "\n".join(internal_outputs)})

    # ---- 预算耗尽：做一次无工具收尾总结 ----
    elapsed = int((time.monotonic() - t_start) * 1000)
    yield {"type": "warning", "message": f"已执行 {turn} 轮（{elapsed // 1000}s），正在汇总进度…"}
    try:
        summary_req = history[-12:] + [{"role": "user", "content":
            "预算已用尽。请用中文总结：已完成哪些步骤、当前卡在哪里、下一步建议。不要再调用工具。"}]
        async for ev in stream_chat(summary_req, tools=None,
                                    system_prompt="你是 CFD 网格平台助手，用中文简洁总结。",
                                    base_url=base_url or None, api_key=api_key or None,
                                    model=model or None, max_tokens=1200, **stream_kwargs):
            if ev["type"] == "text_chunk":
                yield ev
    except Exception:
        logger.exception("收尾总结失败")
    session.persist()
    yield _done(planner, turn, t_start, total_in, total_out, "max_turns")


def _done(planner, turn: int, t_start: float, tin: int, tout: int, reason: str) -> dict:
    return {"type": "done", "stop_reason": reason, "turns": turn,
            "usage": {"input": tin, "output": tout},
            "elapsed_ms": int((time.monotonic() - t_start) * 1000),
            "plan": planner.plan.to_dict() if planner and planner.plan else None}


def _handle_internal(tc: dict, session: AgentSession,
                     agent: dict | None = None) -> dict | None:
    """执行内部工具。返回给前端的事件，同时其 message 会注入下一轮。"""
    name, args = tc["name"], tc.get("args") or {}
    planner = session.planner

    if name == "update_plan":
        msg = planner.create_plan(args.get("plan_id", ""), args.get("title", ""),
                                  args.get("phases") or [])
        return {"type": "plan_update", "message": msg,
                "plan": planner.plan.to_dict() if planner.plan else None}

    if name == "update_node_status":
        # v3.50：支持 nodes 批量。原来模型要改 5 个节点就发 5 次调用，
        # 前端管道刷出一排并行「更新节点状态」，日志噪声大且浪费轮次。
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
        sid = args.get("skill_id", "")
        s = capability.skill_body(sid)
        if not s:
            return {"type": "skill", "message": f"未找到 Skill：{sid}", "skill_id": sid}
        body = (s.get("content") or s.get("description") or "")[:6000]
        steps = s.get("steps") or []
        text = f"Skill「{s.get('name')}」正文：\n{body}"
        if steps:
            text += "\n步骤：" + " → ".join(str(x) for x in steps[:12])
        res = capability.skill_resources(sid)
        if res:
            text += ("\n可用资源文件（用 read_skill_resource 按需读取）：\n"
                     + "\n".join(f"- {r}" for r in res[:20]))
        return {"type": "skill", "skill_id": sid, "name": s.get("name"),
                "resources": res, "message": text}

    if name == "read_skill_resource":
        sid, rel = args.get("skill_id", ""), (args.get("path") or "").replace("\\", "/").strip()
        row = tool_repo.get_skill_source_path(sid)
        if not row or not row.get("source_path"):
            return {"type": "skill", "message": f"Skill {sid} 无资源目录（非文件导入）"}
        if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
            return {"type": "skill", "message": f"非法资源路径：{rel}"}
        base = Path(row["source_path"]).parent.resolve()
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
        q = str(args.get("query") or "").strip()
        if not q:   # 兼容旧口径：只给了 domain/part/stage
            q = " ".join(str(args.get(k, "")) for k in ("domain", "part", "stage")).strip()
        lib = str(args.get("library") or "").strip()
        try:
            top_k = max(1, min(12, int(args.get("top_k") or 5)))
        except (TypeError, ValueError):
            top_k = 5
        if not q and not lib:
            return {"type": "knowledge", "groups": {},
                    "message": "Error: query 不能为空——用自然语言描述要查的问题。"}
        text, groups = _knowledge_cached(q or lib, limit=top_k, library=lib, session=session)
        if not groups:
            return {"type": "knowledge", "groups": {},
                    "message": (f"知识库暂无「{q or lib}」相关沉淀。可换措辞重试，"
                                "或去掉 library 做全库检索。"
                                "这只说明平台没有这条沉淀，**不是让你拒答**："
                                "概念/原理类问题可用自身知识回答，并注明「通用知识，非平台依据」；"
                                "但本平台的具体数值仍**不要编造**，查不到就 ask_user 确认。")}
        # 回执带 id 清单与下一步指引，模型才知道「还能读更详细」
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
        eid = str(args.get("entry_id") or "").strip()
        e = knowledge_repo.get_entry(eid) if eid else None
        if not e:
            return {"type": "knowledge", "groups": {},
                    "message": f"Error: 找不到知识条目 {eid}（id 取自 query_knowledge 回执）"}
        body = (e.get("summary") or e.get("content") or "").strip()
        head = (f"条目「{e.get('title', '')}」（entry_id={eid}，"
                f"库 {e.get('library_id', '')}，领域 {e.get('domain') or '未标注'}）")
        meta = "；".join(f"{k}={e[k]}" for k in ("part", "model", "source") if e.get(k))
        out = head + (f"\n{meta}" if meta else "") + "\n\n" + (body or "（该条目没有正文）")
        # best-effort 定位源文件，给出原文 chunk_id（条目摘要只有前 500 字）
        try:
            files = knowledge_repo.files_matching_title(e.get("library_id", ""), e.get("title", ""))
            cids = []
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

    if name == "recall_memory":
        from .. import memory_recall
        if agent and not int(agent.get("memory_enabled", 1)):
            return {"type": "knowledge", "source": "memory", "groups": {},
                    "message": (f"智能体「{agent.get('name', '')}」已关闭长期记忆，"
                                "不召回历史参数。请改用 query_knowledge 查知识库，"
                                "或让用户在智能体配置里开启记忆。")}
        q = str(args.get("query") or "").strip()
        kind = str(args.get("kind") or "").strip()
        domain = str(args.get("domain") or "").strip()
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

    return None
