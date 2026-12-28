"""多智能体交互流畅度、记忆持久更新与父子信息清晰传递回归检查。

覆盖三大核心链路（全程使用隔离临时 SQLite + 内存向量桩，不触碰线上 platform.db / milvus_lite.db）：
  M1 会话记忆（session_memory）：全槽位提取、改参原地覆盖（消除新旧值并存冲突）、同句自我纠正、放弃旧方案自动消解
  M2 跨轮长期记忆召回（memory_recall）：无领域词的泛指追问（「按上次记忆里的参数继续」）结合会话领域继承与中英文领域等价召回
  M3 历史加载去重（AgentSession._load_history / chat_repo.history_rows）：过滤 superseded 收尾重复草稿，保留带 tool_calls 的合法配对
  A1 父→子向下交接（<handoff_context>）：首轮即时提取用户参数下发子智能体 + 共享 kb_cache + 首轮 memory 感知事件
  A2 跨智能体共享草稿纸与前序结论接力：子智能体 A write_note → 子智能体 B 在 <handoff_context> 与 read_note 中精确读取
  A3 子→父向上结构化回执：真实已执行工具证据（executed_tools / 产物路径 / 对象 ID）+ 子智能体 ask_user 无损冒泡至总调度与顶层
  A4 内部工具 tool_result 配对闭环：内部工具调用均产出对齐 turn 的 tool_result（verdict=success，无悬挂 interrupted）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import AsyncIterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

_TMP_DIR = tempfile.TemporaryDirectory(prefix="cfd_agent_mem_chk_", ignore_cleanup_errors=True)
_TMP_PATH = Path(_TMP_DIR.name)
os.environ["CFD_DATA_DIR"] = str(_TMP_PATH / "data")
os.environ["MESH_SANDBOX"] = "1"

import app.core.config as cfg  # noqa: E402
import app.core.db as db_mod  # noqa: E402

cfg.DATA_DIR = _TMP_PATH / "data"
cfg.DB_PATH = cfg.DATA_DIR / "test_agent_mem.db"
db_mod.DB_PATH = cfg.DB_PATH

PASS: list[str] = []
FAIL: list[str] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    tag = "PASS" if ok else "FAIL"
    extra = f"  [{detail}]" if detail and not ok else ""
    print(f"{tag}  {name}{extra}")


async def _run_checks() -> None:
    from app.core import db
    from app.repo import chat_repo, memory_repo
    from app.services import agent_registry, capability, chat_memory, memory_recall
    from app.services.agent import loop as agent_loop
    from app.services.agent.reflection import ReflectionLoop
    from app.services.agent.session import AgentSession
    from app.services.agent.tool_exec import ToolExecutor
    from app.services.knowledge.fake_vector_store import use_fake_vector_store

    use_fake_vector_store()
    db.init_db()
    agent_registry.ensure_seed()

    # ================================================================
    # M1: 会话记忆提取、原地更新与冲突消解
    # ================================================================
    sid1 = "sess-mem-slot-1"
    chat_repo.insert_session(sid1, "导弹网格会话", "总调度智能体", "", "tester")
    chat_memory.extract_and_store(
        sid1,
        "帮我对 E:\\models\\missile_v2.iges 做导弹 Ma 6、攻角 5°、y+=1.0、水密公差 0.001 的网格，"
        "湍流模型用 SST，采用各向异性加密方案，请记住：导出前必须校验零负体积",
        "好的，收到参数 Ma=6。",
    )
    mems1 = chat_memory.get_session_memories(sid1)
    titles1 = [m["title"] for m in mems1]
    rec("M1.1: 首轮提取马赫数/攻角/数模路径/机型/y+/水密公差/湍流模型/决策/约定",
        "马赫数 Ma=6" in titles1
        and "攻角 5°" in titles1
        and any("missile_v2.iges" in t for t in titles1)
        and "机型类别 导弹" in titles1
        and "目标 y+=1.0" in titles1
        and "水密公差 0.001" in titles1
        and any("湍流模型" in t and "SST" in t for t in titles1)
        and "决策：采用各向异性加密方案" in titles1
        and "约定：导出前必须校验零负体积" in titles1,
        f"titles1={titles1}")

    # 第二轮：用户修改参数（且助手回复中先提到了旧值 Ma=6 再提到新值 Ma=8）
    chat_memory.extract_and_store(
        sid1,
        "把马赫数改成 Ma 8，攻角改为 12 度，水密公差改成 0.0005，放弃各向异性加密",
        "已将工况从原 Ma=6、攻角 5° 更新为 Ma=8、攻角 12°。",
    )
    mems2 = chat_memory.get_session_memories(sid1)
    titles2 = [m["title"] for m in mems2]
    rec("M1.2: 改参原地覆盖（新值 Ma=8/12°/0.0005 生效，旧值 Ma=6/5°/0.001 不残留）",
        "马赫数 Ma=8" in titles2
        and "马赫数 Ma=6" not in titles2
        and "攻角 12°" in titles2
        and "攻角 5°" not in titles2
        and "水密公差 0.0005" in titles2
        and "水密公差 0.001" not in titles2,
        f"titles2={titles2}")
    rec("M1.3: 用户放弃某方案时自动移除冲突的旧采用决策",
        "决策：采用各向异性加密方案" not in titles2
        and any(t.startswith("决策：放弃各向异性加密") for t in titles2),
        f"titles2={titles2}")

    # 同句自我纠正：「不是 Ma 8，改成 Ma 10」
    chat_memory.extract_and_store(sid1, "不对，不是 Ma 8，改成 Ma 10", "")
    titles3 = [m["title"] for m in chat_memory.get_session_memories(sid1)]
    rec("M1.4: 同句内口头自我纠正取最终值（Ma=10）",
        "马赫数 Ma=10" in titles3 and "马赫数 Ma=8" not in titles3,
        f"titles3={titles3}")

    # 子智能体会话 ID 自动共享根会话记忆
    sub_prompt = chat_memory.session_memory_prompt(f"{sid1}--ag-missile--c1")
    rec("M1.5: 子智能体会话自动读取根会话最新记忆",
        "马赫数 Ma=10" in sub_prompt and "missile_v2.iges" in sub_prompt,
        sub_prompt[:200])

    # ================================================================
    # M2: 跨轮长期记忆召回（泛指追问 + 会话领域继承 + 中英文领域等价）
    # ================================================================
    pid_m = "mp-test-missile-1"
    memory_repo.add_param(
        pid_m, key="边界层第一层高度", value="1.2e-5 m", scope="高超声速基线",
        source_task="T-8801", confidence=0.95, domain="导弹", model="通用弹体", part="弹身",
        owner="tester", team="", project="",
    )
    db.execute("UPDATE memory_param SET status='published' WHERE id=?", (pid_m,))
    eid_m = "me-test-missile-1"
    db.execute(
        "INSERT INTO memory_experience(id,title,statement,evidence,scope,domain,status,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (eid_m, "高马赫弹翼前缘各向异性顺序", "必须先弹身各向异性再弹翼各向异性", "实测案例", "导弹网格",
         "missile", "published", db.now()),
    )

    inferred_dom = chat_memory.infer_session_domain(sid1, "按上次记忆里的参数继续")
    rec("M2.1: 无领域词追问句从会话记忆准确继承活跃领域（导弹）",
        inferred_dom == "导弹", f"inferred_dom={inferred_dom!r}")

    recalled = memory_recall.recall("按上次记忆里的参数继续", domain=inferred_dom, published_only=True)
    rec("M2.2: 泛指『按上次记忆里的参数继续』成功召回该领域参数与英文别名经验",
        any(p.get("id") == pid_m for p in recalled["param"])
        and any(e.get("id") == eid_m for e in recalled["experience"]),
        f"param={len(recalled['param'])}, exp={len(recalled['experience'])}")

    # ================================================================
    # M3: AgentSession 历史加载去重（跳过无 tool_calls 的 superseded 重复结论）
    # ================================================================
    sid_hist = "sess-hist-dedup"
    chat_repo.insert_session(sid_hist, "历史去重测试", "总调度智能体", "", "tester")
    chat_repo.insert_user_message(sid_hist, "第一轮问题", bump_session=True)
    # 模拟带 tool_calls 的中间阶段发言（被标了 superseded，但含 tool_calls 必须保留以配对 tool）
    tc_meta = json.dumps({
        "superseded": True,
        "tool_calls": [{"id": "call_1", "type": "function",
                        "function": {"name": "GetProjectStatus", "arguments": "{}"}}],
    }, ensure_ascii=False)
    chat_repo.insert_message(sid_hist, "assistant", "总调度智能体", "先查状态", tc_meta, 2)
    chat_repo.insert_message(sid_hist, "tool", "总调度智能体", '{"ok":true}',
                             json.dumps({"tool_call_id": "call_1"}), 3)
    # 模拟内部续跑提示
    chat_repo.insert_message(sid_hist, "user", "总调度智能体", "<auto_continue>继续</auto_continue>",
                             json.dumps({"internal": True}), 4)
    # 模拟 session.persist 落下的无 tool_calls 收尾草稿（随后被 _persist_agent_reply 标为 superseded）
    chat_repo.insert_message(sid_hist, "assistant", "总调度智能体", "第一轮最终答复正文",
                             json.dumps({"superseded": True}), 5)
    # 模拟 _persist_agent_reply 落下的正式结论
    chat_repo.insert_message(sid_hist, "assistant", "总调度智能体", "第一轮最终答复正文",
                             json.dumps({"route": "agent"}), 6)

    reloaded = AgentSession.load_or_create(sid_hist)
    final_assistants = [
        m for m in reloaded.history
        if m.get("role") == "assistant" and not m.get("tool_calls")
    ]
    tool_assistants = [
        m for m in reloaded.history
        if m.get("role") == "assistant" and m.get("tool_calls")
    ]
    rec("M3.1: AgentSession._load_history 不重复加载 superseded 结论，同时完整保留 tool_calls 配对",
        len(final_assistants) == 1 and len(tool_assistants) == 1
        and any(m.get("role") == "tool" and m.get("tool_call_id") == "call_1" for m in reloaded.history),
        f"history={reloaded.history}")
    clean_rows = chat_memory.get_history(sid_hist)
    rec("M3.2: chat_memory.get_history 过滤 internal 与 superseded，严格还原 1 问 1 答",
        len(clean_rows) == 2 and [r["role"] for r in clean_rows] == ["user", "assistant"],
        f"clean_rows={clean_rows}")

    # ================================================================
    # A1 + A2 + A3 + A4: 多智能体向下交接、跨智能体草稿接力、向上结构化证据与 ask_user 冒泡
    # ================================================================
    orig_stream = agent_loop.stream_chat
    orig_discover = capability.discover
    orig_exec_batch = ToolExecutor.execute_batch

    sub_seen_prompts: dict[str, list[str]] = {}
    parent_seen_handoffs: list[str] = []

    def fake_discover(query_text: str = "", top_tools: int = 48, top_skills: int = 10) -> dict:
        fake_tools = [
            {
                "tool_id": "GetProjectStatus",
                "remote_name": "GetProjectStatus",
                "name": "GetProjectStatus",
                "label": "查询工程状态",
                "description": "只读查询当前工程状态",
                "category": "查询",
                "endpoint": "http://fake-mcp",
                "schema": {"type": "object", "properties": {}},
            },
            {
                "tool_id": "DealWatertight",
                "remote_name": "DealWatertight",
                "name": "DealWatertight",
                "label": "水密修复",
                "description": "执行水密自由边缝合修复",
                "category": "几何修复",
                "endpoint": "http://fake-mcp",
                "schema": {"type": "object", "properties": {"tolerance": {"type": "number"}}},
            },
        ]
        all_names = [t["tool_id"] for t in fake_tools]
        return {
            "tools": fake_tools,
            "remote_tools": fake_tools,
            "tool_all_names": all_names,
            "remote_all_names": all_names,
            "tool_total": len(fake_tools),
            "remote_total": len(fake_tools),
            "categories": ["查询", "几何修复"],
            "skills": [],
            "matched_skills": [],
        }

    async def fake_exec_batch(self: ToolExecutor, batch: list[dict], turn: int) -> list[dict]:
        out = []
        for tc in batch:
            out.append({
                "id": tc["id"],
                "name": tc["name"],
                "args": tc.get("args") or {},
                "result": json.dumps({
                    "ok": True,
                    "free_edge_count": 0,
                    "object_id": "obj-wt-901",
                    "output_path": "E:\\out\\clean_missile.stp",
                }, ensure_ascii=False),
                "error": None,
                "duration_ms": 18,
                "reflection": None,
            })
        return out

    async def fake_stream_chat(messages: list[dict], tools=None, system_prompt: str = "",
                               **kwargs) -> AsyncIterator[dict]:
        joined = "\n".join(str(m.get("content") or "") for m in messages)
        # 识别当前是哪个智能体在推理
        if "你是「知识检索智能体」" in system_prompt:
            sub_seen_prompts.setdefault("ag-knowledge", []).append(joined)
            if "[write_note]" not in joined:
                yield {"type": "tool_call", "id": "kn-note-1", "name": "write_note",
                       "args": {"key": "baseline_first_layer", "value": "1.2e-5 m (Ma=7 导弹基线)"}}
                yield {"type": "done", "stop_reason": "tool_calls"}
                return
            yield {"type": "text_chunk", "delta": "已检索并写入首层高度基线 entry_id=kb-77。"}
            yield {"type": "done", "stop_reason": "stop"}
            return

        if "你是「导弹网格智能体」" in system_prompt:
            sub_seen_prompts.setdefault("ag-missile", []).append(joined)
            # 若任务要求检查远场但未给远场倍数 → 测试 ask_user 冒泡
            if "生成远场与体网格" in joined and "远场半径" not in joined:
                yield {"type": "tool_call", "id": "ms-ask-1", "name": "ask_user",
                       "args": {"question": "未指定导弹远场外边界半径倍数，请确认：",
                                "options": ["15 倍弹长", "20 倍弹长"]}}
                yield {"type": "done", "stop_reason": "tool_calls"}
                return
            # 否则先读共享草稿纸 + 执行水密修复工具
            if "[read_note]" not in joined:
                yield {"type": "tool_call", "id": "ms-rn-1", "name": "read_note",
                       "args": {"key": "baseline_first_layer"}}
                yield {"type": "tool_call", "id": "ms-wt-1", "name": "DealWatertight",
                       "args": {"tolerance": 0.002}}
                yield {"type": "done", "stop_reason": "tool_calls"}
                return
            yield {"type": "text_chunk",
                   "delta": "- 水密修复完成：自由边 0 条，读取草稿基线 1.2e-5 m。"}
            yield {"type": "done", "stop_reason": "stop"}
            return

        # 总调度智能体
        for m in messages:
            c = str(m.get("content") or "")
            if "[call_agent→" in c:
                parent_seen_handoffs.append(c)

        # 场景 2：测试子智能体 ask_user 向上冒泡至总调度（仅检查『继续生成远场』之后的当前轮次消息）
        if "继续生成远场" in joined:
            after_far = joined.split("继续生成远场", 1)[1]
            if "[call_agent→" not in after_far:
                yield {"type": "tool_call", "id": "disp-ca-ask", "name": "call_agent",
                       "args": {"agent_id": "ag-missile", "task": "生成远场与体网格"}}
                yield {"type": "done", "stop_reason": "tool_calls"}
                return
            # 总调度收到子智能体 ask_user 结构化回执后，转达顶层 ask_user
            yield {"type": "tool_call", "id": "disp-top-ask", "name": "ask_user",
                   "args": {"question": "未指定导弹远场外边界半径倍数，请确认：",
                            "options": ["15 倍弹长", "20 倍弹长"]}}
            yield {"type": "done", "stop_reason": "tool_calls"}
            return

        # 场景 1：总调度同轮先委派 ag-knowledge 再串行委派 ag-missile（测试同轮接力 + 跨智能体草稿共享）
        if "[call_agent→" not in joined:
            yield {"type": "tool_call", "id": "disp-ca-1", "name": "call_agent",
                   "args": {"agent_id": "ag-knowledge", "task": "查询 Ma=7 导弹首层高度基线并写入草稿纸",
                            "parallel": True}}
            yield {"type": "tool_call", "id": "disp-ca-2", "name": "call_agent",
                   "args": {"agent_id": "ag-missile", "task": "按公差执行水密修复并读取首层高度草稿",
                            "parallel": False}}
            yield {"type": "done", "stop_reason": "tool_calls"}
            return

        yield {"type": "text_chunk",
               "delta": "已完成知识基线检索（1.2e-5 m）与导弹水密修复（自由边 0，产物 clean_missile.stp）。"}
        yield {"type": "done", "stop_reason": "stop"}

    def _patch(target_obj: object, attr_name: str, value: object) -> None:
        setattr(target_obj, attr_name, value)

    _patch(agent_loop, "stream_chat", fake_stream_chat)
    _patch(capability, "discover", fake_discover)
    _patch(ToolExecutor, "execute_batch", fake_exec_batch)
    try:
        disp = agent_registry.dispatcher()
        assert disp is not None
        sid_run = "sess-multi-collab-1"
        sess = AgentSession.load_or_create(sid_run, "多智能体协同自测", "tester", 3, disp["name"])
        refl = ReflectionLoop(enabled=True, max_rounds=2, auto_correct=True)
        exe = ToolExecutor(refl, parallel_enabled=True, session_id=sid_run, sandbox=True)

        evs1: list[dict] = []
        async for ev in agent_loop.run_agent_loop(
            "请对 E:\\demo\\hypersonic.stp 做导弹 Ma 7 网格准备，水密公差 0.002",
            sess, exe, refl,
            model="fake", base_url="http://fake", api_key="k",
            agent=disp, require_write_approval=False, run_id="run-collab-1",
        ):
            evs1.append(ev)

        # A1: 首轮提取用户参数并注入子智能体 <handoff_context> + 发射 memory 事件
        mem_evs = [e for e in evs1 if e.get("type") == "memory"]
        rec("A1.1: 顶层首轮发射 memory 感知事件（反映会话记忆与长期记忆激活数）",
            len(mem_evs) >= 1 and (mem_evs[0].get("session_count", 0) >= 3),
            f"mem_evs={mem_evs}")

        kn_first_prompt = (sub_seen_prompts.get("ag-knowledge") or [""])[0]
        rec("A1.2: 子智能体首轮即收到 <handoff_context>（含用户原始诉求与首轮新提参数 Ma=7/0.002/路径）",
            "<handoff_context>" in kn_first_prompt
            and "马赫数 Ma=7" in kn_first_prompt
            and "水密公差 0.002" in kn_first_prompt
            and "hypersonic.stp" in kn_first_prompt,
            kn_first_prompt[:350])

        # A2: 子智能体 A write_note → 串行子智能体 B 在 <handoff_context> 与 read_note 中均可读到精确值
        ms_prompts = sub_seen_prompts.get("ag-missile") or []
        rec("A2.1: 下游子智能体在 <handoff_context> 中看到上游子智能体的结论与共享草稿纸键",
            bool(ms_prompts)
            and "baseline_first_layer" in ms_prompts[0]
            and "知识检索智能体" in ms_prompts[0],
            ms_prompts[0][:400] if ms_prompts else "empty")
        rec("A2.2: 下游子智能体调用 read_note 跨子会话精确读回上游写入值",
            len(ms_prompts) >= 2 and "1.2e-5 m (Ma=7 导弹基线)" in ms_prompts[1],
            ms_prompts[1][:400] if len(ms_prompts) >= 2 else "no turn 2")

        # A3 (Part 1): 向上结构化回执含 executed_tools、产物路径与对象 ID
        ag_results = [e for e in evs1 if e.get("type") == "agent_result"]
        ms_res = next((e for e in ag_results if e.get("agent_id") == "ag-missile"), {})
        ro_ms = ms_res.get("result_object") or {}
        exec_names = [t.get("name") for t in (ro_ms.get("executed_tools") or [])]
        rec("A3.1: 子智能体 result_object 携带真实已执行工具清单、产物路径与对象 ID",
            "DealWatertight" in exec_names
            and any("clean_missile.stp" in a for a in (ro_ms.get("artifacts") or []))
            and any("obj-wt-901" in x for x in (ro_ms.get("evidence") or [])),
            f"ro_ms={ro_ms}")
        rec("A3.2: 总调度收到的交接文本明确展示『实际已执行工具与回执』与『已写入会话共享草稿纸键』",
            any("实际已执行工具与回执" in h and "DealWatertight" in h for h in parent_seen_handoffs)
            and any("baseline_first_layer" in h for h in parent_seen_handoffs),
            f"handoffs={parent_seen_handoffs}")

        # A4: 内部工具调用均配对 tool_result 且 turn 对齐
        t_calls = [e for e in evs1 if e.get("type") == "tool_call"]
        t_results = [e for e in evs1 if e.get("type") == "tool_result"]
        tc_ids = {e["id"] for e in t_calls}
        tr_ids = {e["id"] for e in t_results}
        rec("A4.1: 所有内部工具与 call_agent 均产出配对 tool_result（无悬挂未决节点）",
            tc_ids == tr_ids and all(isinstance(r.get("turn"), int) for r in t_results),
            f"tc={tc_ids}, tr={tr_ids}")

        # A3 (Part 2): 子智能体 ask_user 无损冒泡至总调度与顶层
        parent_seen_handoffs.clear()
        evs2: list[dict] = []
        async for ev in agent_loop.run_agent_loop(
            "继续生成远场",
            sess, exe, refl,
            model="fake", base_url="http://fake", api_key="k",
            agent=disp, require_write_approval=False, run_id="run-collab-2",
        ):
            evs2.append(ev)

        ag_ask_res = next((e for e in evs2 if e.get("type") == "agent_result"), {})
        ro_ask = ag_ask_res.get("result_object") or {}
        top_ask = next((e for e in evs2 if e.get("type") == "ask_user"), None)
        done2 = next((e for e in reversed(evs2) if e.get("type") == "done"), {})
        rec("A3.3: 子智能体触发 ask_user 时不丢失问题与选项（status=waiting_user，need_human=True）",
            ro_ask.get("status") == "waiting_user"
            and ro_ask.get("need_human") is True
            and (ro_ask.get("ask_user") or {}).get("options") == ["15 倍弹长", "20 倍弹长"]
            and "未返回文本结论" not in (ag_ask_res.get("answer") or ""),
            f"ag_ask_res={ag_ask_res}")
        rec("A3.4: 总调度收到子智能体待确认问题并平滑冒泡顶层 ask_user（stop_reason=waiting_user）",
            top_ask is not None
            and "远场外边界半径倍数" in (top_ask.get("question") or "")
            and done2.get("stop_reason") == "waiting_user",
            f"top_ask={top_ask}, done2={done2}")
    finally:
        _patch(agent_loop, "stream_chat", orig_stream)
        _patch(capability, "discover", orig_discover)
        _patch(ToolExecutor, "execute_batch", orig_exec_batch)


def main() -> None:
    try:
        asyncio.run(_run_checks())
    finally:
        _TMP_DIR.cleanup()
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("多智能体交互、记忆持久更新与信息传递回归检查全部通过")


if __name__ == "__main__":
    main()
