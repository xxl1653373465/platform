from __future__ import annotations
import json, re
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from ..core.security import current_user
from ..core.config import DEMO_DIR
from ..core.db import query, one, execute, now, uid, transaction
from ..core.errors import err
from ..core import events
from ..repo import chat_repo
from ..services import llm, capture_judge, mesh_engine, chat_runs, document_loader
from ..services.knowledge import retrieve
from ..services.scene import detect_scene

router = APIRouter(prefix="/api/v1", tags=["chat"])

AGENTS = ["OrchestratorAgent", "CADAgent", "WatertightAgent", "SegmentAgent", "SurfaceMeshAgent", "AnisoAgent", "QualityAgent"]
SYSTEM = ("你是 CFD 网格生成平台的编排智能体 OrchestratorAgent。回答要简洁、可执行，优先引用检索到的知识库依据；"
          "涉及 8 阶段网格流程时给出阶段顺序与闸门。不要编造工具已执行的结果。")


def _session(sid: str) -> dict:
    s = one("SELECT * FROM chat_session WHERE session_id=?", (sid,))
    if not s:
        raise err("NOT_FOUND", "会话不存在")
    return s


def _msg(m: dict) -> dict:
    try:
        meta = json.loads(m.get("meta") or "{}")
    except Exception:
        meta = {}
    return {**m, "meta": meta}


@router.post("/chat/sessions")
def create_session(body: dict, request: Request):
    cu = current_user(request)
    sid = uid("muy")
    execute("INSERT INTO chat_session(session_id,title,agent,task_id,created_at,updated_at,owner) VALUES(?,?,?,?,?,?,?)",
            (sid, body.get("title", "新会话"), body.get("agent", "OrchestratorAgent"), body.get("task_id", ""), now(), now(), cu["name"]))
    return {"session_id": sid}


@router.get("/chat/sessions")
def sessions(task_id: str = ""):
    # 子智能体的内部会话 id 形如 `{sid}--{agent_id}`（loop.call_agent 建的），
    # 它只是还原 LLM 上下文的载体，不是用户的一次对话。混进列表会造成两个可见故障：
    #   ① 侧栏出现「## 子任务：…」这种看不懂的条目；
    #   ② 子会话跑得比父会话久 → updated_at 更新 → 排在第一位，
    #      用户从别的页切回 #/chat（不带 session 参数）就落到子会话上，
    #      表现为「当前会话的消息和管道都不见了」。
    # 用户会话 id 是 `muy`+hex，永远不含 `--`，据此排除即可。
    sql = "SELECT * FROM chat_session WHERE session_id NOT LIKE '%--%'"; args = []
    if task_id:
        sql += " AND task_id=?"; args.append(task_id)
    sql += " ORDER BY updated_at DESC LIMIT 30"
    rows = query(sql, args)
    # v3.49 问题1：会话状态徽章 —— 进行中 / 待确认 / 已结束，一眼可辨。
    # 进行中：chat_runs 内存登记（流式回答尚未落库，无法从 DB 推断；断连后台跑完仍算进行中）。
    # 待确认：最近一条可见 assistant 结论 stop_reason=waiting_user（智能体在等用户决定）。
    # 已结束：其余。
    sids = [r["session_id"] for r in rows]
    waiting = set()
    if sids:
        ph = ",".join("?" * len(sids))
        # 窗口函数每会话只取最新 1 条可见 assistant 消息的 stop_reason，
        # 不再把 30 个会话的全部历史与巨型 meta.pipeline 搬进 Python 内存。
        arows = query(
            f"""SELECT session_id, stop_reason FROM (
                    SELECT session_id,
                           json_extract(meta, '$.stop_reason') AS stop_reason,
                           ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY seq DESC) AS rn
                    FROM chat_message
                    WHERE role='assistant'
                      AND session_id IN ({ph})
                      AND TRIM(COALESCE(content,''))<>''
                      AND COALESCE(json_extract(meta,'$.internal'),0)=0
                      AND COALESCE(json_extract(meta,'$.superseded'),0)=0
                ) WHERE rn=1""",
            sids,
        )
        for a in arows:
            if a.get("stop_reason") == "waiting_user":
                waiting.add(a["session_id"])
    for r in rows:
        s = r["session_id"]
        r["status"] = "running" if chat_runs.is_running(s) else ("pending" if s in waiting else "done")
    return {"items": rows}


@router.get("/chat/sessions/{sid}/messages")
def messages(sid: str, include_tools: int = 0):
    """会话消息列表。

    B1（v3.27）：智能体模式会把 role=tool 的工具回执、以及带 tool_calls 的
    assistant 空壳（content=''）写进 chat_message，用于还原 LLM 上下文。
    这些行对「人看的对话」没有意义，全量返回会让前端渲染一堆空气泡。
    另外 loop 为还原 LLM 上下文，会把「自动续跑提示」「内部工具回执」按
    OpenAI 协议以 role=user 注入（meta.internal=true）——它们是内部上下文，
    不是用户发言，同样必须排除，否则问答页会把它们渲染成用户气泡。

    B5（v3.27）：智能体每轮的阶段性发言（meta.superseded=true）也被排除 ——
    最终结论本身就是这些片段的拼接，实时流式只渲染一个累积气泡，
    默认口径必须与之一致，否则刷新后同一段话会出现两遍。

    默认只返回 user/assistant、正文非空、非内部上下文、未被完整结论取代的行；
    调试/审计需要全量时传 ?include_tools=1 走原口径，一行不改。
    """
    _session(sid)
    if include_tools:
        rows = query("SELECT * FROM chat_message WHERE session_id=? ORDER BY seq", (sid,))
    else:
        rows = query("SELECT * FROM chat_message WHERE session_id=? "
                     "AND role IN ('user','assistant') AND TRIM(COALESCE(content,''))<>'' "
                     "AND COALESCE(json_extract(meta,'$.internal'),0)=0 "
                     "AND COALESCE(json_extract(meta,'$.superseded'),0)=0 "
                     "ORDER BY seq", (sid,))
    return {"items": [_msg(m) for m in rows]}


@router.get("/chat/sessions/{sid}/summary")
def summary(sid: str):
    rows = query("SELECT * FROM chat_message WHERE session_id=? ORDER BY seq DESC LIMIT 2", (sid,))
    return {"items": [_msg(m) for m in reversed(rows)]}


@router.delete("/chat/sessions/{sid}")
def delete_session(sid: str, request: Request):
    """删除历史会话（用户口径：「历史会话应该可以选择删除，不然就会一直存在」）。

    一并清理该会话的全部派生数据：消息、会话记忆、沉淀卡、智能体计划/断点/工具审计。
    子智能体独立会话 id 形如 `{sid}--{agent_id}`，用前缀匹配一并删除，避免留孤儿。
    进行中的运行登记（chat_runs）也同步移除，防止徽章残留「进行中」。
    """
    cu = current_user(request)
    row = _session(sid)
    owner = (row.get("owner") or "").strip()
    is_owner = bool(owner) and owner in (cu.get("name"), cu.get("user_id"))
    if not (is_owner or cu.get("permissions", {}).get("user_admin") or (not owner and cu.get("permissions", {}).get("knowledge_write"))):
        raise err("PERMISSION_DENIED", "无权删除他人会话或当前角色为只读")
    # 先取消进行中的后台任务（智能体 pump / RAG 流线程），防止删会话后继续往已删会话写消息
    chat_runs.cancel(sid)
    for p, op in ((sid, "="), (sid + "--%", " LIKE ")):
        for tbl in ("chat_message", "session_memory", "capture_card",
                    "agent_plan", "agent_checkpoint", "agent_tool_call",
                    "agent_note", "agent_turn_trace", "chat_session"):
            execute(f"DELETE FROM {tbl} WHERE session_id{op}?", (p,))
    events.publish("chat.session.deleted", {"session_id": sid, "title": row.get("title")},
                   producer="Chat")
    return {"ok": True, "session_id": sid}


def _detect_scene(text: str) -> dict:
    """场景识别转调平台唯一权威实现 services/scene.py。

    保留本函数名是为了不改动下方调用点；口径与智能体模式路线完全一致，
    新增领域同义词只需改 services/scene.py 一处，两条路线同时生效。
    """
    return detect_scene(text)


def _maybe_create_task(content: str, cu: dict) -> dict | None:
    if not re.search(r"(做|生成|建).{0,8}(网格|mesh)", content) and not re.search(r"导弹.{0,10}网格", content):
        return None
    if re.search(r"不要|别|取消|先不", content):
        return None
    m = re.search(r"Ma\s*([0-9.]+)", content)
    # 单目录自包含架构：默认使用项目内 data/demo/missile.iges（也可通过 GS_ROOT 指向外部数模）
    path = str(DEMO_DIR / "missile.iges")
    params = {"title": f"导弹 Ma{m.group(1) if m else '6'} 网格生成 · 对话创建",
              "model_path": path, "pipeline": "missile", "target_size": 0.05, "sandbox": True}
    if "加密" in content:
        params["target_size"] = 0.04
    return mesh_engine.create_task(params, cu["name"], source="chat")


def _resolve_agent(agent_id: str) -> dict | None:
    """v3.22 #68：把「工具与服务 → 智能体注册表」里新增的智能体接进问答。

    用户口径：「我在工具服务这里面新增智能体了以后，那我在智能问答应该是可以看到他也可以选择他的」。
    以前 chat 的 agent 只是一个写死的名字字符串（AGENTS 常量），选了也不影响任何行为。
    现在下拉里给的是真实 agent_id，这里查注册表拿到人设/挂载/绑定模型。
    查不到就返回 None → 完全退回原行为（旧的 7 个拓扑 Agent 名仍能选，不破坏兼容）。
    """
    if not agent_id:
        return None
    try:
        from ..services import agent_registry
        a = agent_registry.get_agent(agent_id)
        return a if a and a.get("enabled") else None
    except Exception:
        return None


def _build_context(content: str, agent: dict | None = None) -> dict:
    """构建一轮问答的全部上下文：RAG + 记忆 + 能力发现 + 场景化知识注入。

    v3.21 抽成公共函数：非流式 send() 与流式 send_stream() **共用这一份**，
    避免两条路线各自维护一套检索/注入口径而慢慢漂移。
    这里只做「取数据 + 拼 prompt」，不调用 LLM、不写库。

    v3.22 新增 agent 参数（可选）：选中注册表里的智能体时，
    能力清单按它的挂载白名单裁剪（复用 agent_registry.filter_caps，
    与 agent/loop.py 真实执行同一份代码），并把人设拼进 prompt。
    不传 = 原行为一字不变。

    v3.26 知识门控：不再无条件检索。gate.decide() 三级决策（skip/fts_probe/full），
    按场景定位库，检索后 filter_items 过滤低相关度片段。
    """
    from ..services.knowledge import gate
    from ..services import agent_registry as _ag_reg
    decision = gate.decide(content, agent)
    action = decision["action"]
    kmode, klibs = _ag_reg.knowledge_scope(agent)
    no_kb_access = (kmode == "off") or (kmode == "mounted" and not klibs)
    rag_scope = list(klibs or []) if kmode == "mounted" else decision["scope"]

    # ---- 按决策与挂载权限执行检索 ----
    if no_kb_access:
        action = "skip"
        rag = {"query": content, "items": [], "degraded": [], "strategy": "no_mounted_libs",
               "reranked": False, "channels": {"fts": 0, "vector": 0}, "rrf_k": 60}
    elif action == "skip":
        rag = {"query": content, "items": [], "degraded": [], "strategy": "skipped",
               "reranked": False, "channels": {"fts": 0, "vector": 0}, "rrf_k": 60}
    elif action == "fts_probe":
        # 先只跑 FTS（零 embedding 开销）
        from ..services.knowledge.retrieve import _fts
        fts_hits = _fts(content, rag_scope)
        if fts_hits:
            # FTS 有命中 → 补做完整 hybrid（含向量）
            rag = retrieve.hybrid(content, rag_scope, decision["top_k"])
        else:
            rag = {"query": content, "items": [], "degraded": ["fts_probe_empty"],
                   "strategy": "fts_probe", "reranked": False,
                   "channels": {"fts": 0, "vector": 0}, "rrf_k": 60}
    else:  # full
        rag = retrieve.hybrid(content, rag_scope, decision["top_k"])

    # ---- 相关度过滤：防无关片段注入 prompt ----
    filtered_items, removed = gate.filter_items(rag["items"], action)
    rag["items"] = filtered_items
    rag["filtered_count"] = removed
    ctx = "\n".join(f"[{i+1}] {it['text'][:280]}" for i, it in enumerate(filtered_items))

    # ---- 来源可追溯：检索片段带上库名/领域，用户要知道答案来自哪个库 ----
    lib_map = {r["library_id"]: r for r in
               query("SELECT library_id,name,COALESCE(domain,'') AS domain FROM knowledge_library")}

    # ---- 记忆检索：统一复用 memory_recall（已发布参数/经验/任务台账 + 同义词 + 尊重 agent.memory_enabled）----
    mem_items: list[dict] = []
    if not agent or int(agent.get("memory_enabled", 1)):
        try:
            from ..services import memory_recall
            scene0 = decision.get("scene") or _detect_scene(content)
            dom = scene0.get("domain") or (agent or {}).get("domain", "")
            rec = memory_recall.recall(content, domain=dom, limit=3, published_only=True)
            for r in rec.get("param") or []:
                mem_items.append({"kind": "param", "id": r["id"], "title": r["key"],
                                  "text": f"{r['key']} = {r['value']}", "scope": r.get("scope") or ""})
            for r in rec.get("experience") or []:
                mem_items.append({"kind": "experience", "id": r["id"], "title": r["title"],
                                  "text": (r.get("statement") or "")[:200], "scope": r.get("scope") or ""})
            for r in (rec.get("ledger") or [])[:2]:
                lesson = (r.get("lesson") or r.get("result") or "").strip()[:180]
                rp = (r.get("reusable_params") or "").strip()[:100]
                txt = lesson + (f"（可复用参数：{rp}）" if rp else "")
                if txt:
                    mem_items.append({"kind": "ledger", "id": r.get("id") or r.get("task_id", ""),
                                      "title": f"任务 {r.get('task_id', '')}",
                                      "text": txt, "scope": r.get("domain") or ""})
        except Exception:
            mem_items = []
    mem_prompt = ""
    if mem_items:
        mem_prompt = "【记忆（参数/经验/台账，已发布）】\n" + "\n".join(
            f"(M{n+1}) {m['text']}" for n, m in enumerate(mem_items))

    # ---- 实时能力发现：新增的工具/Skill 立刻可见，删除的立刻消失 ----
    # 独立 try：能力发现失败不能阻断对话（解耦）。
    caps, cap_prompt = {}, ""
    try:
        from ..services import capability
        if agent:
            # 始终按智能体三路挂载模式裁剪（含 mounted + 空列表 = 0 工具 / 0 Skill）
            caps = _ag_reg.filter_caps(
                capability.discover(content, top_tools=500, top_skills=50), agent)
            caps["matched_skills"] = (caps.get("matched_skills") or [])[:3]
        else:
            caps = capability.discover(content, top_tools=12, top_skills=3)
        cap_prompt = capability.build_capability_prompt(caps)
    except Exception:
        caps, cap_prompt = {}, ""

    # ---- 场景化知识注入（双通道对齐）：非 skip 时同步检索 facets 条目（覆盖 chunk=0 的种子库）----
    kb_groups: dict = {}
    if action != "skip":
        try:
            from ..services.knowledge import facets
            scene = decision.get("scene") or _detect_scene(content)
            kr = facets.resolve_for(
                domain=scene.get("domain", ""), part=scene.get("part", ""),
                stage=scene.get("stage", ""), limit=3, query_text=content,
                library_ids=rag_scope,
            )
            kb_groups = {k: [{"title": e["title"], "summary": (e.get("summary") or "")[:200]}
                             for e in v] for k, v in kr["groups"].items() if v}
        except Exception:
            kb_groups = {}
    kb_prompt = ""
    if kb_groups:
        seg = []
        label = {"method": "处理方法", "experience": "经验教训", "param": "参数基线",
                 "gate": "闸门判据", "reference": "参考规范"}
        for k, arr in kb_groups.items():
            seg.append(f"【{label.get(k, k)}】" + "；".join(f"{x['title']}：{x['summary']}" for x in arr))
        kb_prompt = "【本场景知识库沉淀（按领域/部件/阶段检索）】\n" + "\n".join(seg)

    parts = [f"用户问题：{content}"]
    if cap_prompt:
        parts.append(cap_prompt)
    if kb_prompt:
        parts.append(kb_prompt)
    if mem_prompt:
        parts.append(mem_prompt)
    parts.append(f"知识库检索片段（可为空）：\n{ctx or '无'}")
    parts.append("请用中文回答；引用知识库片段在句末标注 [n]，引用记忆标注 (Mn)。")
    prompt = "\n\n".join(parts)
    return {"prompt": prompt, "rag": rag, "lib_map": lib_map, "mem_items": mem_items,
            "caps": caps, "kb_groups": kb_groups, "agent": agent,
            "rag_decision": decision}


def _system_prompt(agent: dict | None) -> str:
    """平台系统提示词 + 选中智能体的人设（v3.22 #68）。

    人设段复用 agent_registry.persona_prompt，与 agent/loop.py 同一份，
    保证「问答里选它」和「总调度委派它」看到的是同一个身份说明。
    """
    if not agent:
        return SYSTEM
    try:
        from ..services import agent_registry
        return SYSTEM + "\n" + agent_registry.persona_prompt(agent)
    except Exception:
        return SYSTEM


def _build_meta(c: dict, r: dict) -> dict:
    """把 LLM 返回 + 上下文组装成落库/回传用的 meta（流式与非流式共用）。"""
    rag, lib_map = c["rag"], c["lib_map"]
    caps = c["caps"]
    # B4（v3.27）：route 标明本轮走的哪条路线，前端气泡角标与刷新回放都读它
    return {"route": "rag",
            "model": r.get("model"), "model_label": r.get("label"), "model_id": r.get("model_id"),
            "latency_ms": r.get("latency_ms"), "usage": r.get("usage"),
            "sources": [{"chunk_id": i["chunk_id"], "library_id": i["library_id"],
                         "library_name": (lib_map.get(i["library_id"]) or {}).get("name", i["library_id"]),
                         "domain": (lib_map.get(i["library_id"]) or {}).get("domain", ""),
                         "score": i["score"], "text": i["text"][:180]} for i in rag["items"]],
            "memory_sources": c["mem_items"], "degraded": rag["degraded"],
            # 前端据此展示「本轮发现了哪些能力、引用了哪些知识」，可追溯
            "capabilities": {"tool_total": caps.get("tool_total", 0),
                             "remote_total": caps.get("remote_total", 0),
                             "skills": [s["name"] for s in caps.get("skills", [])],
                             "matched_skills": [{"name": s["name"], "evidence": s.get("evidence", [])}
                                                for s in caps.get("matched_skills", [])],
                             "live": caps.get("live", False)},
            "knowledge_groups": c["kb_groups"]}


def _persist_reply(sid: str, s: dict, content: str, agent: str, seq1: int,
                   reply: str, meta: dict, cu: dict, llm_error: str | None,
                   async_capture: bool = False) -> dict:
    """回答落库 + 建任务 + 智能沉淀判定 + 事件广播（流式与非流式共用收尾）。"""
    task = _maybe_create_task(content, cu)
    chips = []
    if task:
        chips.append({"label": f"已生成任务 {task['task_id']}", "status": "queued"})
        meta["task_id"] = task["task_id"]
        chips.append({"label": "ImportCADFile", "status": "pending"})
    meta["chips"] = chips
    mid = uid("msg-")
    with transaction():
        # 原子取 MAX(seq)+1 替代硬编码 seq0+2，避免并发请求产生重复 seq
        real_seq = (one("SELECT COALESCE(MAX(seq),0) m FROM chat_message WHERE session_id=?",
                        (sid,)) or {"m": 0})["m"] + 1
        execute("INSERT INTO chat_message(message_id,session_id,role,agent,content,meta,created_at,seq) VALUES(?,?,?,?,?,?,?,?)",
                (mid, sid, "assistant", agent, reply, json.dumps(meta, ensure_ascii=False), now(), real_seq))
        execute("UPDATE chat_session SET updated_at=? WHERE session_id=?", (now(), sid))
        if not s.get("title") or s["title"] == "新会话":
            execute("UPDATE chat_session SET title=? WHERE session_id=?", (content[:24], sid))
    seq1 = real_seq
    # v3.26：会话记忆提取（纯规则，零 LLM 开销）——让后续轮次能理解指代
    try:
        from ..services import chat_memory
        chat_memory.extract_and_store(sid, content, reply)
    except Exception:
        pass
    judged = None
    if not llm_error:
        if async_capture:
            # 流式问答收尾：沉淀判定放后台线程异步跑，不阻塞 done 帧下发（消除吐完字后再转圈 5~15s 的卡顿）；
            # 判定成立时 capture_judge 服务端直接落待审并经 SSE 广播 capture.judged 弹卡。
            import threading

            def _bg_judge(_sid=sid, _c=content, _ag=agent, _rep=reply, _sub=cu["name"]):
                try:
                    capture_judge.judge(_sid, _c, _ag, reply=_rep, submitter=_sub)
                except Exception:
                    pass

            threading.Thread(target=_bg_judge, daemon=True).start()
            judged = {"async": True}
        else:
            try:
                judged = capture_judge.judge(sid, content, agent, reply=reply, submitter=cu["name"])
            except Exception as exc:
                judged = {"skip": True, "reason": f"判定失败：{exc}"}
    events.publish("chat.message", {"session_id": sid, "role": "assistant", "content": reply[:200],
                                    "task_id": (task or {}).get("task_id")}, producer="ChatService")
    return {"message": {"message_id": mid, "role": "assistant", "agent": agent, "content": reply,
                        "meta": meta, "seq": seq1},
            "sources": meta.get("sources", []), "task_id": (task or {}).get("task_id"),
            "capture": judged, "llm_error": llm_error}


def _accept_user(sid: str, s: dict, body: dict) -> tuple[str, str, int, list[dict], str, list[dict]]:
    """校验入参 + 解析多模态附件 + 落用户消息，返回 (content, agent, seq0, pub_atts, doc_block, vision_parts)。"""
    content = (body.get("content") or "").strip()
    pub_atts, doc_block, vision_parts = document_loader.resolve_turn_attachments(body.get("attachments"))
    if not content and not pub_atts:
        raise err("VALIDATION_ERROR", "消息为空")
    if not content and pub_atts:
        names = "、".join(a.get("name", "附件") for a in pub_atts[:3])
        content = f"请查看并分析附件：{names}"
    agent = body.get("agent") or s.get("agent") or "OrchestratorAgent"
    meta_json = json.dumps({"attachments": pub_atts}, ensure_ascii=False) if pub_atts else "{}"
    # 原子落 user 消息收口于 chat_repo（与 agent_mode 共用单点）。
    # 本路线回复 seq 用 seq0+2，故取「插入前 MAX」= 新 seq - 1。
    seq0 = chat_repo.insert_user_message(sid, content, meta_json=meta_json) - 1
    return content, agent, seq0, pub_atts, doc_block, vision_parts


@router.post("/chat/sessions/{sid}/messages")
def send(sid: str, body: dict, request: Request):
    """非流式问答（保留原口径，Agent 循环/测试/旧调用方继续用它）。"""
    cu = current_user(request)
    s = _session(sid)
    content, agent, seq0, _pub_atts, doc_block, vision_parts = _accept_user(sid, s, body)
    # v3.22 #68：agent_id 优先（注册表真实智能体）；没传则试着把 agent 名当 id 解析，
    # 解析不到就是旧的拓扑 Agent 名 → ag=None，行为与改动前完全一致。
    ag = _resolve_agent(body.get("agent_id") or agent)
    c = _build_context(content, ag)
    model_id = body.get("model_id") or (ag or {}).get("model_id") or None
    prompt_text = f"{c['prompt']}\n\n{doc_block}" if doc_block else c["prompt"]
    # v3.26：注入会话历史 + 压缩 + 会话记忆，让多轮对话有状态
    from ..services import chat_memory
    messages = chat_memory.build_messages(sid, _system_prompt(ag), prompt_text, model_id=model_id)
    if vision_parts:
        messages = document_loader.attach_vision_to_last_user(messages, vision_parts)
    try:
        r = llm.chat(messages, model_id=model_id,
                     temperature=0.25, max_tokens=900, timeout=90,
                     enable_thinking=bool(body.get("enable_thinking")))
        reply, meta, llm_error = r["content"], _build_meta(c, r), None
    except Exception as exc:
        reply = "LLM 调用失败：" + str(exc) + "\n\n（本次未生成回答，请检查 LLM 配置或网络。）"
        meta, llm_error = {"error": str(exc), "sources": []}, str(exc)
    return _persist_reply(sid, s, content, agent, seq0 + 2, reply, meta, cu, llm_error)


@router.post("/chat/sessions/{sid}/messages/stream")
async def send_stream(sid: str, body: dict, request: Request):
    """流式问答（NDJSON 逐行）。前端 fetch + ReadableStream 逐帧渲染。

    帧格式（每行一个 JSON）：
      {"step":"context",...}   上下文就绪：来源/记忆/能力/场景知识（先给，便于展示思考依据）
      {"step":"delta","text"}  增量文本
      {"step":"done",...}      与非流式 send() 完全同构的返回体
      {"step":"error","error"} 失败

    与 send() 共用 _build_context / _build_meta / _persist_reply，
    因此「检索了什么、沉淀判定、建任务、事件广播」两条路线一字不差。
    """
    import asyncio, threading
    cu = current_user(request)
    s = _session(sid)
    content, agent, seq0, _pub_atts, doc_block, vision_parts = _accept_user(sid, s, body)
    # v3.22 #68：与非流式 send() 同一套解析口径（注册表智能体 → 人设 + 挂载裁剪 + 绑定模型）
    ag = _resolve_agent(body.get("agent_id") or agent)
    model_id = body.get("model_id") or (ag or {}).get("model_id") or None
    sys_prompt = _system_prompt(ag)
    # 落库/气泡显示的署名：选了注册智能体就用它的中文名，否则沿用旧 Agent 名
    agent_label = (ag or {}).get("name") or agent

    cancel_ev = threading.Event()
    run_id = chat_runs.try_start(
        sid, route="rag", message=content, cancel_cb=cancel_ev.set, agent_name=agent_label,
    )
    if run_id is None:
        raise err("TASK_STATE_INVALID", "当前会话已有对话正在生成中，请等待完成或先取消")
    chat_runs.record_event(sid, run_id, {
        "type": "session", "session_id": sid, "sandbox": False,
        "route": "rag", "agent_name": agent_label,
    })

    def gen():
        if cancel_ev.is_set():
            return
        c = _build_context(content, ag)
        if cancel_ev.is_set():
            return
        # v3.26：注入会话历史 + 压缩 + 会话记忆
        from ..services import chat_memory
        prompt_text = f"{c['prompt']}\n\n{doc_block}" if doc_block else c["prompt"]
        messages = chat_memory.build_messages(sid, sys_prompt, prompt_text, model_id=model_id)
        if vision_parts:
            messages = document_loader.attach_vision_to_last_user(messages, vision_parts)
        sess_mems = chat_memory.get_session_memories(sid)
        history_len = len(messages) - 2  # 减去 system + 当前 user
        # 先把「思考依据」吐给前端：用户能看到检索/记忆/能力命中，而不是干等
        rd = c.get("rag_decision") or {}
        yield json.dumps({"step": "context",
                          "sources": [{"library_name": (c["lib_map"].get(i["library_id"]) or {}).get("name", i["library_id"]),
                                       "score": i["score"], "text": i["text"][:120]} for i in c["rag"]["items"]],
                          "memory_count": len(c["mem_items"]),
                          "tool_total": c["caps"].get("tool_total", 0),
                          "skills": [x["name"] for x in c["caps"].get("matched_skills", [])],
                          "agent_name": agent_label,
                          "agent_id": (ag or {}).get("agent_id", ""),
                          "knowledge_groups": list(c["kb_groups"].keys()),
                          "rag_decision": rd.get("action", "full"),
                          "rag_reason": rd.get("reason", ""),
                          "rag_filtered": c["rag"].get("filtered_count", 0),
                          "history_turns": history_len,
                          "session_memories": [{"title": m["title"], "kind": m["kind"]} for m in sess_mems]},
                         ensure_ascii=False) + "\n"
        final, err_msg = None, None
        enable_thinking = bool(body.get("enable_thinking"))
        try:
            for ev in llm.chat_stream(messages, model_id=model_id, temperature=0.25,
                                      max_tokens=1500 if enable_thinking else 900, timeout=90,
                                      enable_thinking=enable_thinking):
                if cancel_ev.is_set():
                    return
                if ev["kind"] == "reasoning":
                    yield json.dumps({"step": "reasoning", "text": ev["text"]}, ensure_ascii=False) + "\n"
                elif ev["kind"] == "delta":
                    yield json.dumps({"step": "delta", "text": ev["text"]}, ensure_ascii=False) + "\n"
                else:
                    final = ev
        except Exception as exc:
            err_msg = str(exc)
        if cancel_ev.is_set():
            return
        if err_msg or final is None:
            reply = "LLM 调用失败：" + (err_msg or "无返回") + "\n\n（本次未生成回答，请检查 LLM 配置或网络。）"
            meta = {"error": err_msg or "no result", "sources": []}
            out = _persist_reply(sid, s, content, agent_label, seq0 + 2, reply, meta, cu, err_msg or "no result", async_capture=True)
            yield json.dumps({"step": "error", "error": err_msg or "无返回", **out}, ensure_ascii=False) + "\n"
            return
        meta = _build_meta(c, final)
        out = _persist_reply(sid, s, content, agent_label, seq0 + 2, final["content"], meta, cu, None, async_capture=True)
        yield json.dumps({"step": "done", **out}, ensure_ascii=False) + "\n"

    # 用 loop.call_soon_threadsafe + 有界 asyncio.Queue 替代 to_thread(q.get)，
    # 彻底消除客户端断连后的阻塞线程泄漏与无限队列 OOM。
    loop = asyncio.get_running_loop()
    async_q: asyncio.Queue = asyncio.Queue(maxsize=512)
    _SENTINEL = object()
    alive = True

    def _enqueue(item, critical: bool = False) -> None:
        if not alive and not critical:
            return
        if async_q.full():
            try:
                async_q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            async_q.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def _safe_push(item, critical: bool = False) -> None:
        try:
            loop.call_soon_threadsafe(_enqueue, item, critical)
        except RuntimeError:
            pass

    def produce():
        stop_reason = "stop"
        done_recorded = False
        try:
            for frame in gen():
                try:
                    obj = json.loads(frame)
                    st = obj.get("step")
                    if st == "delta":
                        chat_runs.record_event(sid, run_id, {"type": "text_chunk", "delta": obj.get("text", "")})
                    elif st == "done":
                        done_recorded = True
                        chat_runs.record_event(sid, run_id, {"type": "done", "stop_reason": "stop", "message": obj.get("message")})
                    elif st == "error":
                        stop_reason = "error"
                        done_recorded = True
                        chat_runs.record_event(sid, run_id, {"type": "error", "message": obj.get("error", "生成失败")})
                except Exception:
                    pass
                if alive:
                    _safe_push(frame)
            if cancel_ev.is_set() and not done_recorded:
                stop_reason = "cancelled"
                chat_runs.record_event(sid, run_id, {"type": "done", "stop_reason": "cancelled"})
        except Exception as exc:
            stop_reason = "error"
            chat_runs.record_event(sid, run_id, {"type": "error", "message": str(exc)})
            if alive:
                _safe_push(json.dumps({"step": "error", "error": str(exc)}, ensure_ascii=False) + "\n", critical=True)
        finally:
            chat_runs.finish(sid, run_id)
            events.publish("agent.run.finished", {"session_id": sid, "turns": 1, "stop_reason": stop_reason}, producer="ChatRAG")
            _safe_push(_SENTINEL, critical=True)

    threading.Thread(target=produce, daemon=True).start()

    async def consumer():
        nonlocal alive
        try:
            while True:
                frame = await async_q.get()
                if frame is _SENTINEL:
                    break
                yield frame
        finally:
            alive = False

    return StreamingResponse(consumer(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat/capture/judge")
def judge(body: dict, request: Request):
    current_user(request)  # 与 /chat/capture 同口径：先解析身份
    return capture_judge.judge(body.get("session_id", ""), body.get("content", ""), body.get("agent", "OrchestratorAgent"))


@router.post("/chat/capture")
def capture(body: dict, request: Request):
    cu = current_user(request)
    from ..services.approvals import create_pending
    module = body.get("module") or ("memory" if body.get("type") == "experience" else "knowledge")
    a = create_pending(module, title=body.get("title", "对话沉淀"), summary=body.get("summary", ""),
                       tags=body.get("tags") or [], source="智能问答对话沉淀", scope=body.get("scope", "全平台"),
                       submitter=cu["name"], rule=body.get("rule", ""), target=body.get("target_lib") or ("lib-mesh" if module == "knowledge" else "memory"),
                       type_="experience" if module == "memory" else "knowledge")
    return a


@router.post("/chat/attachments")
async def upload_chat_attachments(request: Request, files: list[UploadFile] = File(...)):
    """上传对话多模态附件（图片自动缩放控预算且只活一轮；PDF/Office/文本自动提取结构化正文）。"""
    import asyncio
    current_user(request)
    if not files:
        raise err("VALIDATION_ERROR", "未选择附件")
    if len(files) > document_loader.MAX_ATTACHMENTS_PER_TURN:
        raise err("VALIDATION_ERROR", f"单轮最多添加 {document_loader.MAX_ATTACHMENTS_PER_TURN} 个附件")
    items = []
    for uf in files:
        raw = await uf.read()
        meta = await asyncio.to_thread(document_loader.save_attachment, uf.filename or "file", raw)
        items.append(meta)
    return {"items": items}


@router.get("/chat/attachments/{att_id}/raw")
def get_chat_attachment_raw(att_id: str):
    path, mime = document_loader.raw_image_path(att_id)
    return FileResponse(str(path), media_type=mime)


@router.get("/chat/sessions/{sid}/context-usage")
def get_session_context_usage(sid: str, model_id: str = "", pending_tokens: int = 0):
    if sid and sid != "new":
        _session(sid)
    return document_loader.estimate_session_context(None if sid == "new" else sid,
                                                    model_id=model_id or None,
                                                    pending_tokens=pending_tokens)


@router.get("/chat/sessions/{sid}/memories")
def session_memories(sid: str):
    """v3.26：会话级记忆（本轮之前已确认的参数/决策）。"""
    _session(sid)
    from ..services import chat_memory
    return {"items": chat_memory.get_session_memories(sid)}


@router.get("/agents/topology")
def topology():
    t = one("SELECT * FROM mesh_task ORDER BY created_at DESC LIMIT 1")
    status = {}
    if t:
        for s in query("SELECT * FROM mesh_stage WHERE task_id=?", (t["task_id"],)):
            status[s["name"]] = s["status"]
    nodes = [
        {"id": "orchestrator", "name": "OrchestratorAgent", "badge": "CORE", "domain": "编排", "role": "TaskGraph 8 阶段 / HITL", "status": "running" if t and t["status"] == "running" else "idle"},
        {"id": "cad", "name": "CADAgent", "badge": "P0", "domain": "Geometry", "role": "CAD 导入与单位", "status": status.get("CAD 导入", "idle")},
        {"id": "water", "name": "WatertightAgent", "badge": "P0", "domain": "Geometry", "role": "水密与自由边", "status": status.get("水密与自由边", "idle")},
        {"id": "segment", "name": "SegmentAgent", "badge": "P0", "domain": "Meshing", "role": "分部件识别", "status": status.get("自动分部件", "idle")},
        {"id": "surface", "name": "SurfaceMeshAgent", "badge": "P0", "domain": "Meshing", "role": "表面网格", "status": status.get("表面网格", "idle")},
        {"id": "aniso", "name": "AnisoAgent", "badge": "P1", "domain": "Meshing", "role": "各向异性", "status": status.get("各向异性", "idle")},
        {"id": "quality", "name": "QualityAgent", "badge": "QC", "domain": "Evaluator", "role": "质量与导出", "status": status.get("质量与 CGNS 导出", "idle")},
    ]
    edges = [{"from": "orchestrator", "to": x["id"]} for x in nodes[1:]] + [
        {"from": "cad", "to": "water"}, {"from": "water", "to": "segment"}, {"from": "segment", "to": "surface"},
        {"from": "surface", "to": "aniso"}, {"from": "aniso", "to": "quality"}]
    return {"nodes": nodes, "edges": edges}


@router.get("/agents/{agent_id}")
def agent_detail(agent_id: str):
    data = {
        "cad": {"name": "CADAgent", "badge": "P0", "arch": "GeometryAgent", "inputs": "missile.iges/wing.step + sha256", "outputs": "import.contract.json", "dirs": "01_geometry 写；00_inbox 只读", "note": "单位 mm 直用禁 ×1000；导入角度 10°"},
        "water": {"name": "WatertightAgent", "badge": "P0", "arch": "GeometryAgent", "inputs": "import.contract + tolerance", "outputs": "watertight.json", "dirs": "01_geometry 写", "note": "自由边公差 ×5 重试（通用 2 次 / 导弹 15 次）"},
        "segment": {"name": "SegmentAgent", "badge": "P0", "arch": "MeshingAgent", "inputs": "watertight.json", "outputs": "groups.json", "dirs": "02_segment 写", "note": "分组存在性必须查询；导弹 ClassifyMissile"},
        "surface": {"name": "SurfaceMeshAgent", "badge": "P0", "arch": "MeshingAgent", "inputs": "groups.json + MAC", "outputs": "surf_mesh + quality.surf.json", "dirs": "03_mesh 写", "note": "目标=MAC×比例；最小=目标/10；ExamineDomain>10°"},
        "aniso": {"name": "AnisoAgent", "badge": "P1", "arch": "MeshingAgent", "inputs": "surf_mesh + 分组", "outputs": "aniso_domains", "dirs": "03_mesh 写", "note": "导弹先弹身后弹翼"},
        "quality": {"name": "QualityAgent", "badge": "QC", "arch": "EvaluatorAgent", "inputs": "aniso 产物 + 来流条件", "outputs": "mesh.v1.cgns + quality.json", "dirs": "03_mesh 写；08_ledger append", "note": "铺底 -10；体角 ≤178°（通用）"},
        "orchestrator": {"name": "OrchestratorAgent", "badge": "CORE", "arch": "Orchestrator", "inputs": "用户需求/项目状态", "outputs": "TaskGraph 8 阶段/HITL", "dirs": "00_inbox 接收、08_ledger append", "note": "不直接与业务 Agent 对话，交接留痕"},
    }.get(agent_id)
    if not data:
        raise err("NOT_FOUND", "Agent 不存在")
    return data
