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
from pathlib import Path  # noqa: F401 (compat)
from typing import AsyncIterator

from ...core.db import uid
from ...repo import tool_repo  # noqa: F401 (compat)
from .. import capability
from .llm_stream import stream_chat
from .planner import STATUS_PENDING, STATUS_IN_PROGRESS
from .reflection import ReflectionLoop, ReflectionVerdict
from .context import prune_messages_for_window, render_knowledge  # noqa: F401 (compat)
from .loop_builtin import (
    CALL_AGENT_TOOL,
    INTERNAL_TOOLS,
    _INTERNAL_NAMES,  # noqa: F401 (compat)
    _handle_internal as _builtin_handle_internal,
    is_internal_tool,
)
from .loop_knowledge import (
    _detect_scene,  # noqa: F401 (compat)
    _group_libs,
    _knowledge_cached as _lk_knowledge_cached,
    _knowledge_for,
    _pick_remote,
    _relevant_chunks,  # noqa: F401 (compat)
)
from .tool_exec import ToolExecutor, split_into_batches, to_openai_schema
from .session import AgentSession, MAX_TOOL_CONTENT, trim_history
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


# 智能体互调的硬预算：子智能体轮次/时长上限 + 全局调用深度上限（防递归失控）。
SUB_AGENT_MAX_TURNS = 12
SUB_AGENT_MAX_SECONDS = 120.0
MAX_CALL_DEPTH = 3


def _knowledge_cached(text: str, limit: int = 3, agent: dict | None = None,
                      library: str = "", session=None) -> tuple[str, dict]:
    """透传当前模块 _knowledge_for，兼顾模块化拆分与单测 monkeypatch 兼容性。"""
    return _lk_knowledge_cached(
        text, limit=limit, agent=agent, library=library,
        session=session, fetcher=_knowledge_for,
    )


def _handle_internal(tc: dict, session: AgentSession,
                     agent: dict | None = None) -> dict | None:
    return _builtin_handle_internal(tc, session, agent=agent, knowledge_fetcher=_knowledge_for)


async def _run_sub_agent(target: dict, task: str, parent_sid: str,
                         executor: ToolExecutor, depth: int,
                         call_id: str = "", on_event=None,
                         budget_seconds: float | None = None,
                         enable_thinking: bool = False):
    """执行一次 call_agent：子智能体独立会话跑完整循环，返回结论文本。

    - 子会话按 call_id 后缀隔离（parent--agent--cid），同父会话二次委派同一子智能体不会串台加载旧历史/旧计划；
    - 子智能体不能再委派（call_agent 仅顶层暴露），叠加深度上限双保险；
    - 预算受父级剩余时间裁剪并施加外层硬超时，同时把子级 token 消耗回传父级汇总。
    """
    from .session import AgentSession
    from .reflection import ReflectionLoop

    from ...repo import chat_repo
    base_sub_sid = f"{parent_sid}--{target['agent_id']}"
    # 首次委派沿用 {parent}--{agent_id}（兼容既有回放与契约）；同父会话二次委派同一子智能体时
    # 自动追加调用后缀隔离新会话，避免加载旧历史/旧未完成计划导致串台。
    if await asyncio.to_thread(chat_repo.session_exists, base_sub_sid):
        suffix = (call_id or uid("sc"))[-6:]
        sub_sid = f"{base_sub_sid}--{suffix}"
    else:
        sub_sid = base_sub_sid
    sub_session = await asyncio.to_thread(
        AgentSession.load_or_create, sub_sid, task[:30], "", 2)
    sub_refl = ReflectionLoop(enabled=True, max_rounds=3, auto_correct=True)
    sub_executor = ToolExecutor(sub_refl, parallel_enabled=executor.parallel_enabled,
                                session_id=sub_sid, sandbox=executor.sandbox)
    sub_budget = min(SUB_AGENT_MAX_SECONDS, max(10.0, float(budget_seconds))) if budget_seconds is not None else SUB_AGENT_MAX_SECONDS
    texts: list[str] = []
    last_texts: list[str] = []
    error_msg = ""
    turns = 0
    sub_elapsed = 0
    sub_usage = {"input": 0, "output": 0, "total": 0}

    async def _drive() -> None:
        nonlocal error_msg, turns, sub_elapsed, sub_usage, last_texts
        async for ev in run_agent_loop(
            task, sub_session, sub_executor, sub_refl,
            agent=target,          # 子智能体人设 + 挂载裁剪 + 绑定模型（loop 内解析）
            allow_dispatch=False,  # 子级不再暴露 call_agent
            call_depth=depth + 1,
            max_turns=SUB_AGENT_MAX_TURNS, max_seconds=sub_budget,
            parent_sid=parent_sid,
            enable_thinking=enable_thinking,
        ):
            et = ev.get("type")
            if et == "text_chunk":
                texts.append(ev.get("delta", ""))
            elif et == "turn_reset":
                if texts:
                    last_texts = list(texts)
                    texts.clear()
            elif et == "error":
                error_msg = ev.get("message", "")
            elif et == "done":
                turns = ev.get("turns", 0)
                sub_elapsed = ev.get("elapsed_ms", 0)
                if isinstance(ev.get("usage"), dict):
                    sub_usage = ev["usage"]
            # 子过程转发：正文片段也转发（包成 sub_event 后只进子泳道，不会混入父级正文气泡），
            # reasoning_chunk（内部思考）与 done 不转发：done 由父级自己发，转发会让前端提前收管道。
            if on_event is not None and et not in ("reasoning_chunk", "done"):
                try:
                    await on_event(ev)
                except Exception:      # 转发失败绝不能打断子循环本身
                    logger.debug("子事件转发失败（忽略）", exc_info=True)

    try:
        await asyncio.wait_for(_drive(), timeout=sub_budget + 15.0)
    except asyncio.TimeoutError:
        error_msg = error_msg or f"子智能体执行超时（>{int(sub_budget)}s）"
    finally:
        await asyncio.to_thread(sub_session.persist)
    answer = "".join(texts).strip() or "".join(last_texts).strip()
    return {"agent_id": target["agent_id"], "name": target["name"],
            "answer": answer or error_msg or "（子智能体未返回文本结论）",
            "ok": not error_msg, "turns": turns, "session_id": sub_sid,
            "elapsed_ms": sub_elapsed, "usage": sub_usage}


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
    enable_thinking: bool = False,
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
            stream_kwargs["enable_thinking"] = bool(enable_thinking)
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

    # 首轮取一次场景知识（卸载到线程池，避免远程 embedding/rerank 阻塞主事件循环）
    kb_text, kb_groups = await asyncio.to_thread(
        _knowledge_cached, user_message, agent=agent, session=session)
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
        # 先放大 tools 与 skills 候选集再按智能体三路挂载模式严格裁剪（含 tools_mode='mounted' 且空列表 → 0 工具）
        caps = await asyncio.to_thread(
            capability.discover, user_message, top_tools=max(top_tools, 200), top_skills=50)
        if agent:
            caps = agent_registry.filter_caps(caps, agent)
            caps["matched_skills"] = (caps.get("matched_skills") or [])[:3]
            caps = capability.boost_skill_tools(caps)
        else:
            caps["matched_skills"] = (caps.get("matched_skills") or [])[:3]
        if is_dispatcher:
            # 大管家只拿只读工具，专业写操作必须委派（防越权自己跑流程）
            caps = agent_registry.dispatcher_caps(caps)
        # 在按 top_tools 截断 schema 之前，计算本轮执行期权威允许集合与完整路由表
        full_remote = caps.get("remote_tools") or []
        full_routes = {t["tool_id"]: t.get("endpoint", "") for t in full_remote if t.get("endpoint")}
        has_tool_restrict = agent is not None and agent_registry.effective_mode(agent, "tools") == "mounted"
        if not executor.sandbox or is_dispatcher or has_tool_restrict:
            allowed_ext: set[str] = set()
            for t in full_remote:
                # tool_id 是模型可见名（跨后端同名带命名空间后缀），remote_name 一并放行
                if t.get("tool_id"):
                    allowed_ext.add(t["tool_id"])
                if t.get("remote_name"):
                    allowed_ext.add(t["remote_name"])
            allowed_ext.update(caps.get("remote_all_names") or [])
            allowed_ext.update(caps.get("tool_all_names") or [])
            executor.allowed_tools = allowed_ext
        else:
            executor.allowed_tools = None
        executor.readonly_only = bool(is_dispatcher)
        # 截断只影响「本轮加载多少 schema」，全量名单仍进提示词；
        # load_tools 申请过的工具强制常驻，不会被下一轮的相关性重排挤掉。
        caps["remote_tools"] = _pick_remote(full_remote, top_tools, loaded_extra)
        caps["tools"] = (caps.get("tools") or [])[:top_tools]
        cap_prompt = capability.build_capability_prompt(caps)
        remote = caps.get("remote_tools") or []
        mcp_tools = to_openai_schema(remote)
        # 刷新工具路由：保留裁剪前的完整允许路由，按 tool_id 发往对应客户端/后端
        executor.routes = full_routes
        executor.route_meta = {
            t["tool_id"]: {
                "transport": t.get("transport") or "sse",
                "auth": t.get("auth") or "none",
                "token": t.get("token") or "",
            }
            for t in full_remote if t.get("tool_id")
        }
        # tool_id → 真实 MCP/后端函数名：跨后端同名工具的 tool_id 带命名空间后缀，执行时还原
        executor.remote_names = {t["tool_id"]: (t.get("remote_name") or t["tool_id"])
                                 for t in full_remote}
        # GridStar MCP 直注工具（经 CallGridStarFunction 转发）与多端口 HTTP-RPC 直调工具（免中转直发）
        executor.generic_tools = {t["tool_id"] for t in full_remote if t.get("via_generic")}
        executor.http_rpc_tools = {t["tool_id"] for t in full_remote if t.get("via_http_rpc")}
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

        # 知识库目录：按智能体挂载严格裁剪（仅展示允许访问的库；未挂载/关闭时不展示目录）
        try:
            from ..knowledge import catalog as kb_catalog
            kmode, klibs = agent_registry.knowledge_scope(agent)
            if kmode == "off" or (kmode == "mounted" and not klibs):
                kb_cat = ""
            else:
                kb_cat = await asyncio.to_thread(kb_catalog.render_catalog, allowed_libs=klibs)
        except Exception:
            kb_cat = ""
        system_prompt = ctx.build_system_prompt(
            cap_prompt, knowledge_catalog=kb_cat, is_dispatcher=is_dispatcher)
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
            sm = await asyncio.to_thread(session_memory_prompt, ctx.session_id)
            if sm:
                mem_parts.append(sm)
        except Exception:
            pass
        if not agent or int(agent.get("memory_enabled", 1)):
            try:
                from .. import memory_recall
                lt = await asyncio.to_thread(
                    memory_recall.recall_prompt, user_message,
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
        # v3.26：历史过长时压缩旧消息为摘要（保留最近轮次原文），防 token 爆炸。
        # 注意：绝不就地改写 session.history[:]（否则破坏 session._dirty_from 游标导致新消息静默丢失），
        # 仅构造本轮请求用的临时列表 req_history，并卸载到线程池防止同步摘要 LLM 阻塞事件循环。
        req_history = history
        if len(history) > 30:
            try:
                from ..chat_memory import compress_history
                req_history = await asyncio.to_thread(
                    compress_history, ctx.session_id, list(history), model_id=model_id or None)
            except Exception:
                req_history = trim_history(history, keep=20)
        req_messages = req_history + ([{"role": "user", "content": "\n\n".join(blocks)}] if blocks else [])
        # 按模型上下文窗口动态折叠早期过长 tool 回执（不修改 session.history，保持 tool_calls 配对）
        req_messages = prune_messages_for_window(req_messages, max_chars=80000)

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
            # 截断自愈：参数被截断时用更大的 max_tokens 重来一次（补齐 reasoning/warning/usage 与 turn）
            if stop_reason == "length" and any(tc.get("truncated_args") for tc in tool_calls):
                yield {"type": "warning", "message": "工具参数被截断，正在用更大输出上限重试…"}
                try:
                    text_acc, tool_calls = "", []
                    async for ev in stream_chat(
                        req_messages, tools=all_tools, system_prompt=system_prompt,
                        base_url=base_url or None, api_key=api_key or None, model=model or None,
                        max_tokens=8192, **stream_kwargs,
                    ):
                        et2 = ev["type"]
                        if et2 == "text_chunk":
                            text_acc += ev["delta"]
                            yield ev
                        elif et2 in ("reasoning_chunk", "warning"):
                            yield ev
                        elif et2 == "tool_call":
                            tool_calls.append({"id": ev["id"], "name": ev["name"],
                                               "args": ev["args"],
                                               "truncated_args": ev.get("truncated_args", False)})
                            yield {**ev, "turn": turn}
                        elif et2 == "usage":
                            total_in += ev.get("input", 0)
                            total_out += ev.get("output", 0)
                        elif et2 == "done":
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
            yield _done(planner, turn, t_start, total_in, total_out, "llm_error")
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
                if text_acc.strip():
                    yield {"type": "turn_reset", "turn": turn, "note": text_acc.strip()[:200]}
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

        # 中间轮次（有工具待执行）的过渡独白与最终结论分离：
        # session.history 仍原样保留完整上下文供模型判断，仅通知展示层清空临时正文，避免 10+ 轮独白拼成流水账。
        if text_acc.strip():
            yield {"type": "turn_reset", "turn": turn, "note": text_acc.strip()[:200]}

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
                cid = tc.get("id") or uid("ac")
                t_sub = time.time()
                # 执行期强制校验调度权限与递归深度上限，防止提示注入绕过 schema 隐藏实现越权/无限递归
                if not is_dispatcher or call_depth >= MAX_CALL_DEPTH:
                    msg = (f"已达子智能体调用深度上限（{MAX_CALL_DEPTH}），禁止继续委派"
                           if call_depth >= MAX_CALL_DEPTH
                           else "当前智能体非总调度（is_dispatcher=0），无权调用 call_agent")
                    yield {"type": "agent_call", "id": cid, "agent_id": aid,
                           "agent_name": aid, "task": task[:300], "turn": turn}
                    yield {"type": "agent_result", "id": cid, "agent_id": aid, "ok": False,
                           "answer": msg, "turns": 0, "session_id": "",
                           "duration_ms": int((time.time() - t_sub) * 1000)}
                    internal_outputs.append(f"[call_agent] {msg}")
                    continue
                target = agent_registry.get_agent(aid)
                # v3.28：call_id 作为父子关联键。前端用它把子事件挂到对应子智能体节点，
                # 同一智能体被调两次也不会串台。agent_name/task 一并下发，
                # 修掉「后端发 task、前端读 message」导致子任务描述永远为空的旧 bug。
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
                remain_budget = max(10.0, max_seconds - (time.monotonic() - t_start))

                async def _runner(_q=sub_q, _budget=remain_budget):
                    assert target is not None  # noqa: B023 外层守卫已排除 None（闭包当轮消费）
                    try:
                        r = await _run_sub_agent(target, task, session.id,  # noqa: B023
                                                 executor, call_depth,
                                                 call_id=cid, on_event=_fwd,  # noqa: B023
                                                 budget_seconds=_budget,
                                                 enable_thinking=enable_thinking)
                    except Exception as exc:
                        logger.exception("子智能体执行异常")
                        r = {"agent_id": aid, "name": target["name"],  # noqa: B023
                             "answer": f"子智能体执行异常：{type(exc).__name__}: {exc}",
                             "ok": False, "turns": 0, "session_id": "", "elapsed_ms": 0,
                             "usage": {"input": 0, "output": 0, "total": 0}}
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
                           "ok": False, "turns": 0, "session_id": "", "elapsed_ms": 0,
                           "usage": {"input": 0, "output": 0, "total": 0}}
                # 汇总子智能体 token 用量回父级总账
                su = res.get("usage") or {}
                total_in += int(su.get("input") or 0)
                total_out += int(su.get("output") or 0)
                yield {"type": "agent_result", "id": cid, **{k: res[k] for k in
                       ("agent_id", "name", "ok", "turns", "session_id")},
                       "duration_ms": res.get("elapsed_ms") or int((time.time() - t_sub) * 1000),
                       "answer": res["answer"][:4000]}
                internal_outputs.append(
                    f"[call_agent→{res['name']}] {'成功' if res['ok'] else '失败'}"
                    f"（{res['turns']} 轮）：\n{res['answer'][:3000]}")
                continue
            ev = await asyncio.to_thread(_handle_internal, tc, session, agent)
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
