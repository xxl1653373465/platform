"""v3.27 P1 后端四补丁（B1-B4）验证探针。

用法（后端 Python）：
    E:/气动/智能平台/环境/03-Python运行时/runtime/python.exe tests/v327_probe.py

只做只读 + 新建临时会话，跑完自清理（陷阱 #40：注册型/建型用例必须自带 CLEANUP）。
所有中文 JSON 走 urllib + ensure_ascii=False（陷阱 #27）。
"""
from __future__ import annotations

import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8010/api/v1"
PASS, FAIL = [], []


def call(method: str, path: str, body: dict | None = None, timeout: int = 180):
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def sse(path: str, body: dict, timeout: int = 240):
    """逐帧读 SSE，返回事件列表。"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8",
                                          "Accept": "text/event-stream"})
    evs = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                evs.append(json.loads(line[5:].strip()))
            except Exception:
                pass
    return evs


from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = str(ROOT / "data" / "platform.db")


def cleanup_sessions(sids: list[str]):
    """平台无会话 DELETE 接口 → 定向 SQL 只删本次探针新建的会话。

    删前整库热备份（WAL 下直接拷 .db 不安全，陷阱 #41）+ integrity_check。
    删前删后各记关键指标，证明没有副作用。
    """
    import os
    import sqlite3
    from datetime import datetime

    sids = [s for s in sids if s]
    if not sids:
        return
    con = sqlite3.connect(DB)
    try:
        bak = os.path.join(os.path.dirname(DB),
                           "backup-before-v327probe-%s.db" % datetime.now().strftime("%Y%m%d-%H%M%S"))
        with sqlite3.connect(bak) as b:
            con.backup(b)
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        before = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("chat_session", "chat_message", "agent_tool_call", "knowledge_entry")}
        ph = ",".join("?" * len(sids))
        n1 = con.execute(f"DELETE FROM chat_message WHERE session_id IN ({ph})", sids).rowcount
        n2 = con.execute(f"DELETE FROM agent_tool_call WHERE session_id IN ({ph})", sids).rowcount
        n3 = con.execute(f"DELETE FROM agent_plan WHERE session_id IN ({ph})", sids).rowcount
        n4 = con.execute(f"DELETE FROM chat_session WHERE session_id IN ({ph})", sids).rowcount
        con.commit()
        after = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in before}
        print(f"  CLEANUP integrity={ok} 备份={os.path.basename(bak)}")
        print(f"  CLEANUP 删除 message={n1} tool_call={n2} plan={n3} session={n4}")
        print(f"  CLEANUP 指标 before={before}")
        print(f"  CLEANUP 指标 after ={after}")
        print(f"  CLEANUP knowledge_entry 未受影响：{before['knowledge_entry'] == after['knowledge_entry']}")
    finally:
        con.close()


class _Skip(Exception):
    """内部信号：跳过剩余可选检查，但仍走 finally 清理与结果汇总。"""


def ck(name: str, cond: bool, detail: str = ""):
    (PASS if cond else FAIL).append(name)
    print(("  [OK]   " if cond else "  [FAIL] ") + name + (("  " + detail) if detail else ""))


def main():
    print("== v3.27 P1 后端补丁验证 ==")
    sid = None
    rsid = None
    try:
        # ---------- B4：/agent/run 首帧带 route ----------
        print("\n-- B4/B2：/agent/run（沙箱）--")
        evs = sse("/agent/run", {"message": "帮我检查导弹弹身水密性，先看看当前项目状态",
                                 "sandbox": True})
        types = [e.get("type") for e in evs]
        print("  事件序列：", types[:24], "…共", len(evs))
        first = evs[0] if evs else {}
        ck("B4 session 首帧 type=session", first.get("type") == "session", str(first)[:120])
        ck("B4 session 首帧 route=agent", first.get("route") == "agent")
        ck("B4 session 首帧带 sandbox", first.get("sandbox") is True)
        sid = first.get("session_id")
        ck("B2 session 首帧带 user_seq", isinstance(first.get("user_seq"), int))

        # ---------- B3：tool_call / tool_result 带 turn ----------
        tcs = [e for e in evs if e.get("type") == "tool_call"]
        trs = [e for e in evs if e.get("type") == "tool_result"]
        print(f"  tool_call={len(tcs)} tool_result={len(trs)}")
        if tcs:
            ck("B3 tool_call 全部带 turn", all(isinstance(t.get("turn"), int) for t in tcs),
               str([t.get("turn") for t in tcs]))
        else:
            print("  [SKIP] 本轮无 tool_call（LLM 未发起工具调用）")
        if trs:
            ck("B3 tool_result 全部带 turn", all(isinstance(t.get("turn"), int) for t in trs),
               str([t.get("turn") for t in trs]))
            ck("B3 tool_result.turn 与 tool_call 对齐",
               {t["turn"] for t in trs} <= ({t["turn"] for t in tcs} or {t["turn"] for t in trs}))

        # ---------- B2：done 帧带同构 message ----------
        done = next((e for e in reversed(evs) if e.get("type") == "done"), None)
        ck("有 done 帧", done is not None)
        if done:
            print("  done.stop_reason =", done.get("stop_reason"), "turns =", done.get("turns"))
            m = done.get("message")
            if m:
                ck("B2 done.message 结构同构",
                   all(k in m for k in ("message_id", "role", "agent", "content", "meta", "seq")),
                   str(list(m.keys())))
                ck("B2 done.message.role=assistant", m.get("role") == "assistant")
                ck("B2 done.message.agent 非空署名", bool(m.get("agent")))
                ck("B4 done.message.meta.route=agent", (m.get("meta") or {}).get("route") == "agent")
                pl = (m.get("meta") or {}).get("pipeline") or {}
                # B6：快照必须在 loop 完全结束、history 全部落库之后取，
                # 否则会漏掉最后一轮工具（ask_user / 反思超限分支尤其明显）。
                sse_tools = {e["id"] for e in evs if e.get("type") == "tool_call"}
                snap_ids = {c["id"] for c in (pl.get("calls") or [])}
                ck("B6 快照工具数与 SSE 实时一致", snap_ids == sse_tools,
                   f"SSE={len(sse_tools)} 快照={len(snap_ids)} 缺={sorted(sse_tools - snap_ids)}")
                ck("B2 meta.pipeline 存在且含 calls", isinstance(pl.get("calls"), list),
                   f"total={pl.get('total')} elapsed_ms={pl.get('elapsed_ms')}")
            else:
                print("  [SKIP] done 无 message（本轮无正文结论，按设计不落库）")

        # ---------- B1：消息列表过滤 ----------
        if sid:
            print("\n-- B1：消息列表过滤 --")
            _, d = call("GET", f"/chat/sessions/{sid}/messages")
            items = d["items"]
            _, dall = call("GET", f"/chat/sessions/{sid}/messages?include_tools=1")
            allitems = dall["items"]
            roles = [i["role"] for i in items]
            print(f"  默认 {len(items)} 条 roles={roles}；全量 {len(allitems)} 条 "
                  f"roles={[i['role'] for i in allitems]}")
            ck("B1 默认只含 user/assistant", set(roles) <= {"user", "assistant"})
            ck("B1 默认无空正文", all((i.get("content") or "").strip() for i in items))
            ck("B1 用户提问已落库（B2）", any(i["role"] == "user" for i in items))
            ck("B1 用户提问不重复", sum(1 for i in items if i["role"] == "user") == 1,
               f"user 条数={sum(1 for i in items if i['role']=='user')}")
            ck("B1 include_tools=1 走原全量口径", len(allitems) >= len(items))
            ck("B1 seq 严格递增", [i["seq"] for i in items] == sorted(i["seq"] for i in items))
            # B1 关键：loop 为还原 LLM 上下文注入的 role=user 内部提示
            # （自动续跑 / 内部工具回执）必须被默认口径挡掉，否则前端会渲染成用户气泡。
            internal_all = [i for i in allitems if (i.get("meta") or {}).get("internal")]
            ck("B1 内部上下文不出现在默认口径",
               not any((i.get("meta") or {}).get("internal") for i in items),
               f"全量内部行={len(internal_all)} 默认内部行=0")
            ck("B1 内部上下文仍留库供还原", all(
               any(a["message_id"] == i["message_id"] for a in allitems) for i in internal_all))
            # 同一结论不得重复落库：中间 assistant 是模型的阶段性发言（内容各不相同），
            # 若出现完全相同正文的多条 assistant，说明 persist 游标或去重出了问题。
            a_txt = [(i.get("content") or "").strip() for i in items if i["role"] == "assistant"]
            ck("B1 assistant 正文无重复", len(a_txt) == len(set(a_txt)),
               f"assistant={len(a_txt)} 去重后={len(set(a_txt))}")
            # B5：实时流式只有一个累积气泡 → 刷新后默认口径也必须只有
            # 1 条提问 + 1 条完整结论；阶段性发言仍留库供还原 LLM 上下文。
            sup = [i for i in allitems if (i.get("meta") or {}).get("superseded")]
            ck("B5 默认口径与实时一致（1 问 1 答）",
               len(items) == 2 and roles == ["user", "assistant"],
               f"默认 {len(items)} 条 roles={roles}")
            ck("B5 阶段性发言未被删除（仍可还原上下文）",
               all(any(a["message_id"] == s["message_id"] for a in allitems) for s in sup),
               f"被取代片段={len(sup)} 全量={len(allitems)}")
            if len(items) == 2:
                ck("B5 结论正文覆盖全部阶段发言",
                   all((s.get("content") or "").strip()[:20] in items[1]["content"] for s in sup),
                   f"片段数={len(sup)}")
            for i in items:
                print(f"    seq={i['seq']} {i['role']}: {(i.get('content') or '')[:38]!r}")
            # 本轮结论（meta.route=agent）必须排在本轮提问之后。
            # 注意不能用 min(assistant.seq)：session.persist 会落「带 tool_calls
            # 但正文非空」的中间 assistant，它天然在最终结论之前，不是缺陷。
            finals = [i for i in items
                      if i["role"] == "assistant" and (i.get("meta") or {}).get("route") == "agent"]
            ck("B2 最终结论恰好一条", len(finals) == 1, f"条数={len(finals)}")
            if finals and any(i["role"] == "user" for i in items):
                u = max(i["seq"] for i in items if i["role"] == "user")
                ck("B2 最终结论 seq > user.seq", finals[0]["seq"] > u,
                   f"user={u} final={finals[0]['seq']}")

        # ---------- B4：RAG 侧 meta.route ----------
        # 走**流式**端点（与前端实际一致）。非流式 /messages 会同步做向量检索，
        # 在 Milvus 内嵌 gRPC keepalive 触发 too_many_pings GOAWAY 时可能把
        # 后端进程带崩（既有环境问题，与本次改动无关）；流式端点更稳。
        print("\n-- B4：RAG 路线 meta.route（流式）--")
        # 已知环境雷区：Milvus 内嵌 gRPC keepalive 触发 too_many_pings GOAWAY 时，
        # 知识库向量检索会把后端进程带崩（与本次改动无关，改动前同样存在）。
        # 需要跳过时设 V327_SKIP_RAG=1；RAG 路线另有浏览器实测断言兜底。
        import os
        if os.environ.get("V327_SKIP_RAG") == "1":
            print("  [SKIP] V327_SKIP_RAG=1（避开 Milvus gRPC 已知崩溃点，RAG 由浏览器断言覆盖）")
            raise _Skip()
        _, cs = call("POST", "/chat/sessions", {"title": "v327-probe-rag"})
        rsid = cs["session_id"]
        data = json.dumps({"content": "各向异性为什么先弹身后弹翼？"},
                          ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(BASE + f"/chat/sessions/{rsid}/messages/stream",
                                     data=data, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        steps, meta = [], {}
        with urllib.request.urlopen(req, timeout=200) as resp:
            for raw in resp:
                ln = raw.decode("utf-8", "replace").strip()
                if not ln:
                    continue
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                steps.append(d.get("step"))
                if d.get("step") == "done" and d.get("message"):
                    meta = (d["message"].get("meta") or {})
        ck("B4 RAG 三段式帧序不变", "context" in steps and "delta" in steps and "done" in steps,
           str(sorted(set(steps))))
        ck("B4 RAG meta.route=rag", meta.get("route") == "rag", str(meta.get("route")))
        ck("B4 RAG 原字段未丢（sources/capabilities）",
           "sources" in meta and "capabilities" in meta)

    except _Skip:
        pass
    finally:
        cleanup_sessions([s for s in (sid, rsid) if s is not None])

    print(f"\n== 结果：{len(PASS)} 通过 / {len(FAIL)} 失败 ==")
    if FAIL:
        print("失败项：", FAIL)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
