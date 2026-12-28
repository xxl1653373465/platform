"""智能体核心回归测试（移植自 DeepAgent 后的验收）。

不依赖真实 LLM 与 GridStar：用脚本化的假 LLM 驱动完整循环，
验证工具调用、计划推进、并行分批、反思限流、断点续跑、role 序列合法性。

运行：
    cd platform/backend
    MESH_SANDBOX=1 <python> ../tools/agent_smoke.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import cast

from fastapi import Request

_SMOKE_TMP = tempfile.TemporaryDirectory(prefix="cfd_agent_smoke_")
_SMOKE_DATA = Path(_SMOKE_TMP.name) / "data"
_SMOKE_DATA.mkdir(parents=True, exist_ok=True)
_SMOKE_DB = _SMOKE_DATA / "smoke.db"
os.environ.setdefault("MESH_SANDBOX", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import app.core.config as _cfg_mod                             # noqa: E402
import app.core.db as _db_mod                                  # noqa: E402

# 若本地存在真实 platform.db，利用 SQLite 在线备份 API 复制隔离快照（只读快照拷贝，绝不写入生产库）；
# 若不存在则走完整 startup 种子初始化。
_PROD_DB = _cfg_mod.DB_PATH
if _PROD_DB.is_file():
    with sqlite3.connect(f"file:{_PROD_DB.as_posix()}?mode=ro", uri=True) as _src, sqlite3.connect(str(_SMOKE_DB)) as _dst:
        _src.backup(_dst)

_cfg_mod.DATA_DIR = _SMOKE_DATA
_cfg_mod.DB_PATH = _SMOKE_DB
_db_mod.DB_PATH = _SMOKE_DB

from app.core.db import execute, one, query                   # noqa: E402
from app.repo import chat_repo                                 # noqa: E402
from app.services.knowledge.fake_vector_store import use_fake_vector_store  # noqa: E402
from app.services.agent import (                               # noqa: E402
    planner, reflection, tool_exec, context, checkpoint, session as sess_mod, loop as loop_mod,
)

PASS, FAIL = 0, 0
SID = "agent-smoke-sid"


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {extra}")


def must(v):
    """回归口径：对象必须存在，缺失即显式失败（与原 AttributeError 崩溃等价，信息更可读）。"""
    assert v is not None, "预期对象不存在"
    return v


def cleanup() -> None:
    for sql in ("DELETE FROM agent_plan WHERE session_id=?",
                "DELETE FROM agent_checkpoint WHERE session_id=?",
                "DELETE FROM agent_tool_call WHERE session_id=?",
                "DELETE FROM chat_message WHERE session_id=?",
                "DELETE FROM chat_session WHERE session_id=?"):
        try:
            execute(sql, (SID,))
        except Exception:
            pass


# ------------------------------------------------------------------ 假 LLM
class FakeLLM:
    """按脚本逐轮返回事件，模拟 OpenAI 流式响应。"""

    def __init__(self, script: list[list[dict]]):
        self.script = script
        self.calls = 0
        self.seen_messages: list[list[dict]] = []

    async def __call__(self, messages, tools=None, system_prompt="", **kw):
        self.seen_messages.append(list(messages))
        idx = min(self.calls, len(self.script) - 1)
        self.calls += 1
        for ev in self.script[idx]:
            yield ev


def tc(cid: str, name: str, args: dict) -> dict:
    return {"type": "tool_call", "id": cid, "name": name, "args": args, "truncated_args": False}


def txt(s: str) -> dict:
    return {"type": "text_chunk", "delta": s}


DONE = {"type": "done", "stop_reason": "stop"}


async def collect(gen) -> list[dict]:
    return [ev async for ev in gen]


def role_sequence_ok(history: list[dict]) -> bool:
    """校验 OpenAI role 序列：每个 assistant.tool_calls 后必须紧跟对应 tool 消息。"""
    i = 0
    while i < len(history):
        m = history[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            need = {t["id"] for t in m["tool_calls"]}
            j = i + 1
            got = set()
            while j < len(history) and history[j].get("role") == "tool":
                got.add(history[j].get("tool_call_id"))
                j += 1
            if not need.issubset(got):
                return False
            i = j
        else:
            if m.get("role") == "tool":
                # 孤儿 tool：前面必须有带 tool_calls 的 assistant
                if i == 0 or not history[i - 1].get("tool_calls"):
                    prev_ok = any(h.get("role") == "assistant" and h.get("tool_calls")
                                  for h in history[:i])
                    if not prev_ok:
                        return False
            i += 1
    return True


# ------------------------------------------------------------------ 测试组
def test_planner() -> None:
    print("\n[1] 计划树状态机")
    p = planner.HierarchicalPlanner(SID, max_depth=3)
    p.clear()
    msg = p.create_plan("p1", "导弹网格", [
        {"id": "1", "title": "几何", "children": [
            {"id": "1.1", "title": "打开工程"}, {"id": "1.2", "title": "导入IGES"}]},
        {"id": "2", "title": "面网格", "children": [{"id": "2.1", "title": "生成"}]},
    ])
    check("创建计划返回可读回执", "计划已创建" in msg)
    check("初始焦点为第一个叶子", must(p.active_leaf()).title == "打开工程")
    p.update_node("1.1", "done")
    check("同阶段焦点不跳阶段（修复原实现缺陷）", must(p.active_leaf()).title == "导入IGES",
          f"实际={must(p.active_leaf()).title}")
    p.update_node("1.2", "done")
    check("父阶段自动推进为 done", must(p.plan).children[0].status == "done")
    check("焦点进入下一阶段", must(p.active_leaf()).title == "生成")
    check("未完成时 is_complete=False", p.is_complete() is False)
    p.update_node("2.1", "done")
    check("全部完成 is_complete=True", p.is_complete() is True)
    check("非法流转被拒绝", "Error" in p.update_node("1.1", "pending"))
    # 持久化
    p2 = planner.HierarchicalPlanner(SID, max_depth=3)
    check("计划已落 SQLite 可重载", p2.plan is not None and p2.is_complete())
    # 深度限制真正生效
    p.create_plan("p2", "深度", [{"id": "a", "title": "A", "children": [
        {"id": "b", "title": "B", "children": [{"id": "c", "title": "C"}]}]}])
    check("max_depth 生效：超深节点并入备注",
          must(p.plan).children[0].children[0].note == "C" and not must(p.plan).children[0].children[0].children)
    p3 = planner.HierarchicalPlanner(SID + "-d4", max_depth=4)
    p3.create_plan("p3", "深度4", [{"id": "a", "title": "A", "children": [
        {"id": "b", "title": "B", "children": [{"id": "c", "title": "C"}]}]}])
    check("max_depth=4 时三层保留", bool(must(p3.plan).children[0].children[0].children))
    p3.clear()


def test_reflection() -> None:
    print("\n[2] 反思与限流（配置真正生效）")
    r = reflection.ReflectionLoop(enabled=True, max_rounds=2, auto_correct=True)
    ok = r.reflect("GetAllObjectByType", {}, json.dumps({"status": "success", "result": {"n": 3}}))
    check("成功结果判 SUCCESS", ok.verdict == reflection.ReflectionVerdict.SUCCESS)
    check("成功后失败计数归零", r.failure_streak() == 0)
    e1 = r.reflect("GenSurfaceMesh", {}, json.dumps({"status": "error", "message": "存在自由边"}))
    check("错误结果判 TOOL_ERROR", e1.verdict == reflection.ReflectionVerdict.TOOL_ERROR)
    check("CFD 领域根因识别", "自由边" in e1.root_cause, e1.root_cause)
    check("给出可执行建议", len(e1.suggestions) >= 2)
    check("失败 1 次未达上限", r.should_stop() is False)
    r.reflect("GenSurfaceMesh", {}, json.dumps({"status": "error", "message": "timeout"}))
    check("失败 2 次达上限（max_rounds=2 生效）", r.should_stop() is True)
    ctx_text = r.render_reflection_context([e1])
    check("反思上下文含改参提示", "修改参数后重试" in ctx_text)
    check("超限提示注入", "停止重试" in ctx_text)
    r2 = reflection.ReflectionLoop(enabled=True, max_rounds=5, auto_correct=False)
    r2.reflect("X", {}, json.dumps({"status": "error", "message": "failed"}))
    check("auto_correct=False 时不引导重试",
          "自动纠错已关闭" in r2.render_reflection_context(r2._history))
    check("平台 ok=False 口径也判失败",
          r2.reflect("Y", {}, json.dumps({"ok": False, "error": "boom"})).verdict
          == reflection.ReflectionVerdict.TOOL_ERROR)
    r3 = reflection.ReflectionLoop(enabled=False)
    check("禁用反思一律 SUCCESS",
          r3.reflect("Z", {}, "").verdict == reflection.ReflectionVerdict.SUCCESS)


def test_batches() -> None:
    print("\n[3] 工具分批与依赖")
    check("Get 前缀判只读", tool_exec.is_readonly("GetAllObjectByType"))
    check("Check 前缀判只读", tool_exec.is_readonly("CheckGridEdge"))
    check("Gen 前缀判写", not tool_exec.is_readonly("GenSurfaceMesh"))
    check("Delete 判破坏性", tool_exec.is_destructive("DeleteBlock"))
    check("Clear 判破坏性", tool_exec.is_destructive("ClearData"))
    check("Export 判破坏性", tool_exec.is_destructive("ExportMesh"))
    check("普通只读不判破坏性", not tool_exec.is_destructive("GetAllObjectByType"))
    check("普通写不判破坏性", not tool_exec.is_destructive("GenSurfaceMesh"))
    calls = [{"id": "1", "name": "GetAllObjectByType"}, {"id": "2", "name": "QueryProject"},
             {"id": "3", "name": "GenSurfaceMesh"}, {"id": "4", "name": "GenVolumeMesh"}]
    batches = tool_exec.split_into_batches(calls)
    check("只读合并成一批", len(batches[0]) == 2)
    check("写操作各自成批", len(batches) == 3, f"实际 {len(batches)} 批")
    check("硬依赖被识别", tool_exec.has_dependency("GenVolumeMesh", "GenSurfaceMesh"))
    check("只读之间无依赖", not tool_exec.has_dependency("GetA", "GetB"))
    both = tool_exec.split_into_batches([{"id": "a", "name": "GenSurfaceMesh"},
                                         {"id": "b", "name": "GenVolumeMesh"}])
    check("批内硬依赖二次拆分（接线原死代码）", len(both) == 2)
    schema = tool_exec.to_openai_schema([{"tool_id": "GetX", "description": "查询"}])
    check("无 schema 时给宽松兜底", schema[0]["function"]["parameters"]["type"] == "object")


async def test_tool_guards() -> None:
    print("\n[3a] 工具运行时护栏（去重 / 超时 / 预算）")
    refl = reflection.ReflectionLoop(enabled=True)
    ex = tool_exec.ToolExecutor(refl, session_id="", sandbox=False, tool_timeout_seconds=0.1)
    calls: list[tuple[str, dict]] = []

    async def counted(name, args):
        calls.append((name, dict(args)))
        return json.dumps({"status": "success", "result": {"ok": True}}, ensure_ascii=False)

    ex._call_mcp = counted
    tc1 = {"id": "g1", "name": "GetAllObjectByType", "args": {"type": 6}}
    r1 = await ex._execute_one(tc1, 1)
    r2 = await ex._execute_one({**tc1, "id": "g2"}, 1)
    check("首次同参调用真实执行", len(calls) == 1 and "success" in r1["result"])
    check("第 2 次同参成功调用被拦截（不执行）", bool(len(calls) == 1 and r2.get("duplicate_call")))
    r3 = await ex._execute_one({**tc1, "id": "g3"}, 1)
    check("第 3 次同参调用判失败", len(calls) == 1 and '"error"' in r3["result"]
          and "DUPLICATE_CALL" in r3["result"])
    # 失败后放行同参重试
    ex2 = tool_exec.ToolExecutor(refl, session_id="", sandbox=False)
    fail_calls = [0]

    async def flaky(name, args):
        fail_calls[0] += 1
        if fail_calls[0] == 1:
            return json.dumps({"status": "error", "message": "timeout"})
        return json.dumps({"status": "success", "result": {"n": 1}})

    ex2._call_mcp = flaky
    await ex2._execute_one({"id": "f1", "name": "GetX", "args": {}}, 1)
    retry = await ex2._execute_one({"id": "f2", "name": "GetX", "args": {}}, 1)
    check("上次失败时同参重试被放行", fail_calls[0] == 2 and "success" in retry["result"])
    # per-tool 超时
    async def hang(name, args):
        await asyncio.sleep(1.0)
        return json.dumps({"status": "success", "result": {}})

    ex3 = tool_exec.ToolExecutor(refl, session_id="", sandbox=False, tool_timeout_seconds=0.05)
    ex3._call_mcp = hang
    tout = await ex3._execute_one({"id": "t1", "name": "GetX", "args": {}}, 1)
    check("单工具超时被硬截断并给可读提示",
          "TOOL_TIMEOUT" in tout["result"] and tout["duration_ms"] < 500,
          f"duration={tout['duration_ms']}ms")


async def test_loop() -> None:
    print("\n[4] 主循环端到端（假 LLM 驱动）")
    cleanup()
    s = sess_mod.AgentSession.load_or_create(SID, title="冒烟")
    refl = reflection.ReflectionLoop(enabled=True, max_rounds=3)
    ex = tool_exec.ToolExecutor(refl, parallel_enabled=True, session_id=SID, sandbox=True)

    plan_args = {"plan_id": "p1", "title": "导弹面网格", "phases": [
        {"id": "1", "title": "几何导入", "children": [{"id": "1.1", "title": "打开工程"}]},
        {"id": "2", "title": "面网格", "children": [{"id": "2.1", "title": "生成面网格"}]}]}
    script = [
        [txt("我先建立计划。"), tc("c1", "update_plan", plan_args), DONE],
        [tc("c2", "GetAllObjectByType", {"type": "face"}), DONE],
        [tc("c3", "update_node_status", {"node_id": "1.1", "status": "done"}), DONE],
        [tc("c4", "GenSurfaceMesh", {"size": 2.0}), DONE],
        [tc("c5", "update_node_status", {"node_id": "2.1", "status": "done"}), DONE],
        [txt("全部完成，网格已生成。"), DONE],
    ]
    fake = FakeLLM(script)
    orig = loop_mod.stream_chat
    loop_mod.stream_chat = fake
    try:
        events = await collect(loop_mod.run_agent_loop("帮我生成导弹面网格", s, ex, refl, max_turns=12))
    finally:
        loop_mod.stream_chat = orig

    types = [e["type"] for e in events]
    check("发出 capabilities 实时发现事件", "capabilities" in types)
    check("发出 plan_update 事件", "plan_update" in types)
    check("发出 tool_result 事件", "tool_result" in types)
    check("正常收尾 done", types[-1] == "done")
    last = events[-1]
    check("收尾原因为 stop", last.get("stop_reason") == "stop", str(last.get("stop_reason")))
    check("计划全部完成", s.planner.is_complete())
    check("role 序列合法", role_sequence_ok(s.history))
    check("LLM 被调用 6 轮", fake.calls == 6, f"实际 {fake.calls}")
    check("工具留痕已落库",
          len(query("SELECT * FROM agent_tool_call WHERE session_id=?", (SID,))) >= 2)
    check("会话消息已持久化",
          len(query("SELECT * FROM chat_message WHERE session_id=?", (SID,))) >= 4)
    check("断点快照已生成（接线原死代码）",
          len(checkpoint.list_checkpoints(SID)) >= 1)
    # 注入不累积：每轮请求消息数不应线性爆炸
    sizes = [len(m) for m in fake.seen_messages]
    check("注入未导致历史无限膨胀", max(sizes) < 40, f"最大 {max(sizes)}")


async def test_early_stop() -> None:
    print("\n[5] 防早停与失败限流")
    cleanup()
    s = sess_mod.AgentSession.load_or_create(SID, title="早停")
    refl = reflection.ReflectionLoop(enabled=True, max_rounds=3)
    ex = tool_exec.ToolExecutor(refl, session_id=SID, sandbox=True)
    plan_args = {"plan_id": "p1", "title": "两步任务", "phases": [
        {"id": "1", "title": "A", "children": [{"id": "1.1", "title": "步骤A"}]},
        {"id": "2", "title": "B", "children": [{"id": "2.1", "title": "步骤B"}]}]}
    # 第 2 轮模型想直接收尾，但计划未完成 → 应被强制续跑
    script = [
        [tc("c1", "update_plan", plan_args), DONE],
        [txt("我觉得差不多了。"), DONE],
        [txt("继续。"), DONE],
        [tc("c2", "update_node_status", {"node_id": "1.1", "status": "done"}), DONE],
        [tc("c3", "update_node_status", {"node_id": "2.1", "status": "done"}), DONE],
        [txt("完成。"), DONE],
    ]
    fake = FakeLLM(script)
    orig = loop_mod.stream_chat
    loop_mod.stream_chat = fake
    try:
        events = await collect(loop_mod.run_agent_loop("做两步任务", s, ex, refl, max_turns=10))
    finally:
        loop_mod.stream_chat = orig
    warns = [e for e in events if e["type"] == "warning" and "自动继续" in e.get("message", "")]
    check("计划未完成时触发 auto_continue", len(warns) >= 1)
    check("续跑后最终完成", s.planner.is_complete())
    check("注入含 auto_continue 标记",
          any("auto_continue" in json.dumps(m, ensure_ascii=False) for ms in fake.seen_messages for m in ms))

    # ask_user 暂停
    cleanup()
    s2 = sess_mod.AgentSession.load_or_create(SID, title="提问")
    fake2 = FakeLLM([[tc("a1", "ask_user", {"question": "用哪个数模？", "options": ["P-01", "P-02"]}), DONE]])
    loop_mod.stream_chat = fake2
    try:
        ev2 = await collect(loop_mod.run_agent_loop("生成网格", s2, ex, refl, max_turns=5))
    finally:
        loop_mod.stream_chat = orig
    check("ask_user 事件被发出", any(e["type"] == "ask_user" for e in ev2))
    check("ask_user 后停止原因为 waiting_user", ev2[-1].get("stop_reason") == "waiting_user")


async def test_failure_limit() -> None:
    print("\n[6] 连续失败达上限转人工")
    cleanup()
    s = sess_mod.AgentSession.load_or_create(SID, title="失败")
    refl = reflection.ReflectionLoop(enabled=True, max_rounds=2)
    ex = tool_exec.ToolExecutor(refl, session_id=SID, sandbox=False)

    async def always_fail(name, args):
        return json.dumps({"status": "error", "message": "连接超时 timeout"})
    ex._call_mcp = always_fail

    script = [[tc(f"f{i}", "GenSurfaceMesh", {"size": 1.0}), DONE] for i in range(6)]
    fake = FakeLLM(script)
    orig = loop_mod.stream_chat
    loop_mod.stream_chat = fake
    try:
        events = await collect(loop_mod.run_agent_loop("生成面网格", s, ex, refl, max_turns=8))
    finally:
        loop_mod.stream_chat = orig
    check("发出 reflection 事件", any(e["type"] == "reflection" for e in events))
    check("达上限后转 ask_user", any(e["type"] == "ask_user" for e in events))
    check("停止原因为 max_reflection_exceeded",
          events[-1].get("stop_reason") == "max_reflection_exceeded",
          str(events[-1].get("stop_reason")))
    check("未跑满 8 轮即收敛", fake.calls <= 4, f"实际 {fake.calls}")
    check("失败后 role 序列仍合法", role_sequence_ok(s.history))


async def test_checkpoint() -> None:
    print("\n[7] 断点保存与恢复")
    cleanup()
    s = sess_mod.AgentSession.load_or_create(SID, title="断点")
    s.planner.create_plan("p1", "三阶段", [
        {"id": "1", "title": "A", "children": [{"id": "1.1", "title": "a1"}]},
        {"id": "2", "title": "B", "children": [{"id": "2.1", "title": "b1"}]},
        {"id": "3", "title": "C", "children": [{"id": "3.1", "title": "c1"}]}])
    s.history.append({"role": "user", "content": "开始"})
    s.planner.update_node("1.1", "done")
    check("阶段完成触发保存", checkpoint.save_if_phase_done(s, 1, 0.0, {"method": [1, 2]}))
    check("同阶段重复不重复保存", not checkpoint.save_if_phase_done(s, 2, 0.0))
    s.planner.update_node("2.1", "done")
    # 第二份也带上知识摘要，验证知识随快照一起留存
    check("第二个阶段完成再存一份",
          checkpoint.save_if_phase_done(s, 3, 0.0, {"method": [1], "param": [1, 2, 3]}))
    cks = checkpoint.list_checkpoints(SID)
    check("快照数为 2", len(cks) == 2, f"实际 {len(cks)}")
    latest = checkpoint.last(SID)
    assert latest is not None
    check("最近快照含知识摘要", "method" in (latest.get("knowledge_json") or ""),
          str(latest.get("knowledge_json")))

    # 恢复：新建会话对象后还原
    s2 = sess_mod.AgentSession(SID)
    s2.planner.clear()
    s2.history = []
    res = checkpoint.restore(s2)
    check("恢复成功", res["ok"], res.get("message", ""))
    check("恢复后计划树回来了", s2.planner.plan is not None)
    done, total = must(s2.planner.plan).progress()
    check("恢复后进度为 2/3", (done, total) == (2, 3), f"{done}/{total}")
    check("恢复后焦点为第三步", must(s2.planner.active_leaf()).title == "c1")


def test_capability_live() -> None:
    print("\n[8] 能力实时发现（新增/删除立即生效）")
    from app.services import capability
    before = len(capability.list_skills())
    execute("""INSERT INTO skill(skill_id,name,domain,trigger,description,created_at,content,enabled)
               VALUES(?,?,?,?,?,?,?,1)""",
            ("smoke-skill-tmp", "冒烟临时技能", "导弹", "冒烟测试", "临时", "2026-01-01", "正文"))
    after = len(capability.list_skills())
    check("新增 Skill 立刻被发现", after == before + 1, f"{before}→{after}")
    matched = capability.match_skills("我要做冒烟测试")
    check("按触发词匹配到新 Skill", any(m["skill_id"] == "smoke-skill-tmp" for m in matched))
    body = capability.skill_body("smoke-skill-tmp")
    check("read_skill 能取到正文", body.get("content") == "正文")
    execute("DELETE FROM skill WHERE skill_id=?", ("smoke-skill-tmp",))
    check("删除后立刻消失", len(capability.list_skills()) == before)
    check("删除后不再匹配", not any(m["skill_id"] == "smoke-skill-tmp"
                                    for m in capability.match_skills("冒烟测试")))


def test_recursive_import() -> None:
    print("\n[10] Skill 递归导入与资源读取")
    import tempfile
    from app.api import tools as tools_api
    from app.services import capability as cap

    with tempfile.TemporaryDirectory(prefix="rglob-") as td:
        root = Path(td)
        # 两层嵌套：<root>/<domain>/<skill>/SKILL.md —— 原一层 glob 扫不到
        deep = root / "missile" / "deep-skill"
        deep.mkdir(parents=True)
        (deep / "SKILL.md").write_text(
            "---\nname: 深层导弹技能\ndescription: 递归导入验证\nversion: 3.1.0\n---\n正文内容",
            encoding="utf-8")
        (deep / "references").mkdir()
        (deep / "references" / "params.md").write_text("首层高度 0.01mm", encoding="utf-8")

        class FakeReq:
            cookies = {"cfd_uid": "u-admin"}
            headers: dict = {}
        req = cast(Request, FakeReq())
        res = tools_api.import_skills({"dir": str(root)}, req)
        check("rglob 扫到两层嵌套 SKILL.md", res["scanned"] == 1 and res["imported"] == 1,
              str(res))
        check("自动按目录推断领域", res["found"][0]["domain"] == "missile")
        check("资源文件被识别", res["found"][0]["resources"] == 1)
        sid = must(one("SELECT skill_id FROM skill WHERE source_path=?",
                       (str(deep / "SKILL.md"),)))["skill_id"]
        check("tags 仍是数组契约（未被 dict 污染）",
              isinstance(cap.skill_body(sid)["tags"], list))
        check("资源清单可列出", cap.skill_resources(sid) == ["references/params.md"])
        r2 = tools_api.import_skills({"dir": str(root)}, req)
        check("递归导入同样幂等", r2["imported"] == 0 and r2["updated"] == 1)
        content = tools_api.read_skill_resource(sid, "references/params.md", req)
        check("资源正文可读", "0.01mm" in content["content"])
        try:
            tools_api.read_skill_resource(sid, "../../etc/passwd", req)
            check("路径逃逸被拦截", False)
        except Exception as exc:
            check("路径逃逸被拦截", "非法" in str(exc) or "越出" in str(exc))
        execute("DELETE FROM skill WHERE skill_id=?", (sid,))


def test_remote_dedup() -> None:
    print("\n[11] 远程工具去重与 schema")
    from app.services import capability as cap
    raw = cap.list_remote_tools(dedup=False)
    ded = cap.list_remote_tools(dedup=True)
    check("去重后数量不增加", len(ded) <= len(raw), f"{len(raw)}→{len(ded)}")
    names = [t["tool_id"] for t in ded]
    check("去重后无重名", len(names) == len(set(names)))
    check("远程工具带 schema 字段", all("schema" in t for t in ded))
    check("远程工具带 endpoint 路由", all("endpoint" in t for t in ded))
    d = cap.discover("查询当前工程的所有面对象", top_tools=8)
    top = [t["tool_id"] for t in d["remote_tools"]]
    check("中文意图映射把查询工具排前", any("GetAllObject" in n for n in top), str(top[:4]))


def test_knowledge_channel() -> None:
    print("\n[9] 知识通道接线（原 DeepAgent 为空架子）")
    text, groups = loop_mod._knowledge_for("导弹弹身水密自由边不为零怎么处理")
    check("场景识别出领域", loop_mod._detect_scene("导弹弹身水密")["domain"] == "导弹")
    check("知识分组非空", bool(groups), str(groups))
    check("渲染文本含处理方法标题", "处理方法" in text or "参数基线" in text, text[:100])
    empty_text, empty_groups = loop_mod._knowledge_for("完全无关的闲聊内容")
    check("无场景时不硬造知识", not empty_groups)
    rendered = context.render_knowledge({"method": [{"title": "补洞", "summary": "先缝合"}]})
    check("render_knowledge 输出结构化文本", "补洞" in rendered)


def test_scene_single_source() -> None:
    """防回归：两条路线的场景识别必须同源同口径。

    历史缺陷：chat.py 与 agent/loop.py 各写一份 _detect_scene，
    loop 版只认「导弹」不认「弹身/机翼/卫星」，实测 5 场景中 3 个不一致，
    导致同一问题在智能体模式下取不到知识。现统一走 services/scene.py。
    """
    print("\n[10] 场景识别单一权威（防两条路线口径漂移）")
    from app.api.chat import _detect_scene as chat_scene
    from app.services.scene import detect_scene as authoritative

    cases = ["弹身自由边不为零怎么处理", "机翼网格最小角偏低", "船舶水动力网格",
             "卫星返回舱热流", "火箭尾段加密", "短舱各向异性", "MAC 比例怎么给", ""]
    drift = [c for c in cases
             if not (chat_scene(c) == loop_mod._detect_scene(c) == authoritative(c))]
    check("两条路线与权威实现完全一致", not drift, str(drift))

    # 只说部件不说领域时，也必须能反推领域（否则知识通道静默失效）
    check("弹身 → 导弹", authoritative("弹身自由边")["domain"] == "导弹")
    check("机翼 → 飞机", authoritative("机翼最小角")["domain"] == "飞机")
    check("卫星 → 航天", authoritative("卫星返回舱")["domain"] == "航天")
    # 长词优先：「空天飞机」不能被「飞机」抢先命中
    check("空天飞机不被误判为飞机", authoritative("空天飞机边界层")["domain"] == "空天飞机")
    # 未识别时返回空串而非缺键，调用方可安全 .get()
    s = authoritative("完全无关内容")
    check("未识别返回三空键", s == {"domain": "", "part": "", "stage": ""}, str(s))


async def test_agent_registry() -> None:
    """智能体注册表：新增/分类/挂载裁剪/总调度委派/防递归。"""
    print("\n[11] 智能体注册表与互调")
    from app.services import agent_registry as reg
    reg.ensure_seed()

    d = reg.dispatcher()
    check("种子含总调度", d is not None and d["is_dispatcher"] == 1)
    assert d is not None
    check("种子含业务智能体", any(a["category"] == "business" for a in reg.list_agents()))
    check("目录不含自己", all(a["agent_id"] != d["agent_id"]
                              for a in reg.catalog(exclude_id=d["agent_id"])))

    # 新增：挂一个只读工具 + 一个不存在的 Skill（验证失效 id 自然裁掉）
    aid = reg.save_agent({"name": "冒烟测试智能体", "category": "function",
                          "description": "只做只读查询", "tools": ["GetAllObjectByType"],
                          "skills": ["sk-not-exist"]})
    a = reg.get_agent(aid)
    check("新增智能体可读回", a is not None and a["tools"] == ["GetAllObjectByType"])
    assert a is not None
    caps = {"tools": [{"tool_id": "GetAllObjectByType"}, {"tool_id": "GenSurfaceMesh"}],
            "remote_tools": [{"tool_id": "DeleteObject", "remote_name": "DeleteObject"}],
            "tool_total": 2, "remote_total": 1,
            "skills": [{"skill_id": "sk-x"}], "matched_skills": [{"skill_id": "sk-x"}]}
    cut = reg.filter_caps(caps, a)
    check("挂载白名单裁剪平台工具", [t["tool_id"] for t in cut["tools"]] == ["GetAllObjectByType"])
    check("挂载白名单裁剪远程工具", cut["remote_tools"] == [])
    check("失效 Skill id 被裁掉", cut["skills"] == [] and cut["matched_skills"] == [])
    check("空白名单 = 不限制", reg.filter_caps(caps, {"tools": [], "skills": []})["tool_total"] == 2)

    # 内置不可删；自建可删
    try:
        reg.delete_agent(reg.DISPATCHER_ID)
        builtin_protected = False
    except Exception:
        builtin_protected = True
    check("内置智能体不可删除", builtin_protected)

    # 总调度委派：假 LLM 第一轮 call_agent，子智能体（同一假 LLM 续脚本）直接给结论
    cleanup()
    s = sess_mod.AgentSession.load_or_create(SID, title="调度")
    refl = reflection.ReflectionLoop(enabled=True, max_rounds=3)
    ex = tool_exec.ToolExecutor(refl, session_id=SID, sandbox=True)
    script = [
        [tc("d1", "call_agent", {"agent_id": aid, "task": "查询当前工程面对象数量"}), DONE],
        [txt("子智能体结论：共 12 个面对象。"), DONE],           # 子智能体第 1 轮
        [txt("汇总：工程含 12 个面对象，任务完成。"), DONE],      # 父级第 2 轮
    ]
    fake = FakeLLM(script)
    orig = loop_mod.stream_chat
    loop_mod.stream_chat = fake
    try:
        events = await collect(loop_mod.run_agent_loop(
            "帮我查一下面对象", s, ex, refl, agent=d, max_turns=8))
    finally:
        loop_mod.stream_chat = orig
    types = [e["type"] for e in events]
    check("发出 agent_call 委派事件", "agent_call" in types)
    results = [e for e in events if e["type"] == "agent_result"]
    check("收到子智能体结果", len(results) == 1 and results[0]["ok"])
    check("子智能体结论回传", "12 个面" in results[0]["answer"])
    check("子会话独立落库", one("SELECT session_id FROM chat_session WHERE session_id=?",
                                (f"{SID}--{aid}",)) is not None)
    check("父级正常收尾", types[-1] == "done" and events[-1]["stop_reason"] == "stop")
    check("role 序列合法（互调后）", role_sequence_ok(s.history))

    # 普通智能体看不到 call_agent 工具；总调度看得到
    seen_tools: list = []

    async def spy(messages, tools=None, system_prompt="", **kw):
        seen_tools.append([t["function"]["name"] for t in (tools or [])])
        yield txt("好的。")
        yield DONE
    loop_mod.stream_chat = spy
    try:
        await collect(loop_mod.run_agent_loop("查对象", s, ex, refl, agent=a, max_turns=2))
        plain_has = any("call_agent" in ts for ts in seen_tools)
        seen_tools.clear()
        await collect(loop_mod.run_agent_loop("查对象", s, ex, refl, agent=d, max_turns=2))
        disp_has = any("call_agent" in ts for ts in seen_tools)
    finally:
        loop_mod.stream_chat = orig
    check("普通智能体不暴露 call_agent", not plain_has)
    check("总调度暴露 call_agent", disp_has)

    # 深度兜底：call_depth 达上限时即使是调度器也不再暴露互调
    seen_tools.clear()
    loop_mod.stream_chat = spy
    try:
        await collect(loop_mod.run_agent_loop("查对象", s, ex, refl, agent=d,
                                              call_depth=loop_mod.MAX_CALL_DEPTH, max_turns=2))
    finally:
        loop_mod.stream_chat = orig
    check("深度上限防递归", not any("call_agent" in ts for ts in seen_tools))

    reg.delete_agent(aid)
    check("自建智能体可删除", reg.get_agent(aid) is None)
    for sql in ("DELETE FROM chat_message WHERE session_id=?",
                "DELETE FROM chat_session WHERE session_id=?"):
        execute(sql, (f"{SID}--{aid}",))


def test_review_fixes() -> None:
    print("\n[审查修复] 事件契约/验收回滚/去重/闸门/紧凑解析")
    from app.services.agent import verifier as ver
    from app.services.agent.event_schema import AgentEventType, parse_event
    # H1：4 类新事件可解析
    for t in ("verification", "acceptance", "note", "memory"):
        check(f"事件 {t} 已登记且可解析",
              t in {e.value for e in AgentEventType}
              and parse_event({"type": t}) is not None)
    # M1：验收失败可回滚已完成节点
    px = planner.HierarchicalPlanner(SID + "-rv", max_depth=3)
    px.create_plan("rv1", "测试", [{"id": "s1", "title": "步骤1"},
                                    {"id": "s2", "title": "步骤2"}])
    px.update_node("s1", "done")
    px.update_node("s2", "done")
    check("回滚前计划完成", px.is_complete())
    check("验收回滚成功", px.reopen_completed_for_acceptance() and not px.is_complete())
    execute("DELETE FROM agent_plan WHERE session_id=?", (SID + "-rv",))
    # M4：结构化成功判定（非标准 JSON 不误判）
    check("验收紧凑 false 识别", ver.parse_acceptance('{"pass":false,"missing":[]}')["pass"] is False)
    check("验收带前后文字的紧凑 false",
          ver.parse_acceptance("结论：{\"pass\":false} 请修正")["pass"] is False)
    # M5：错误回执不进闸门
    check("错误回执闸门跳过",
          ver.evaluate_gate("DealWatertight", json.dumps(
              {"status": "error", "message": "failed"})) is None)
    check("无指标成功回执闸门跳过", ver.evaluate_gate("DealWatertight", json.dumps(
        {"status": "success", "result": {"note": "done"}})) is None)


def test_skill_lint_and_mount_priority() -> None:
    print("\n[13b] Skill 治理 lint 与挂载优先（P1-6）")
    from app.services import skill_lint, capability
    issues = skill_lint.lint_skill('用 enable_tool_group("missile") 开启分组')
    check("lint 识别废弃 API", any(i["code"] == "deprecated_api" for i in issues))
    check("lint error 阻断", not skill_lint.lint_ok(issues))
    check("lint 干净正文通过", skill_lint.lint_ok(skill_lint.lint_skill("正常 Skill 正文")))
    check("lint 超长正文告警", any(i["code"] == "body_too_long" for i in
          skill_lint.lint_skill("x" * 13000)))
    # 挂载优先：未挂载高分 vs 挂载低分，挂载应排前
    pool = [
        {"skill_id": "s-normal", "name": "missile", "trigger": "导弹",
         "description": "导弹", "tags": [], "facet_tags": [], "domain": "",
         "content": ""},
        {"skill_id": "s-mounted", "name": "other", "trigger": "", "description": "",
         "tags": [], "facet_tags": [], "domain": "", "content": ""},
    ]
    # 给挂载项一点基础分（通过 boost），即使关键词完全不匹配
    matched = capability.match_skills("导弹", limit=2, skills=pool,
                                      boost_ids={"s-mounted"})
    check("挂载 Skill 被优先返回", any(s["skill_id"] == "s-mounted" for s in matched),
          str([s["skill_id"] for s in matched]))


def test_memory_write_loop() -> None:
    print("\n[12b] 记忆写入闭环（P1-5）")
    from app.services.agent import loop_builtin as lb
    from app.repo import approval_repo as apr
    stub = type("S", (), {"id": SID, "planner": None, "context": None,
                          "kb_cache": {}})()
    out = must(lb._handle_internal({"name": "propose_memory", "args": {
        "kind": "param", "key": "弹体直径", "value": "388.5mm",
        "evidence": "GetMissileDimensions 回执 body_diameter=388.5", "domain": "导弹"}},
        session=stub, agent=None))
    check("propose_memory 提交待审", "待审" in out.get("message", ""), out.get("message", ""))
    pending = apr.list_items(module="memory")
    hit = [p for p in pending if "弹体直径" in (p.get("title") or "")]
    check("待审项落库", bool(hit))
    if hit:
        check("待审项带依据", "GetMissileDimensions" in (hit[0].get("summary") or ""))
        apr.delete_item(hit[0]["uid"])
    bad = must(lb._handle_internal({"name": "propose_memory", "args": {
        "kind": "param", "value": "x"}}, session=stub, agent=None))
    check("无 evidence 被拒", "evidence" in bad.get("message", ""))


async def test_subagent_handoff() -> None:
    print("\n[11b] 子智能体结构化交接（P1-4）")
    from app.services.agent import loop as lp
    target = {"agent_id": "test-agent", "name": "测试智能体",
              "category_label": "测试", "persona": "", "skills": "[]",
              "tools": "[]", "model_id": "", "memory_enabled": 1}
    stub_exec = tool_exec.ToolExecutor(reflection.ReflectionLoop(), sandbox=True)

    # 用 monkeypatch 让子循环产出一段带指标与证据 ID 的结论
    orig = lp.stream_chat
    def fake_stream(messages, tools=None, system_prompt="", **kw):
        async def gen():
            yield {"type": "text_chunk", "delta": "面网格完成\n| 最小角 | 15.2 |\n- object_id=12345 水密通过\n"}
            yield {"type": "done", "stop_reason": "stop"}
        return gen()
    lp.stream_chat = fake_stream
    try:
        res = await lp._run_sub_agent(
            target, "做面网格", SID, stub_exec, 0, call_id="handoff-test")
    finally:
        lp.stream_chat = orig
    ro = res.get("result_object") or {}
    check("交接含 summary", bool(ro.get("summary")) and "面网格完成" in ro["summary"])
    check("交接提取 artifacts", any("最小角" in a for a in ro.get("artifacts", [])),
          str(ro.get("artifacts")))
    check("交接提取 evidence", any("12345" in e for e in ro.get("evidence", [])),
          str(ro.get("evidence")))
    check("交接含置信度与 need_human", "confidence" in ro and "need_human" in ro)


def test_context_v2() -> None:
    print("\n[1c] 上下文引擎 v2（P1-1）")
    from app.services.agent import context as ctx_mod
    # token 口径
    check("token 估算可用", ctx_mod.context_tokens("导弹网格生成") > 0)
    check("空文本 token=0", ctx_mod.context_tokens("") == 0)
    # 槽位式压缩保留精确参数
    hist = ([{"role": "user", "content": f"旧消息{i}"} for i in range(5)]
            + [{"role": "assistant", "content": "弹体直径 D=388.5mm，根弦长=120.3"}
               for _ in range(2)]
            + [{"role": "assistant", "content": "object_id=12345 的水密检查失败，自由边 2 条"}]
            + [{"role": "user", "content": f"近期{i}"} for i in range(20)])
    compressed = ctx_mod.compress_history_slots(hist, recent_keep=5)
    check("长历史触发压缩", len(compressed) < len(hist))
    check("槽位保留精确参数", "388.5" in compressed[0].get("content", ""))
    check("槽位保留对象ID", "12345" in compressed[0].get("content", ""))
    # 草稿纸工具
    from app.services.agent import loop_builtin as lb
    stub = type("S", (), {"id": SID + "-note", "planner": None, "context": None,
                          "kb_cache": {}})()
    w = must(lb._handle_internal({"name": "write_note", "args": {"key": "弹径", "value": "388.5mm"}},
                                 session=stub, agent=None))
    check("write_note 写入成功", "已保存" in w.get("message", ""))
    r = must(lb._handle_internal({"name": "read_note", "args": {"key": "弹径"}},
                                 session=stub, agent=None))
    check("read_note 精确取回", "388.5mm" in r.get("message", ""))
    lst = must(lb._handle_internal({"name": "read_note", "args": {}}, session=stub, agent=None))
    check("read_note 列键", "弹径" in lst.get("message", ""))
    execute("DELETE FROM agent_note WHERE session_id=?", (SID + "-note",))


def test_verifier_and_plan_lifecycle() -> None:
    print("\n[1b] 结果级验证与计划生命周期（P1-2/P1-3）")
    from app.services.agent import verifier as ver
    # 闸门接入：水密自由边 > 0 判失败
    g = ver.evaluate_gate("DealWatertight", json.dumps(
        {"status": "success", "result": {"free_edge_count": 2}}))
    check("水密闸门识别自由边", g is not None and not g["pass"] and g["actual"] == 2,
          str(g))
    g0 = ver.evaluate_gate("DealWatertight", json.dumps(
        {"status": "success", "result": {"free_edge_count": 0}}))
    check("水密闸门通过（自由边0）", g0 is not None and g0["pass"])
    check("无映射工具不误判", ver.evaluate_gate("GetX", json.dumps({"status": "success"})) is None)
    check("验收解析 pass=true", ver.parse_acceptance('{"pass": true, "missing": []}')["pass"] is True)
    check("验收解析未通过", ver.parse_acceptance("验收未通过：缺少质量检查")["pass"] is False)

    # 父子一致性：父节点不能越过未完成子节点标 done
    p = planner.HierarchicalPlanner(SID + "-lc", max_depth=3)
    p.create_plan("lc1", "测试", [{"id": "a", "title": "阶段A", "children": [
        {"id": "a1", "title": "步骤1"}, {"id": "a2", "title": "步骤2"}]}])
    msg = p.update_node("a", "done")
    check("父节点越过子节点标 done 被拒", "Error" in msg, msg)
    # 完成全部子节点后父节点自动 done
    p.update_node("a1", "done")
    p.update_node("a2", "done")
    check("子节点全完成后父自动 done", must(p._find_node("a")).status == "done")
    # plan_id 变化且结构为全新任务 → 新任务重建，不继承旧 done
    p.create_plan("lc2", "新任务", [{"id": "b", "title": "步骤B"}])
    pl2 = must(p.plan)
    check("新 plan_id 触发重建", pl2.id == "lc2" and len(pl2.children) == 1)
    check("重建不继承旧任务节点", p._find_node("a1") is None)
    # acceptance 字段持久化往返
    p3 = planner.HierarchicalPlanner(SID + "-acc", max_depth=3)
    p3.create_plan("ac1", "验收测试", [{"id": "x", "title": "检查",
                                        "acceptance": "最小角>10°"}])
    p4 = planner.HierarchicalPlanner(SID + "-acc", max_depth=3)
    nx = must(p4._find_node("x"))
    check("acceptance 持久化往返", nx.acceptance == "最小角>10°", nx.acceptance)
    for sql in ("DELETE FROM agent_plan WHERE session_id=?",):
        execute(sql, (SID + "-lc",))
        execute(sql, (SID + "-acc",))


async def test_turn_trace() -> None:
    print("\n[3c] 逐轮 trace 与 stop_reason 拆分（P0-6）")
    cleanup()
    execute("DELETE FROM agent_turn_trace WHERE session_id=?", (SID,))
    s = sess_mod.AgentSession.load_or_create(SID, title="trace")
    refl = reflection.ReflectionLoop(enabled=True)
    ex = tool_exec.ToolExecutor(refl, session_id=SID, sandbox=True, run_id="run-trace-test")
    script = [[txt("完成"), DONE]]
    fake = FakeLLM(script)
    orig = loop_mod.stream_chat
    loop_mod.stream_chat = fake
    try:
        events = await collect(loop_mod.run_agent_loop("做个网格", s, ex, refl,
                                                       max_turns=5, run_id="run-trace-test"))
    finally:
        loop_mod.stream_chat = orig
    rows = query("SELECT * FROM agent_turn_trace WHERE session_id=? ORDER BY turn", (SID,))
    check("每轮写入一条 trace", len(rows) >= 1, f"实际 {len(rows)}")
    if rows:
        r = rows[0]
        check("trace 记录 run_id", r.get("run_id") == "run-trace-test", str(r.get("run_id")))
        check("trace 记录 stop_reason", bool(r.get("stop_reason")), str(r.get("stop_reason")))
        check("trace 记录 prompt 规模", (r.get("sys_chars") or 0) > 0)
    check("正常收尾仍为 stop", events[-1].get("stop_reason") == "stop")
    # 时间预算耗尽应报 time_budget_exhausted（而非混淆为 max_turns）
    s2 = sess_mod.AgentSession.load_or_create(SID, title="budget")
    fake2 = FakeLLM([[txt("慢"), DONE]])
    loop_mod.stream_chat = fake2
    try:
        ev2 = await collect(loop_mod.run_agent_loop("预算测试", s2, ex, refl,
                                                    max_turns=5, max_seconds=-1,
                                                    run_id="run-budget-test"))
    finally:
        loop_mod.stream_chat = orig
    check("时间预算耗尽单独报 time_budget_exhausted",
          ev2[-1].get("stop_reason") == "time_budget_exhausted",
          str(ev2[-1].get("stop_reason")))
    execute("DELETE FROM agent_turn_trace WHERE session_id=?", (SID,))


def test_orphan_tool_history() -> None:
    print("\n[3b] 历史孤儿 tool 消息清洗（P0-1）")
    h = [
        {"role": "tool", "tool_call_id": "a", "content": "1"},
        {"role": "tool", "tool_call_id": "b", "content": "2"},
        {"role": "user", "content": "问题"},
        {"role": "tool", "tool_call_id": "c", "content": "3"},
    ]
    cleaned = sess_mod.drop_orphan_leading_tools(h)
    check("头部连续 tool 被清掉", cleaned[0]["role"] == "user" and len(cleaned) == 2,
          str(cleaned))
    trimmed = sess_mod.trim_history(h, keep=40)
    check("trim_history 短历史分支同样清洗", trimmed[0]["role"] == "user")
    exactly = ([{"role": "tool", "content": str(i)} for i in range(3)]
               + [{"role": "user", "content": f"u{i}"} for i in range(37)])
    check("恰好 keep 条时首条非 tool",
          sess_mod.trim_history(exactly, keep=40)[0]["role"] == "user")
    # 线上两个真实会话（只读加载，不 persist）
    for sid in ("muy38e1f2c66d9d", "muy3a052fc8281d"):
        if not chat_repo.session_exists(sid):
            print(f"  SKIP  {sid} 不在当前库中")
            continue
        s = sess_mod.AgentSession(sid)
        first_role = s.history[0]["role"] if s.history else "empty"
        check(f"{sid} 加载后首条非 tool", first_role != "tool", first_role)


async def main() -> int:
    from app.main import startup as _app_startup
    _app_startup()
    print("=" * 60)
    print("智能体核心回归（DeepAgent 移植验收）")
    print("=" * 60)
    test_planner()
    test_reflection()
    test_batches()
    test_review_fixes()
    test_skill_lint_and_mount_priority()
    test_memory_write_loop()
    await test_subagent_handoff()
    test_context_v2()
    test_verifier_and_plan_lifecycle()
    await test_tool_guards()
    await test_loop()
    await test_early_stop()
    await test_failure_limit()
    await test_checkpoint()
    test_capability_live()
    test_recursive_import()
    test_remote_dedup()
    test_knowledge_channel()
    test_scene_single_source()
    await test_agent_registry()
    await test_turn_trace()
    test_orphan_tool_history()
    cleanup()
    execute("DELETE FROM agent_plan WHERE session_id=?", (SID + "-d4",))
    print("\n" + "=" * 60)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    print("=" * 60)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        with use_fake_vector_store():
            rc = asyncio.run(main())
    finally:
        try:
            if _db_mod._conn is not None:
                _db_mod._conn.close()
                _db_mod._conn = None
            _SMOKE_TMP.cleanup()
        except Exception:
            pass
    sys.exit(rc)
