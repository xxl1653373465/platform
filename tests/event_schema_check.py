"""SSE 事件共享 schema + 请求模型离线契约检查（v3.33）。

双向锁定契约漂移：
  S1 后端发射器（loop/llm_stream/agent_mode）出现的 "type" 字面量 ⊆ AgentEventType
  S2 前端 flow-pipeline.js 的 case 分支 ⊇ PIPELINE_CONTRACT（16 类）
  S3 README 契约段落列出的 16 个名字 == PIPELINE_CONTRACT
  S4 18 类事件代表载荷均可 parse_event 类型化
  S5 未登记类型 parse_event 抛 ValueError
  R1 请求模型 exclude_unset 保留「键缺失 vs 键为 None」区别（correct 回退口径）
  R2 from 别名 round-trip；默认值与原 .get 口径一致
  R3 非法类型在边界被拒（422 语义），合法数字字符串 lax 强转（与原 int() 一致）

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\event_schema_check.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def main():
    from app.services.agent.event_schema import (AgentEventType, PIPELINE_CONTRACT, ToolCallEvent,
                                                 parse_event)
    from app.api import schemas

    # ---- S1 后端发射名 ⊆ 枚举 ----
    # 排除 JSON Schema 工具定义里的 "type": "string"/"object"/... 误报
    schema_kw = {"string", "object", "array", "function", "integer", "number", "boolean"}
    emitted = set()
    for rel in ("backend/app/services/agent/loop.py",
                "backend/app/services/agent/loop_builtin.py",
                "backend/app/services/agent/llm_stream.py",
                "backend/app/api/agent_mode.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        emitted |= set(re.findall(r'"type":\s*"([a-z_]+)"', src)) - schema_kw
    catalog = {e.value for e in AgentEventType}
    rec("S1: 发射名全部登记", emitted <= catalog, f"未登记: {emitted - catalog}")
    rec("S1: 发射覆盖契约 16 类", PIPELINE_CONTRACT <= emitted | {"session"},
        f"缺: {PIPELINE_CONTRACT - emitted}")

    # ---- S2 前端 case ⊇ 契约 ----
    fe = (ROOT / "frontend/assets/js/flow-pipeline.js").read_text(encoding="utf-8")
    cases = set(re.findall(r"case '([a-z_]+)'", fe))
    rec("S2: 前端管道覆盖 16 类契约", PIPELINE_CONTRACT <= cases, f"缺: {PIPELINE_CONTRACT - cases}")

    # ---- S3 README 契约段 == PIPELINE_CONTRACT ----
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"事件 → 管道动作契约（16 类.*?`done`[^。]*。", readme, re.S)
    names = set(re.findall(r"`([a-z_]+)`", m.group(0))) if m else set()
    rec("S3: README 契约与枚举一致", names == set(PIPELINE_CONTRACT),
        f"README={sorted(names)}")

    # ---- S4 代表载荷类型化 ----
    samples = {
        "session": {"type": "session", "session_id": "s1", "sandbox": "sb", "route": "agent",
                    "user_seq": 3, "agent_id": "a1", "agent_name": "编排"},
        "capabilities": {"type": "capabilities", "tool_total": 12, "remote_total": 3,
                         "exposed": 9, "skills": ["网格流程"], "agent": "编排"},
        "knowledge": {"type": "knowledge", "groups": {"导弹": 4}},
        "plan_update": {"type": "plan_update", "plan": {"plan_id": "p1", "phases": []}},
        "tool_call": {"type": "tool_call", "id": "c1", "name": "query_knowledge",
                      "args": {"part": "弹身"}, "truncated_args": False, "turn": 2},
        "tool_result": {"type": "tool_result", "id": "c1", "name": "query_knowledge",
                        "args": {}, "result": "ok", "error": None, "duration_ms": 42,
                        "verdict": "success", "turn": 2},
        "reflection": {"type": "reflection", "verdict": "failed", "summary": "s",
                       "root_cause": "rc", "suggestions": ["重试"]},
        "agent_call": {"type": "agent_call", "id": "c2", "agent_id": "a2",
                       "agent_name": "网格", "task": "t", "turn": 3},
        "agent_result": {"type": "agent_result", "id": "c2", "agent_id": "a2", "ok": True,
                         "answer": "done", "turns": 2, "session_id": "s2", "duration_ms": 900},
        "sub_event": {"type": "sub_event", "call_id": "c2", "agent_id": "a2",
                      "agent_name": "网格", "event": {"type": "tool_call", "id": "x"}},
        "skill": {"type": "skill", "skill_id": "k1", "name": "网格流程", "content": "..."},
        "ask_user": {"type": "ask_user", "id": "q1", "question": "确认?", "options": ["是", "否"]},
        "warning": {"type": "warning", "message": "超时上限", "plan": None},
        "error": {"type": "error", "code": "llm_error", "message": "失败",
                  "detail": "d", "retryable": False},
        "text_chunk": {"type": "text_chunk", "delta": "你好"},
        "reasoning_chunk": {"type": "reasoning_chunk", "delta": "思考中"},
        "turn_reset": {"type": "turn_reset", "turn": 2, "note": "正在调用工具"},
        "tool_approval_required": {"type": "tool_approval_required", "id": "c3", "name": "DealWatertight", "args": {}, "turn": 2},
        "verification": {"type": "verification", "passed": False, "gates": [], "summary": "s"},
        "acceptance": {"type": "acceptance", "pass": False, "missing": [], "fix_suggestion": "x"},
        "note": {"type": "note", "key": "k", "message": "m"},
        "memory": {"type": "memory", "message": "m"},
        "done": {"type": "done", "stop_reason": "completed", "turns": 4,
                 "usage": {"input": 100, "output": 50}, "elapsed_ms": 1200,
                 "plan": None, "message": {"role": "assistant", "content": "结论"}},
        "usage": {"type": "usage", "input": 10, "output": 5},
    }
    ok, bad = True, []
    for t, ev in samples.items():
        try:
            parsed = parse_event(ev)
            if parsed.type != t:
                ok = False; bad.append(t)
        except Exception as exc:
            ok = False; bad.append(f"{t}:{exc}")
    rec("S4: 全类代表载荷可类型化", ok and len(samples) == len(catalog), f"bad={bad}")
    tc_ev = parse_event(samples["tool_call"])
    rec("S4: extra 字段容忍（turn 透传）", isinstance(tc_ev, ToolCallEvent) and tc_ev.turn == 2)

    # ---- S5 未登记类型 ----
    try:
        parse_event({"type": "not_registered"})
        rec("S5: 未登记类型拒绝", False)
    except ValueError:
        rec("S5: 未登记类型拒绝", True)

    # ---- R1 exclude_unset 保留缺失/None 区别 ----
    d = schemas.CorrectRequest(corrected_class="gap").model_dump(exclude_unset=True, by_alias=True)
    rec("R1: 缺省键不出现（corrected_part 回退 cls 口径）", "corrected_part" not in d)
    d2 = schemas.CorrectRequest(corrected_class="gap", corrected_part=None).model_dump(exclude_unset=True)
    rec("R1: 显式 None 保留", "corrected_part" in d2 and d2["corrected_part"] is None)

    # ---- R2 别名与默认值 ----
    h = schemas.FlowHandoverRequest.model_validate({"from": "mesh", "cleanFiles": ["a.stp"]})
    hd = h.model_dump(exclude_unset=True, by_alias=True)
    rec("R2: from 别名还原", hd.get("from") == "mesh" and "from_" not in hd)
    rec("R2: 训练默认值原口径", schemas.TrainRunRequest().model_dump() == {
        "train_type": "incremental", "base_model": "M-SEG", "epochs": 8, "lr": 0.001,
        "batch_size": 16, "input_size": 640, "dataset_dir": None})
    rec("R2: 检索默认 top_k", schemas.VectorQueryRequest().top_k == 10
        and schemas.KnowledgeQARequest().top_k == 6)

    # ---- R3 边界类型校验 ----
    rec("R3: 数字字符串 lax 强转（原 int() 口径）",
        schemas.TrainRunRequest.model_validate({"epochs": "12"}).epochs == 12)
    try:
        schemas.TrainRunRequest.model_validate({"epochs": "abc"})
        rec("R3: 非法类型拒绝", False)
    except Exception:
        rec("R3: 非法类型拒绝", True)
    rec("R3: 额外键忽略（原 dict 口径）",
        schemas.InferenceRequest.model_validate({"model_dir": "E:/m", "unknown_key": 1}).model_dump(
            exclude_unset=True) == {"model_dir": "E:/m"})

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("事件契约与请求模型检查全部通过")


if __name__ == "__main__":
    main()
