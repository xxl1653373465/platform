"""多智能体并行调度（_stream_call_agent_batch）离线回归测试。

验证：
  P1 多个 call_agent 同批启动：全部 agent_call 先于首个 agent_result 发出，总耗时显著低于串行之和。
  P2 实时 sub_event 交错转发且 call_id 各自独立不串台；先完成的子智能体先发 agent_result。
  P3 单个子智能体抛异常不影响同批其他子智能体正常返回。
  P4 客户端提前关闭生成器时，所有未完成子任务被 cancel 回收，不留孤儿任务。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\parallel_agents_check.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.agent import loop as agent_loop  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


async def _run_tests() -> None:
    orig_run_sub = agent_loop._run_sub_agent
    cancelled_flags: dict[str, bool] = {}

    async def fake_sub(target, task, parent_sid, executor, call_depth, *,
                       call_id="", on_event=None, budget_seconds=60.0,
                       enable_thinking=False, parent_reflection=None, parent_max_turns=12,
                       approval_callback=None, require_write_approval=True, **kw):
        aid = target["agent_id"]
        if aid == "boom":
            await asyncio.sleep(0.05)
            raise RuntimeError("模拟子智能体异常")
        delay = {"fast": 0.10, "mid": 0.22, "slow": 0.30, "hang": 5.0}.get(aid, 0.10)
        try:
            if on_event:
                await on_event({"type": "text_chunk", "delta": f"start-{aid}"})
            await asyncio.sleep(delay)
            if on_event:
                await on_event({"type": "text_chunk", "delta": f"end-{aid}"})
        except asyncio.CancelledError:
            cancelled_flags[call_id] = True
            raise
        return {
            "agent_id": aid,
            "name": target["name"],
            "answer": f"done:{task}",
            "ok": True,
            "turns": 1,
            "session_id": f"sub-{aid}",
            "elapsed_ms": int(delay * 1000),
            "usage": {"input": 10, "output": 5, "total": 15},
            "result_object": {"summary": f"ok-{aid}", "confidence": 0.9},
        }

    agent_loop._run_sub_agent = fake_sub  # type: ignore[assignment]
    try:
        # ---- P1 & P2: 并行执行、事件交错、快者先返 ----
        batch = [
            {"cid": "c-slow", "aid": "slow", "name": "慢子", "target": {"agent_id": "slow", "name": "慢子"},
             "task": "t-slow", "turn": 1, "t_sub": time.time()},
            {"cid": "c-fast", "aid": "fast", "name": "快子", "target": {"agent_id": "fast", "name": "快子"},
             "task": "t-fast", "turn": 1, "t_sub": time.time()},
            {"cid": "c-mid", "aid": "mid", "name": "中子", "target": {"agent_id": "mid", "name": "中子"},
             "task": "t-mid", "turn": 1, "t_sub": time.time()},
        ]
        out: dict[str, dict] = {}
        events: list[dict] = []
        t0 = time.monotonic()
        async for ev in agent_loop._stream_call_agent_batch(
            batch, "parent-1", None, 0,  # type: ignore[arg-type]
            budget_seconds=10.0, enable_thinking=False,
            parent_reflection=None, parent_max_turns=6,  # type: ignore[arg-type]
            out_results=out,
        ):
            events.append(ev)
        elapsed = time.monotonic() - t0

        call_idxs = [i for i, e in enumerate(events) if e["type"] == "agent_call"]
        res_idxs = [i for i, e in enumerate(events) if e["type"] == "agent_result"]
        rec("P1: 全部 agent_call 先于首个 agent_result",
            len(call_idxs) == 3 and len(res_idxs) == 3 and max(call_idxs) < min(res_idxs),
            f"calls={call_idxs}, results={res_idxs}")
        rec("P1: 并行总耗时远低于串行之和(0.62s)",
            elapsed < 0.48, f"elapsed={elapsed:.3f}s")
        rec("P1: agent_call 标记 parallel=True",
            all(events[i].get("parallel") is True for i in call_idxs))

        res_order = [events[i]["id"] for i in res_idxs]
        rec("P2: 先完成的子智能体先发 agent_result",
            res_order == ["c-fast", "c-mid", "c-slow"], f"order={res_order}")

        sub_evs = [e for e in events if e["type"] == "sub_event"]
        rec("P2: sub_event 携带独立 call_id 且无缺失",
            {e["call_id"] for e in sub_evs} == {"c-fast", "c-mid", "c-slow"} and len(sub_evs) == 6,
            f"count={len(sub_evs)}")

        # ---- P3: 单子任务异常隔离 ----
        batch_err = [
            {"cid": "c-boom", "aid": "boom", "name": "异常子", "target": {"agent_id": "boom", "name": "异常子"},
             "task": "fail", "turn": 1, "t_sub": time.time()},
            {"cid": "c-ok", "aid": "fast", "name": "正常子", "target": {"agent_id": "fast", "name": "正常子"},
             "task": "succeed", "turn": 1, "t_sub": time.time()},
        ]
        out_err: dict[str, dict] = {}
        async for _ in agent_loop._stream_call_agent_batch(
            batch_err, "parent-2", None, 0,  # type: ignore[arg-type]
            budget_seconds=10.0, enable_thinking=False,
            parent_reflection=None, parent_max_turns=6,  # type: ignore[arg-type]
            out_results=out_err,
        ):
            pass
        rec("P3: 异常隔离（正常子成功、异常子标记 ok=False）",
            out_err["c-ok"]["ok"] is True and out_err["c-boom"]["ok"] is False, str(out_err))

        # ---- P4: 提前关闭生成器回收全部挂起子任务 ----
        cancelled_flags.clear()
        batch_hang = [
            {"cid": "c-h1", "aid": "hang", "name": "挂起1", "target": {"agent_id": "hang", "name": "挂起1"},
             "task": "h1", "turn": 1, "t_sub": time.time()},
            {"cid": "c-h2", "aid": "hang", "name": "挂起2", "target": {"agent_id": "hang", "name": "挂起2"},
             "task": "h2", "turn": 1, "t_sub": time.time()},
        ]
        gen = agent_loop._stream_call_agent_batch(
            batch_hang, "parent-3", None, 0,  # type: ignore[arg-type]
            budget_seconds=10.0, enable_thinking=False,
            parent_reflection=None, parent_max_turns=6,  # type: ignore[arg-type]
            out_results={},
        )
        # 取走两帧 agent_call 和至少一帧 sub_event，确认两个任务均已启动
        for _ in range(3):
            await gen.__anext__()
        await gen.aclose()
        await asyncio.sleep(0.05)
        rec("P4: 断连关闭时全部并行子任务被 cancel 回收",
            cancelled_flags.get("c-h1") is True and cancelled_flags.get("c-h2") is True,
            str(cancelled_flags))
    finally:
        agent_loop._run_sub_agent = orig_run_sub


def main() -> None:
    asyncio.run(_run_tests())
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("多智能体并行调度离线回归全部通过！")


if __name__ == "__main__":
    main()
