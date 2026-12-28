"""智能体模式 API（新增能力，不改既有确定性路径）。

与平台既有模块的边界
--------------------
- 本路由是**独立新增**的，chat.py 的原有问答逻辑一行未动。
  前端通过 mode 参数选择走哪条路：
    mode=chat（默认）→ 原 /chat/... 单次问答 + 知识注入
    mode=agent        → 本路由 /agent/run 多轮工具调用循环
- mesh_engine 的 8 阶段确定性执行完全保留，两条路线并存。

接口
----
POST /agent/run                 SSE 流式运行智能体
GET  /agent/plan/{sid}          取当前计划树
GET  /agent/checkpoints/{sid}   列出断点快照
POST /agent/restore             从断点恢复
GET  /agent/calls/{sid}         工具调用审计流水
GET  /agent/config              当前智能体参数（预算/轮次/反思上限）
PATCH /agent/config             调整参数（需 config 权限）
"""
from __future__ import annotations

import asyncio
import json
import logging
import os

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..core.security import current_user, require
from ..core.db import query, one, execute, now, uid, transaction
from ..core.errors import err
from ..core import events
from ..repo import chat_repo
from ..services import capability, chat_runs
from ..services.agent import (
    loop as agent_loop, session as sess_mod, reflection as refl_mod,
    tool_exec, checkpoint,
)

logger = logging.getLogger(__name__)

# v3.49 问题1：后台运行任务强引用，防止 asyncio.create_task 的 Task 被 GC 提前回收
_BG_TASKS: set = set()
# v3.59：写操作工具执行前挂起审批 Future（key = "{sid}:{call_id}"）
_PENDING_APPROVALS: dict[str, asyncio.Future] = {}

router = APIRouter(prefix="/api/v1", tags=["agent"])

# 运行参数：存内存即可（重启回默认），需要持久化时再落库。
# 这些值现在**真正被消费**，不像 DeepAgent 原实现读了不用。
_CONFIG = {
    # v3.49：与 loop.py 默认一致，放宽到 120 轮 / 1800s，避免长任务提前撞顶被收尾。
    "max_turns": 120,
    "max_seconds": 1800.0,
    "max_plan_depth": 3,
    "max_reflection_rounds": 3,
    "auto_correct": True,
    "parallel_tools": True,
    # 与 loop.py v3.50 默认值对齐（原 16 会覆盖 loop 的 48，导致工具 schema 被截断）
    "top_tools": 48,
}


def _sandbox() -> bool:
    return os.environ.get("MESH_SANDBOX", "") == "1"


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _accept_user_message(sid: str, message: str, agent_name: str,
                         meta_json: str = "{}") -> int:
    """B2（v3.27）：把用户这轮的提问按 chat.py::_accept_user 同口径落一条 user 消息。

    原实现只把提问塞进 AgentSession.history（内存 → session.persist 写的是
    OpenAI 格式，agent 署名为空），刷新后前端拿不到「谁问了什么」。
    这里显式补一条 role=user，seq 取 MAX(seq)+1，与 RAG 路线完全同构，
    因此 B1 的消息过滤能直接把它显示出来。
    返回落库后的 seq，供 done 帧的 message 对齐。
    """
    # 原子落 user 消息收口于 chat_repo（与 chat._accept_user 共用单点）。
    # 本路线需顺带顶新会话 updated_at 供侧栏排序，故 bump_session=True。
    return chat_repo.insert_user_message(sid, message, bump_session=True, meta_json=meta_json)


def _persist_agent_reply(sid: str, reply: str, agent_name: str, meta: dict,
                         user_seq: int = 0) -> dict:
    """B2/B4（v3.27）：把智能体本轮最终结论落一条 assistant 消息，并回传同构 message。

    - 只落**非空正文**（B1 的过滤条件），空结论不写，避免刷新出空气泡；
    - meta 带 route="agent" + pipeline（本轮工具流水摘要），刷新后前端据此
      重建执行管道，不依赖内存事件；
    - 结构与 chat.py::_persist_reply 的返回一致，前端两条路线共用同一套渲染。
    """
    mid = uid("msg-")
    # 原子事务内取 MAX(seq)+1 + INSERT + 标记本轮阶段发言 superseded，防同会话并发冲突
    with transaction():
        seq = (one("SELECT COALESCE(MAX(seq),0) m FROM chat_message WHERE session_id=?",
                   (sid,)) or {"m": 0})["m"] + 1
        execute("INSERT INTO chat_message(message_id,session_id,role,agent,content,meta,created_at,seq) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (mid, sid, "assistant", agent_name, reply,
                 json.dumps(meta, ensure_ascii=False), now(), seq))
        try:
            execute("UPDATE chat_message SET meta=json_set(COALESCE(NULLIF(meta,''),'{}'),"
                    "'$.superseded',json('true')) "
                    "WHERE session_id=? AND seq>=? AND seq<? AND role='assistant'",
                    (sid, user_seq, seq))
        except Exception:
            pass
    return {"message_id": mid, "role": "assistant", "agent": agent_name,
            "content": reply, "meta": meta, "seq": seq}


def _pipeline_snapshot(sid: str, user_seq: int, since: str,
                       seen: list[dict] | None = None) -> dict:
    """本轮工具流水摘要（给 meta.pipeline，用于刷新后重建管道）。

    agent_tool_call 没有 seq，用 created_at >= 本轮起始时刻截取，
    避免把同一会话历史轮次的调用算进这一轮。最多留 40 条防 meta 膨胀。

    B6（v3.27）：`seen` 是本轮 SSE 里真实观测到的 tool_call/tool_result。
    必须用它补齐审计表的缺口 —— **内部工具**（ask_user / update_plan /
    call_agent）走 loop 内分支，不经 ToolExecutor._persist，压根不写
    agent_tool_call。只读审计表会让刷新后的管道比实时少节点
    （实测实时 4 工具、刷新只剩 2）。以 SSE 为准，审计表补充耗时等细节。
    """
    rows = query("SELECT call_id,turn,tool_name,args_json,result,ok,verdict,duration_ms,created_at "
                 "FROM agent_tool_call WHERE session_id=? AND created_at>=? "
                 "ORDER BY created_at", (sid, since))
    items = []
    for r in rows[-40:]:
        try:
            args = json.loads(r.get("args_json") or "{}")
        except Exception:
            args = {}
        items.append({"id": r["call_id"], "turn": r.get("turn", 0), "name": r["tool_name"],
                      "args": args, "result": (r.get("result") or "")[:2000],
                      "ok": r.get("ok", 1), "verdict": r.get("verdict", "success"),
                      "duration_ms": r.get("duration_ms", 0)})
    # B6：用 SSE 观测到的调用补齐审计表缺口（内部工具不写审计表）。
    # 顺序以 SSE 为准 —— 那就是用户在实时管道里看到的顺序。
    if seen:
        by_id = {i["id"]: i for i in items}
        merged = []
        for s in seen:
            hit = by_id.get(s.get("id"))
            if hit:
                # 审计表有细节（真实耗时/判定），但 turn 以 SSE 为准（B3 同源）
                merged.append({**hit, "turn": s.get("turn", hit["turn"])})
            else:
                merged.append({"id": s.get("id"), "turn": s.get("turn", 0),
                               "name": s.get("name", ""), "args": s.get("args") or {},
                               "result": (s.get("result") or "")[:2000],
                               "ok": 0 if s.get("error") else 1,
                               "verdict": s.get("verdict", "success"),
                               "duration_ms": s.get("duration_ms", 0),
                               "internal": True})
        items = merged[:40]
    return {"user_seq": user_seq, "calls": items, "total": len(items),
            "elapsed_ms": sum(i["duration_ms"] or 0 for i in items)}


def _sub_call_row(c: dict) -> dict:
    """把 SSE 观测到的子级调用整理成回放行（v3.28）。

    关键：**只有 tool_call 没有 tool_result 的调用必须标 verdict='interrupted'**。
    子智能体跑满轮次/时长预算会被截断，此时最后几个工具没有结果帧。
    若照父级口径默认成 success，回放会把它们画成「已完成 0ms」，
    而实时管道里它们是「运行中→已结束」，刷新前后不一致。
    """
    settled = "verdict" in c or "result" in c or "error" in c
    return {**{k: v for k, v in c.items() if k != "error"},
            "result": (c.get("result") or c.get("error") or "")[:1200],
            "verdict": c.get("verdict") or ("success" if settled else "interrupted"),
            "duration_ms": c.get("duration_ms", 0),
            "ok": 0 if c.get("error") else 1}


@router.get("/agent/config")
def get_config():
    return {**_CONFIG, "sandbox": _sandbox()}


@router.patch("/agent/config")
def patch_config(body: dict, request: Request):
    import math
    require(current_user(request), "config")
    allowed = {"max_turns": int, "max_seconds": float, "max_plan_depth": int,
               "max_reflection_rounds": int, "auto_correct": bool,
               "parallel_tools": bool, "top_tools": int}
    changed = {}
    for k, caster in allowed.items():
        if k in body:
            raw = body[k]
            try:
                if caster is bool:
                    if isinstance(raw, bool):
                        v: object = raw
                    elif isinstance(raw, (int, float)) and raw in (0, 1):
                        v = bool(raw)
                    elif isinstance(raw, str) and raw.strip().lower() in ("true", "1", "yes", "on"):
                        v = True
                    elif isinstance(raw, str) and raw.strip().lower() in ("false", "0", "no", "off"):
                        v = False
                    else:
                        raise ValueError("invalid bool")
                else:
                    v = caster(raw)
            except Exception:
                raise err("VALIDATION_ERROR", f"{k} 取值非法") from None
            if k in ("max_turns", "max_plan_depth", "max_reflection_rounds", "top_tools") and int(v) < 1:  # type: ignore[arg-type]
                raise err("VALIDATION_ERROR", f"{k} 必须 ≥ 1")
            if k == "max_seconds":
                fv = float(v)  # type: ignore[arg-type]
                if not math.isfinite(fv) or fv < 5.0 or fv > 7200.0:
                    raise err("VALIDATION_ERROR", "max_seconds 必须在 5 ~ 7200 秒之间")
                v = fv
            _CONFIG[k] = v
            changed[k] = v
    return {"ok": True, "changed": changed, "config": {**_CONFIG}}


def _build_agent_capture_text(reply: str, seen_calls: dict, sub_agents: dict) -> str:
    """为全局经验沉淀判定拼接紧凑的工具执行与反思摘要，帮助判定器识别踩坑/改参/成功基线。"""
    lines: list[str] = []
    for c in list(seen_calls.values())[:10]:
        nm = c.get("tool") or c.get("name") or ""
        if not nm or nm in ("create_plan", "update_plan", "load_tools", "read_skill"):
            continue
        ok = c.get("ok")
        status = "成功" if ok else ("失败" if ok is False else "执行")
        args_s = json.dumps(c.get("args") or {}, ensure_ascii=False)[:120]
        extra = ""
        if ok is False and c.get("error"):
            extra = f"（错误：{str(c.get('error'))[:80]}）"
        lines.append(f"- {nm}({args_s}) -> {status}{extra}")
    for sa in list(sub_agents.values())[:4]:
        sa_name = sa.get("name") or sa.get("agent_id") or "子智能体"
        for c in list((sa.get("_seen") or {}).values())[:6]:
            nm = c.get("tool") or c.get("name") or ""
            if not nm or nm in ("create_plan", "update_plan", "load_tools", "read_skill"):
                continue
            status = "成功" if c.get("ok") else ("失败" if c.get("ok") is False else "执行")
            lines.append(f"- [{sa_name}] {nm} -> {status}")
    if not lines:
        return reply
    digest = "\n".join(lines[:14])[:600]
    return f"{reply}\n\n[本轮工具执行摘要]\n{digest}"


@router.post("/agent/run")
async def run(body: dict, request: Request):
    """运行智能体循环，SSE 返回事件流。

    body:
        session_id  会话 id（不传则新建）
        message     用户输入（必填）
        model_id    可选，模型配置中心的模型 id（llm_model 表）
        agent_id    可选，指定注册表中的智能体（不传=总调度，若存在）
        model       可选，直接指定服务商侧模型名（老参数，兼容保留）
        sandbox     可选，true 时不真调 GridStar
    """
    cu = current_user(request)
    from ..services import document_loader
    pub_atts, doc_block, vision_parts = document_loader.resolve_turn_attachments(body.get("attachments"))
    message = (body.get("message") or "").strip()
    if not message and not pub_atts:
        raise err("VALIDATION_ERROR", "message 不能为空")
    if not message and pub_atts:
        names = "、".join(a.get("name", "附件") for a in pub_atts[:3])
        message = f"请查看并分析附件：{names}"

    sid = body.get("session_id") or uid("muy")
    cfg = {**_CONFIG}
    sandbox = bool(body.get("sandbox")) or _sandbox()

    # 智能体选择：显式 agent_id 优先；不传则用启用中的总调度（若有）。
    from ..services import agent_registry
    agent = None
    if body.get("agent_id"):
        agent = agent_registry.get_agent(body["agent_id"])
        if not agent:
            raise err("NOT_FOUND", f"智能体不存在：{body['agent_id']}")
        if not agent.get("enabled"):
            raise err("VALIDATION_ERROR", f"智能体已停用：{agent['name']}")
    else:
        agent = agent_registry.dispatcher()

    session = sess_mod.AgentSession.load_or_create(
        sid, title=message[:30], owner=cu["name"], max_depth=cfg["max_plan_depth"])
    reflection = refl_mod.ReflectionLoop(
        enabled=True, max_rounds=cfg["max_reflection_rounds"], auto_correct=cfg["auto_correct"])
    executor = tool_exec.ToolExecutor(
        reflection, parallel_enabled=cfg["parallel_tools"], session_id=sid, sandbox=sandbox)

    # B2：显式落用户消息（与 RAG 路线同构），刷新后对话列表能还原本轮提问
    agent_name = (agent or {}).get("name", "") or "OrchestratorAgent"
    run_started = now()
    att_meta_json = json.dumps({"attachments": pub_atts}, ensure_ascii=False) if pub_atts else "{}"
    user_seq = _accept_user_message(sid, message, agent_name, meta_json=att_meta_json)
    session.user_persisted = True   # 告诉 persist 别再写一遍这条 user
    session.persisted_user_text = message   # 按内容精确认领，避免误跳循环内部注入的 user 提示

    # B4：解析本轮实际使用的模型，供 done 帧的 message.meta 与 RAG 侧对齐
    model_meta = {"model": body.get("model") or "", "model_label": "",
                  "model_id": body.get("model_id") or ""}
    try:
        from ..services import llm_config
        mc = llm_config.resolve(body.get("model_id") or (agent or {}).get("model_id") or None,
                                kind="chat")
        model_meta = {"model": body.get("model") or mc.get("model", ""),
                      "model_label": mc.get("label", ""),
                      "model_id": mc.get("model_id", "")}
    except Exception:
        pass

    events.publish("agent.run.started", {"session_id": sid, "message": message[:200],
                                         "sandbox": sandbox}, producer="AgentLoop")

    # v3.49 问题1：把智能体循环与 HTTP 响应解耦。Phase 2 加固：同会话互斥防并发写坏消息/计划，
    # 有界队列防慢消费者 OOM，绑定 run_id 与取消回调支持主动取消及删会话联动终止。
    run_id = chat_runs.try_start(
        sid, route="agent", message=message, agent_name=agent_name, sandbox=sandbox,
    )
    if run_id is None:
        raise err("TASK_STATE_INVALID", "当前会话已有智能体任务正在执行，请等待完成或先取消")
    # P0-6：run_id 透传到工具审计，串联逐轮 trace 与工具调用
    executor.run_id = run_id
    queue: asyncio.Queue = asyncio.Queue(maxsize=512)
    _SENTINEL = object()
    alive = True   # 消费者是否仍在；断连后置 False，pump 不再入队但继续跑完
    cancelled = False
    finished_published = False

    def _q_put(frame, critical: bool = False) -> None:
        if not alive and not critical:
            return
        if queue.full():
            try:
                queue.get_nowait()  # 慢消费者丢最旧非终态帧，防 OOM
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(frame)
        except asyncio.QueueFull:
            pass

    async def pump():
        nonlocal cancelled, finished_published

        def emit_ev(ev_obj: dict, critical: bool = False):
            chat_runs.record_event(sid, run_id, ev_obj)
            _q_put(_sse(ev_obj), critical=critical)

        # B4：首帧带 route，前端据此挂管道（RAG 路线不会有这一帧）
        emit_ev({"type": "session", "session_id": sid, "sandbox": sandbox,
                 "route": "agent", "user_seq": user_seq,
                 "agent_id": (agent or {}).get("agent_id", ""),
                 "agent_name": (agent or {}).get("name", "")})
        acc = ""            # 本轮对外正文（仅保留最终结论轮，中间轮过渡独白由 turn_reset 分离）
        last_acc = ""       # 兜底：若中途异常/暂停无最终正文，可回退最近一轮过渡说明
        ask_payload = None  # ask_user 时把它当结论落库，刷新后仍能看到待决问题
        kn_groups = None    # 知识命中分组：审计表里没有，单独记下供刷新重建管道
        done_ev = None      # B6：done 帧暂存，等 loop 真正跑完再落结论并下发
        seen_calls: dict = {}   # B6：本轮 SSE 观测到的调用（含不写审计表的内部工具）
        seen_skills: list = []  # B6：Skill 加载事件（同样不写审计表）
        # v3.28：子智能体过程。call_agent 不写审计表，子级工具审计又落在
        # 子会话 id 下（{sid}--{agent_id}），只查父 sid 的快照拿不到 →
        # 必须把 SSE 里观测到的 agent_call/sub_event/agent_result 单独收集，
        # 落进 meta.pipeline.sub_agents，刷新后才能重建子泳道。
        sub_agents: dict = {}   # call_id → {agent_id,name,task,calls,knowledge,skills,...}
        kb_sources: list[dict] = []
        mem_sources: list[dict] = []
        mem_seen_keys: set[tuple[str, str]] = set()

        def _add_mem_sources(items: list[dict] | None) -> None:
            for it in items or []:
                if not isinstance(it, dict):
                    continue
                k = (str(it.get("kind") or ""), str(it.get("title") or ""))
                if not k[1] or k in mem_seen_keys:
                    continue
                mem_seen_keys.add(k)
                mem_sources.append(it)
        # v3.28：事件序号。Skill / ask_user / call_agent 都不写审计表，
        # 回放时若按「工具遍历 + Skill 末尾追加」重建，Skill 会被排到最后，
        # 与实时的中间位置对不上（DOM 逐节点比对实测到）。给每条记录打 seq，
        # 前端按 seq 归并即可还原真实顺序。
        ev_seq = 0

        def _sub_bucket(cid: str, ev: dict) -> dict:
            return sub_agents.setdefault(cid or "sub", {
                "call_id": cid, "agent_id": ev.get("agent_id", ""),
                "name": ev.get("agent_name") or ev.get("name") or "子智能体",
                "task": "", "calls": [], "knowledge": {}, "skills": [],
                "ok": None, "turns": 0, "answer": "", "duration_ms": 0,
                "_seen": {}})
        # P0-5：写审批默认开启，仅显式传 false 才关闭。
        # 破坏性工具（Delete/Clear/Export…）即使关闭写审批仍由 loop 强制走审批。
        require_write_approval = bool(body.get("require_write_approval", True))

        async def _request_tool_approval(call_id: str, name: str, args: dict) -> dict:
            key = f"{sid}:{call_id}"
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            _PENDING_APPROVALS[key] = fut
            try:
                return await asyncio.wait_for(fut, timeout=600.0)
            except asyncio.TimeoutError:
                return {"approved": False, "args": args}
            finally:
                _PENDING_APPROVALS.pop(key, None)

        try:
            async for ev in agent_loop.run_agent_loop(
                message, session, executor, reflection,
                model=body.get("model") or "",
                model_id=body.get("model_id") or "",
                agent=agent,
                max_turns=cfg["max_turns"], max_seconds=cfg["max_seconds"],
                max_depth=cfg["max_plan_depth"], top_tools=cfg["top_tools"],
                enable_thinking=bool(body.get("enable_thinking")),
                doc_context=doc_block,
                vision_images=vision_parts,
                # P0-5：始终提供审批回调，破坏性工具在 loop 内强制走审批；
                # require_write_approval 作为「普通写操作是否需审批」的开关传入。
                approval_callback=_request_tool_approval,
                require_write_approval=require_write_approval,
                run_id=run_id,
            ):
                et = ev.get("type")
                if et == "text_chunk":
                    acc += ev.get("delta", "")
                elif et == "turn_reset":
                    if acc.strip():
                        last_acc = acc.strip()
                    acc = ""
                elif et == "ask_user":
                    ask_payload = ev
                    # ask_user 是内部工具，不写审计表；登记成一条调用，
                    # 刷新后管道里「等待你的决定」这个节点才不会消失。
                    # （原先这段写在下方第二个 elif et=="ask_user" 里，
                    #  同链重复分支永远不可达 → 节点必丢，现合并到此处。）
                    ev_seq += 1
                    seen_calls.setdefault(ev.get("id") or "ask-user", {
                        "id": ev.get("id") or "ask-user", "name": "ask_user",
                        "args": {"question": ev.get("question", ""),
                                 "options": ev.get("options") or []},
                        "turn": ev.get("turn", 0), "seq": ev_seq,
                        "result": ev.get("question", ""), "verdict": "waiting_user",
                        "duration_ms": 0})
                elif et == "knowledge":
                    g = ev.get("groups") or {}
                    if ev.get("source") == "memory":
                        if g:
                            _add_mem_sources([{
                                "kind": "param" if "param" in g else "experience",
                                "id": "",
                                "title": f"主动召回长期记忆（{sum(int(v or 0) for v in g.values())} 条）",
                                "scope": "长期记忆库",
                                "domain": "",
                                "text": str(ev.get("message") or "")[:800],
                            }])
                    else:
                        if g:
                            kn_groups = kn_groups or {}
                            for gk, gv in g.items():
                                if gv:
                                    kn_groups[gk] = max(int(kn_groups.get(gk) or 0), int(gv))
                        for src in ev.get("sources") or []:
                            if isinstance(src, dict) and len(kb_sources) < 16:
                                kb_sources.append(src)
                elif et == "memory":
                    _add_mem_sources(ev.get("sources"))
                elif et == "tool_call":
                    # 按出现顺序登记，回放顺序才与实时管道一致
                    ev_seq += 1
                    seen_calls[ev.get("id")] = {"id": ev.get("id"), "name": ev.get("name"),
                                                "args": ev.get("args") or {},
                                                "turn": ev.get("turn", 0), "seq": ev_seq}
                elif et == "tool_result":
                    rec = seen_calls.setdefault(ev.get("id"), {"id": ev.get("id"),
                                                               "name": ev.get("name"),
                                                               "turn": ev.get("turn", 0)})
                    rec.update({"result": ev.get("result") or "", "error": ev.get("error"),
                                "verdict": ev.get("verdict", "success"),
                                "duration_ms": ev.get("duration_ms", 0)})
                elif et == "agent_call":
                    ev_seq += 1
                    b = _sub_bucket(ev.get("id", ""), ev)
                    b["task"] = ev.get("task", "")
                    b["turn"] = ev.get("turn", 0)
                    b["seq"] = ev_seq
                elif et == "sub_event":
                    # 子循环内部事件：按与父级完全相同的口径登记，
                    # 保证刷新后子泳道的节点数/顺序/状态与实时一致。
                    b = _sub_bucket(ev.get("call_id", ""), ev)
                    se = ev.get("event") or {}
                    st = se.get("type")
                    if st == "knowledge":
                        sg = se.get("groups") or {}
                        if sg and se.get("source") != "memory":
                            b["knowledge"] = b.get("knowledge") or {}
                            for gk, gv in sg.items():
                                if gv:
                                    b["knowledge"][gk] = max(int(b["knowledge"].get(gk) or 0), int(gv))
                        elif sg and se.get("source") == "memory":
                            _add_mem_sources([{
                                "kind": "param",
                                "id": "",
                                "title": f"{b.get('name', '子智能体')}召回记忆（{sum(int(v or 0) for v in sg.values())} 条）",
                                "scope": "子智能体记忆召回",
                                "domain": "",
                                "text": str(se.get("message") or "")[:600],
                            }])
                    elif st == "memory":
                        _add_mem_sources(se.get("sources"))
                    elif st == "skill":
                        b["_seq"] = b.get("_seq", 0) + 1
                        b["skills"].append({"name": se.get("name") or "Skill",
                                            "phase": se.get("phase") or "已加载",
                                            "summary": se.get("summary") or se.get("message") or "",
                                            "turn": se.get("turn", 0), "seq": b["_seq"]})
                    elif st == "tool_call":
                        b["_seq"] = b.get("_seq", 0) + 1
                        b["_seen"][se.get("id")] = {"id": se.get("id"), "name": se.get("name"),
                                                    "args": se.get("args") or {},
                                                    "turn": se.get("turn", 0), "seq": b["_seq"]}
                    elif st == "tool_result":
                        rec = b["_seen"].setdefault(se.get("id"), {
                            "id": se.get("id"), "name": se.get("name"),
                            "turn": se.get("turn", 0)})
                        rec.update({"result": se.get("result") or "", "error": se.get("error"),
                                    "verdict": se.get("verdict", "success"),
                                    "duration_ms": se.get("duration_ms", 0)})
                elif et == "agent_result":
                    b = _sub_bucket(ev.get("id", ""), ev)
                    b.update({"ok": ev.get("ok", True), "turns": ev.get("turns", 0),
                              "answer": (ev.get("answer") or "")[:4000],
                              "duration_ms": ev.get("duration_ms", 0),
                              "session_id": ev.get("session_id", ""),
                              "result_object": ev.get("result_object")})
                elif et == "skill":
                    # Skill 加载与知识检索一样：不是工具调用、不写审计表，
                    # 单独记下供刷新重建管道（否则刷新后虚线 Skill 节点消失）。
                    ev_seq += 1
                    seen_skills.append({"name": ev.get("name") or "Skill",
                                        "phase": ev.get("phase") or "已加载",
                                        "summary": ev.get("summary") or ev.get("message") or "",
                                        "turn": ev.get("turn", 0), "seq": ev_seq})
                # B6（v3.27）：done 帧**先不落地、先不下发**。
                # 原因：loop 的 ask_user / 反思超限分支是「persist → yield done → return」，
                # 此刻本轮最后几条 assistant/tool 还没进 history，也就还没写进
                # chat_message 与审计视图。若在这里就取 _pipeline_snapshot，
                # 会漏掉最后一轮工具（实测实时 4 工具、刷新只剩 2），
                # B5 的 `seq < 结论seq` 上界也会漏标后落的阶段发言。
                # 正确时序：等生成器自然结束 → finally 里 persist → 再取快照落结论。
                if et == "done":
                    done_ev = ev
                    continue
                emit_ev(ev)
        except asyncio.CancelledError:
            cancelled = True
            emit_ev({"type": "done", "stop_reason": "cancelled", "turns": 0}, critical=True)
        except Exception as exc:
            emit_ev({"type": "error", "code": "agent_error",
                     "message": f"{type(exc).__name__}: {exc}", "retryable": True})
        finally:
            # 只要会话未被删除，即使中途停止或出错也落盘已执行的历史，防止切走回来变空白
            sess_alive = False
            try:
                sess_alive = one("SELECT 1 FROM chat_session WHERE session_id=?", (sid,)) is not None
            except Exception:
                sess_alive = False
            if sess_alive:
                try:
                    await asyncio.to_thread(session.persist)
                except Exception as exc:
                    logger.warning("智能体 history 落库失败：%s", exc)

        # ---- loop 已结束且 history 全部落库，此刻落结论 + 补发 done ----
        # 断连时 alive=False，emit 不再入队，但结论照常落库（切回/刷新可见）。
        # 若中途取消或异常但已产出部分正文/管道调用，且会话仍存在，同样落库保留现场，
        # 避免用户明明已看到回复和管道、切去新建会话再回来却变成空白。
        try:
            has_pipeline = bool(seen_calls or sub_agents or kn_groups or seen_skills)
            reply = acc.strip()
            if not reply and ask_payload:
                opts = ask_payload.get("options") or []
                reply = ask_payload.get("question", "") + \
                    ("\n\n可选项：" + " / ".join(opts) if opts else "")
            if not reply and last_acc and not cancelled:
                reply = last_acc
            if not reply and has_pipeline:
                reply = "（本轮已停止，以上为已执行的管道调用过程。）" if cancelled else "（本轮已完成工具调用，过程见上方执行管道。）"

            should_persist = sess_alive and bool(reply or has_pipeline) and (
                done_ev is not None or cancelled or bool(reply)
            )
            if should_persist:
                eff_done = done_ev or {
                    "type": "done",
                    "stop_reason": "cancelled" if cancelled else "error",
                    "turns": 0,
                    "usage": {},
                    "elapsed_ms": 0,
                }
                if reply:
                    meta = {**model_meta, "route": "agent", "sandbox": sandbox,
                            "turns": eff_done.get("turns", 0), "usage": eff_done.get("usage", {}),
                            "latency_ms": eff_done.get("elapsed_ms", 0),
                            "stop_reason": eff_done.get("stop_reason", ""),
                            "sources": kb_sources[:12],
                            "memory_sources": mem_sources[:12],
                            "pipeline": {**_pipeline_snapshot(sid, user_seq, run_started,
                                                              seen=list(seen_calls.values())),
                                         "knowledge": kn_groups or {},
                                         "skills": seen_skills,
                                         # v3.28：子智能体过程快照（calls 按 SSE 顺序，
                                         # 与前端实时子泳道逐节点对齐）。_seen 是内部索引，不外泄。
                                         "sub_agents": [
                                             {**{k: v for k, v in b.items()
                                                 if k not in ("_seen", "_seq")},
                                              "calls": [_sub_call_row(c)
                                                        for c in list(b["_seen"].values())[:40]]}
                                             for b in sub_agents.values()]}}
                    try:
                        eff_done = {**eff_done, "message": await asyncio.to_thread(
                            _persist_agent_reply, sid, reply, agent_name, meta, user_seq)}
                        # 智能体模式同步提取本轮关键参数与决策写入 session_memory（补齐只读不写的断链）
                        from ..services import chat_memory
                        await asyncio.to_thread(chat_memory.extract_and_store, sid, message, reply)
                    except Exception as exc:
                        logger.warning("智能体结论落库失败：%s", exc)
                if not cancelled and done_ev is not None:
                    emit_ev(eff_done, critical=True)
                    finished_published = True
                    events.publish("agent.run.finished",
                                   {"session_id": sid, "turns": eff_done.get("turns"),
                                    "stop_reason": eff_done.get("stop_reason")}, producer="AgentLoop")
                    # 智能体正常完成任务后异步触发全局经验/知识沉淀判定（不阻塞最终回复下发；沙箱/暂停/异常跳过）
                    _sr = eff_done.get("stop_reason") or ""
                    if (not sandbox and reply and not ask_payload
                            and _sr not in ("waiting_user", "error", "cancelled")):
                        _judge_reply = _build_agent_capture_text(reply, seen_calls, sub_agents)
                        _submitter = cu.get("name") or "system"

                        async def _run_capture_judge(
                            _sid: str = sid, _msg: str = message, _ag: str = agent_name,
                            _rep: str = _judge_reply, _sub: str = _submitter,
                        ) -> None:
                            try:
                                from ..services import capture_judge
                                await asyncio.to_thread(
                                    capture_judge.judge, _sid, _msg, _ag,
                                    reply=_rep, submitter=_sub, source="智能体对话沉淀",
                                )
                            except Exception as exc:
                                logger.warning("智能体经验沉淀判定失败：%s", exc)

                        _jt = asyncio.create_task(_run_capture_judge())
                        _BG_TASKS.add(_jt)
                        _jt.add_done_callback(_BG_TASKS.discard)
        except Exception as exc:
            logger.warning("智能体收尾失败：%s", exc)
        finally:
            # 退出前兜底回收本会话残留的待审批 Future，杜绝取消/异常后悬挂内存引用
            stale_keys = [k for k in list(_PENDING_APPROVALS) if k.startswith(f"{sid}:")]
            for k in stale_keys:
                fut = _PENDING_APPROVALS.pop(k, None)
                if fut is not None and not fut.done():
                    fut.cancel()
            chat_runs.finish(sid, run_id)
            if not finished_published:
                events.publish("agent.run.finished",
                               {"session_id": sid, "turns": 0,
                                "stop_reason": "cancelled" if cancelled else "error"}, producer="AgentLoop")
            _q_put(_SENTINEL, critical=True)

    task = asyncio.create_task(pump())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    chat_runs.set_cancel(sid, run_id, task.cancel)

    async def consumer():
        nonlocal alive
        try:
            while True:
                frame = await queue.get()
                if frame is _SENTINEL:
                    break
                yield frame
        finally:
            # 客户端断连/消费结束：pump 仍在后台跑完并落库，只是不再往队列写
            alive = False

    return StreamingResponse(consumer(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/agent/stream/{sid}")
async def attach_stream(sid: str):
    """断点续接/旁路订阅进行中的会话流（解决刷新、切页或从副驾驶跳入问答页时看不到实时进度）。"""
    info, backlog, sub_q, unsub = chat_runs.subscribe(sid)
    if info is None or sub_q is None:
        async def _done_only():
            yield _sse({"type": "done", "stop_reason": "already_done", "session_id": sid})
        return StreamingResponse(_done_only(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def _stream():
        try:
            for ev in backlog:
                yield _sse(ev)
            while True:
                try:
                    ev = await asyncio.wait_for(sub_q.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if ev is None:
                    break
                yield _sse(ev)
        finally:
            unsub()

    return StreamingResponse(_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/agent/cancel/{sid}")
def cancel_run(sid: str, request: Request):
    """主动取消正在运行的智能体/流式对话任务。"""
    current_user(request)
    hit = chat_runs.cancel(sid)
    if hit:
        events.publish("agent.run.cancelled", {"session_id": sid}, producer="AgentLoop")
    return {"ok": True, "session_id": sid, "cancelled": hit}


@router.get("/agent/plan/{sid}")
def get_plan(sid: str):
    row = one("SELECT * FROM agent_plan WHERE session_id=?", (sid,))
    if not row:
        return {"session_id": sid, "plan": None, "done": 0, "total": 0}
    try:
        plan = json.loads(row.get("plan_json") or "null")
    except Exception:
        plan = None
    return {"session_id": sid, "plan": plan, "title": row.get("title"),
            "done": row.get("done", 0), "total": row.get("total", 0),
            "updated_at": row.get("updated_at")}


@router.delete("/agent/plan/{sid}")
def clear_plan(sid: str, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    execute("DELETE FROM agent_plan WHERE session_id=?", (sid,))
    return {"ok": True}


@router.get("/agent/checkpoints/{sid}")
def list_ck(sid: str):
    return {"items": checkpoint.list_checkpoints(sid)}


@router.post("/agent/restore")
def restore(body: dict, request: Request):
    cu = current_user(request)
    require(cu, "knowledge_write")
    sid = body.get("session_id") or ""
    if not sid:
        raise err("VALIDATION_ERROR", "session_id 不能为空")
    session = sess_mod.AgentSession.load_or_create(sid, owner=cu["name"])
    res = checkpoint.restore(session, body.get("ck_id") or "")
    if not res["ok"]:
        raise err("NOT_FOUND", res["message"])
    return res


@router.get("/agent/calls/{sid}")
def calls(sid: str, limit: int = 100):
    rows = query("SELECT * FROM agent_tool_call WHERE session_id=? "
                 "ORDER BY created_at DESC LIMIT ?", (sid, min(limit, 500)))
    for r in rows:
        try:
            r["args"] = json.loads(r.get("args_json") or "{}")
        except Exception:
            r["args"] = {}
    return {"items": rows, "total": len(rows)}


@router.post("/agent/tool-approvals/{sid}/{call_id}")
async def resolve_tool_approval(sid: str, call_id: str, body: dict, request: Request):
    """提交写操作工具执行前审批结果（批准/修改参数/记住默认偏好/拒绝跳过）。"""
    current_user(request)
    key = f"{sid}:{call_id}"
    fut = _PENDING_APPROVALS.get(key)
    if fut is None or fut.done():
        raise err("NOT_FOUND", "该工具审批已过期或不存在")
    fut.set_result({
        "approved": bool((body or {}).get("approved")),
        "args": (body or {}).get("args") if isinstance((body or {}).get("args"), dict) else None,
        "remember": bool((body or {}).get("remember")),
    })
    return {"ok": True, "session_id": sid, "call_id": call_id}


@router.get("/agent/tool-param-memory")
def list_tool_param_memory():
    from ..services import tool_memory
    return {"items": tool_memory.catalog()}


@router.delete("/agent/tool-param-memory/{tool_name}")
def delete_tool_param_memory(tool_name: str, request: Request):
    require(current_user(request), "memory_write")
    from ..services import tool_memory
    deleted = tool_memory.delete_tool(tool_name)
    return {"ok": True, "tool": tool_name, "deleted": deleted}


@router.get("/agent/capabilities")
def caps(q: str = "", top_tools: int = 16):
    """给编排画布/前端用的实时能力清单（与对话内注入同源）。"""
    d = capability.discover(q, top_tools=top_tools, top_skills=5)
    return {"tools": d["tools"], "tool_total": d["tool_total"],
            "remote_tools": d["remote_tools"], "remote_total": d["remote_total"],
            "skills": d["skills"], "matched_skills": d["matched_skills"],
            "categories": d["categories"], "degraded": d["degraded"], "live": True}
