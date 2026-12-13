# -*- coding: utf-8 -*-
"""实时观察执行管道事件流（给「当前对话能看到调用流程动画了吗」做实证）。

直接消费 /agent/run 的 SSE，按到达顺序打印每一个事件，
证明前端 flow-pipeline.js 收到的就是这样一串「可动画」的事件。

用法：python pipe_demo_watch.py <session_id> "<问题>"
"""
import sys
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8010/api/v1"
SID = sys.argv[1] if len(sys.argv) > 1 else ""
Q = sys.argv[2] if len(sys.argv) > 2 else "帮我检查导弹弹身水密性"

body = json.dumps({"session_id": SID, "message": Q, "sandbox": True},
                  ensure_ascii=False).encode("utf-8")
req = urllib.request.Request(BASE + "/agent/run", data=body,
                             headers={"Content-Type": "application/json; charset=utf-8",
                                      "Accept": "text/event-stream"})

t0 = time.time()
counts = {}
order = []
print("问题：", Q)
print("=" * 68)
with urllib.request.urlopen(req, timeout=300) as resp:
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        try:
            ev = json.loads(line[5:].strip())
        except Exception:
            continue
        et = ev.get("type", "?")
        counts[et] = counts.get(et, 0) + 1
        dt = time.time() - t0
        if et == "text_chunk":
            continue                      # 文字流太碎，只统计不逐条打印
        if et == "tool_call":
            order.append(ev.get("name"))
            print("[%6.2fs] %-14s → %s  args=%s"
                  % (dt, et, ev.get("name"), json.dumps(ev.get("args") or {}, ensure_ascii=False)[:60]))
        elif et == "tool_result":
            print("[%6.2fs] %-14s ← %s  %sms  %s"
                  % (dt, et, ev.get("name"), ev.get("duration_ms"), ev.get("verdict")))
        elif et == "skill":
            order.append("Skill:" + str(ev.get("name")))
            print("[%6.2fs] %-14s ★ %s / %s" % (dt, et, ev.get("name"), ev.get("phase")))
        elif et == "knowledge":
            order.append("知识检索")
            print("[%6.2fs] %-14s ★ 分组=%s" % (dt, et, list((ev.get("groups") or {}).keys())))
        elif et == "ask_user":
            order.append("需要你决定")
            print("[%6.2fs] %-14s ⏸ %s" % (dt, et, str(ev.get("question"))[:50]))
        elif et == "done":
            pl = (ev.get("message") or {}).get("meta", {}).get("pipeline", {})
            print("[%6.2fs] %-14s 轮次=%s 耗时=%sms 结束=%s"
                  % (dt, et, ev.get("turns"), ev.get("elapsed_ms"), ev.get("stop_reason")))
            print("           落库快照节点数 =", pl.get("total"))
        else:
            print("[%6.2fs] %-14s %s" % (dt, et, json.dumps(ev, ensure_ascii=False)[:90]))

print("=" * 68)
print("事件统计：", counts)
print("管道节点顺序：", " → ".join(order))
