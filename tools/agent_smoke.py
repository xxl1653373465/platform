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
import sys
from pathlib import Path
from typing import cast

from fastapi import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("MESH_SANDBOX", "1")

from app.core.db import init_db, execute, one, query          # noqa: E402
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


async def main() -> int:
    init_db()
    print("=" * 60)
    print("智能体核心回归（DeepAgent 移植验收）")
    print("=" * 60)
    test_planner()
    test_reflection()
    test_batches()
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
    cleanup()
    execute("DELETE FROM agent_plan WHERE session_id=?", (SID + "-d4",))
    print("\n" + "=" * 60)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    print("=" * 60)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
