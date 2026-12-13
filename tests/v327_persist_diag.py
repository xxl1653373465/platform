"""v3.27 B2 去重缺陷离线诊断（不走 LLM、不发 HTTP、不写库）。

思路：把 AgentSession 依赖的 chat_repo / now / transaction 替换成内存假实现，
精确复现 agent_mode.run 的真实调用顺序：
    load_or_create → _accept_user_message（API 层落 user）
    → 置 user_persisted → loop 里 history.append(user)
    → persist（可能多次）
打印每次 persist 的 history 快照与落库行，直接看出重复从哪来。

v3.51：SQL 下沉 chat_repo 后，session 模块上不再有 query/one/execute/uid，
注入点随之改为 chat_repo 的具名函数（message_rows_desc / next_seq /
insert_message / touch_session / session_exists / insert_session）以及
sess_mod.now / sess_mod.transaction；planner 构造会读 agent_repo.get_plan_row，
一并假掉，确保全程零真实 DB 访问（否则脚本会经 chat_repo 写进生产库）。
"""
import sys, json
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.agent import session as sess_mod
from app.repo import agent_repo

# ---- 内存假 DB ----
MSGS = []
SEQ = [0]
T = [0]


def fake_now() -> str:
    T[0] += 1
    return f"2026-12-10T00:00:{T[0]:02d}"


def fake_uid(prefix="x"):
    return f"{prefix}{len(MSGS)+1}"


@contextmanager
def fake_transaction():
    yield


def fake_message_rows_desc(sid: str, limit: int) -> list[dict]:
    rows = sorted(MSGS, key=lambda r: r["seq"], reverse=True)[:limit]
    return [dict(r) for r in rows]


def fake_next_seq(sid: str) -> int:
    return SEQ[0] + 1


def fake_insert_message(sid: str, role: str, agent: str, content: str, meta_json: str, seq: int) -> None:
    MSGS.append({"message_id": fake_uid("msg-"), "session_id": sid, "role": role,
                 "agent": agent, "content": content, "meta": meta_json, "seq": seq})
    SEQ[0] = max(SEQ[0], seq)


def fake_touch_session(sid: str, ts: str) -> None:
    pass


def fake_session_exists(sid: str) -> dict | None:
    return {"session_id": sid}   # 会话已存在


def fake_insert_session(sid: str, title: str, agent: str, task_id: str, owner: str) -> None:
    pass


def fake_get_plan_row(session_id: str) -> dict | None:
    return None


# 注入到 session / planner 实际依赖的命名空间（均为既有属性，签名与原函数一致）
sess_mod.chat_repo.message_rows_desc = fake_message_rows_desc
sess_mod.chat_repo.next_seq = fake_next_seq
sess_mod.chat_repo.insert_message = fake_insert_message
sess_mod.chat_repo.touch_session = fake_touch_session
sess_mod.chat_repo.session_exists = fake_session_exists
sess_mod.chat_repo.insert_session = fake_insert_session
sess_mod.now = fake_now
sess_mod.transaction = fake_transaction
agent_repo.get_plan_row = fake_get_plan_row


def api_persist_user(sid: str, text: str) -> None:
    """等价 agent_mode._accept_user_message：API 层原子落一条 role=user。"""
    SEQ[0] += 1
    fake_insert_message(sid, "user", "user", text, "{}", SEQ[0])


def snap(tag):
    print(f"  {tag}: loaded_len={S._loaded_len} dirty_from={S._dirty_from} "
          f"user_persisted={S.user_persisted} hist_len={len(S.history)}")


QUESTION = "帮我生成导弹面网格"

print("== 场景 1：新会话，单轮（loop 只 append 一次 user）==")
S = sess_mod.AgentSession.load_or_create("diag-1")
snap("load 后")
# API 层落 user（等价 _accept_user_message）
api_persist_user("diag-1", QUESTION)
S.user_persisted = True
S.persisted_user_text = QUESTION
print(f"  API 落库后 MSGS={[(m['role'], m['seq']) for m in MSGS]}")
snap("置位后")
# loop 里 history.append(user)
S.history.append({"role": "user", "content": QUESTION})
S.history.append({"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]})
S.history.append({"role": "tool", "tool_call_id": "c1", "content": "ok"})
snap("loop append 后")
S.persist()
print(f"  persist#1 后 MSGS={[(m['role'], m['seq'], m['content'][:12]) for m in MSGS]}")
snap("persist#1 后")
S.history.append({"role": "assistant", "content": "结论"})
S.persist()
print(f"  persist#2 后 MSGS={[(m['role'], m['seq'], m['content'][:12]) for m in MSGS]}")
users = [m for m in MSGS if m["role"] == "user"]
print(f"  >>> user 条数={len(users)}（期望 1）")

print()
print("== 场景 2：长会话，_load_history 触发 trim_history ==")
MSGS.clear(); SEQ[0] = 0
# 预置 60 条历史，让加载时命中裁剪
for i in range(60):
    role = "user" if i % 3 == 0 else "assistant"
    SEQ[0] += 1
    MSGS.append({"message_id": f"old{i}", "role": role,
                 "content": f"旧消息{i}", "meta": "{}", "seq": SEQ[0]})
S = sess_mod.AgentSession.load_or_create("diag-2")
snap("load 后（裁剪）")
print(f"  history[0]={S.history[0]['content'][:12]}")
api_persist_user("diag-2", QUESTION)
S.user_persisted = True
S.persisted_user_text = QUESTION
S.history.append({"role": "user", "content": QUESTION})
S.history.append({"role": "assistant", "content": "结论"})
snap("loop append 后")
before = len(MSGS)
S.persist()
new_users = [m for m in MSGS[before:] if m["role"] == "user"]
print(f"  本次 persist 新落 user 条数={len(new_users)}（期望 0）")

print()
print("== 场景 3：loop 内部注入的 user 必须打 internal 标记 ==")
MSGS.clear(); SEQ[0] = 0
S = sess_mod.AgentSession.load_or_create("diag-3")
api_persist_user("diag-3", QUESTION)
S.user_persisted = True
S.persisted_user_text = QUESTION
S.history.append({"role": "user", "content": QUESTION})
# loop L476 自动续跑提示 / L648 内部工具回执
S.history.append({"role": "user", "internal": True, "content": "[自动继续 1/3] 请继续"})
S.history.append({"role": "user", "internal": True, "content": "[内部工具回执] update_plan ok"})
S.history.append({"role": "assistant", "content": "结论"})
S.persist()
for m in MSGS:
    print(f"  seq={m['seq']} role={m['role']} internal={json.loads(m['meta']).get('internal', False)} "
          f"content={m['content'][:16]}")
# 用与 chat.py 完全一致的 SQL 口径过滤（内存表）
import sqlite3
c = sqlite3.connect(":memory:")
c.execute("create table t(meta text, role text, content text)")
c.executemany("insert into t values(?,?,?)",
              [(m["meta"], m["role"], m["content"]) for m in MSGS])
vis = c.execute("select role,content from t where role in ('user','assistant') "
                "and trim(coalesce(content,''))<>'' "
                "and coalesce(json_extract(meta,'$.internal'),0)=0").fetchall()
print(f"  >>> 对话可见行={vis}")
print(f"  >>> 可见 user 条数={sum(1 for r, _ in vis if r == 'user')}（期望 1）")
print(f"  >>> 内部行仍在库（供还原上下文）={sum(1 for m in MSGS if json.loads(m['meta']).get('internal'))}（期望 2）")
