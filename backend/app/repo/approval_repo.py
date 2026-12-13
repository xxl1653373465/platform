"""审批域数据访问：approval_item / capture_card + 审批流跨表副作用 SQL。

说明：approve/reject 是一个跨表 saga（知识条目/经验/参数/分类暂存/库计数），
其 SQL 按「审批流」收敛在本模块；与 memory_repo 重叠的读写直接复用 memory_repo。
所有语句自 services/approvals.py 与 api/approvals.py 原样搬移，语义零变化。
"""
from __future__ import annotations

import json

from ..core.db import execute, now, one, query

# 待审项可编辑列白名单（数据完整性约束收敛在 repo）
APPROVAL_EDITABLE = ("title", "summary", "tags", "scope", "domain", "model", "part", "target")


# ---------------------------------------------------------------- approval_item

def list_items(module: str | None = None, status: str = "pending") -> list[dict]:
    sql = "SELECT * FROM approval_item WHERE 1=1"
    args: list = []
    if module:
        sql += " AND module=?"
        args.append(module)
    if status and status != "all":
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY created_at DESC"
    return query(sql, args)


def get_item(uid: str) -> dict | None:
    return one("SELECT * FROM approval_item WHERE uid=?", (uid,))


def get_module(uid: str) -> str | None:
    return (one("SELECT module FROM approval_item WHERE uid=?", (uid,)) or {}).get("module")


def insert_item(item_uid: str, module: str, source: str, type_: str, target: str,
                title: str, summary: str, tags: list[str], submitter: str, scope: str,
                rule: str, convert: dict, domain: str, model: str, part: str) -> None:
    execute("""INSERT INTO approval_item(uid,module,source,type,target,title,summary,tags,submitter,scope,status,
               created_at,rule,convert_from,convert_entry_id,convert_experience_id,domain,model,part)
               VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?,?)""",
            (item_uid, module, source, type_, target, title, summary,
             json.dumps(tags or [], ensure_ascii=False), submitter, scope, now(), rule,
             convert.get("from", ""), convert.get("entry_id", ""),
             convert.get("experience_id", ""), domain, model, part))


def mark_approved(uid: str, by: str) -> None:
    execute("UPDATE approval_item SET status='approved', decided_at=?, decided_by=?, reason='' WHERE uid=?",
            (now(), by, uid))


def claim_pending_approved(uid: str, by: str) -> bool:
    """原子抢占 pending → approved（WHERE status='pending'），返回 True 表示抢占成功，杜绝并发双重批准。"""
    cur = execute(
        "UPDATE approval_item SET status='approved', decided_at=?, decided_by=?, reason='' "
        "WHERE uid=? AND status='pending'",
        (now(), by, uid),
    )
    return (cur.rowcount or 0) == 1


def mark_rejected(uid: str, reason: str, by: str) -> None:
    execute("UPDATE approval_item SET status='rejected', reason=?, decided_at=?, decided_by=? WHERE uid=?",
            (reason, now(), by, uid))


def delete_item(uid: str) -> None:
    """彻底删除一条待审项记录（delete_pending 用，区别于 mark_rejected 保留行）。"""
    execute("DELETE FROM approval_item WHERE uid=?", (uid,))


def update_fields(uid: str, fields: dict) -> bool:
    """白名单过滤后更新；tags 允许传 list（自动序列化）。返回是否有实际更新。"""
    allowed = {k: v for k, v in fields.items() if k in APPROVAL_EDITABLE}
    if not allowed:
        return False
    if "tags" in allowed and not isinstance(allowed["tags"], str):
        allowed["tags"] = json.dumps(allowed["tags"], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in allowed)
    execute(f"UPDATE approval_item SET {cols} WHERE uid=?", (*allowed.values(), uid))
    return True


def transfer_item(uid: str, target_module: str, moved_from: str) -> None:
    if target_module == "knowledge":
        execute(
            "UPDATE approval_item SET module=?, moved_from=?, moved_at=?, "
            "type='knowledge', target=CASE WHEN target='' OR target='memory' OR target LIKE 'mp-%' THEN 'lib-mesh' ELSE target END "
            "WHERE uid=?",
            (target_module, moved_from, now(), uid),
        )
    else:
        execute(
            "UPDATE approval_item SET module=?, moved_from=?, moved_at=?, "
            "type=CASE WHEN type='knowledge' THEN 'experience' ELSE type END, "
            "target=CASE WHEN target LIKE 'lib-%' OR target='' THEN 'memory' ELSE target END "
            "WHERE uid=?",
            (target_module, moved_from, now(), uid),
        )


def stats_rows() -> list[dict]:
    return query("SELECT module,status,COUNT(*) c FROM approval_item GROUP BY module,status")


def pending_convert_exists(module: str, field: str, value: str) -> bool:
    """升级/降级防重复：field 只允许 convert_entry_id / convert_experience_id。"""
    if field not in ("convert_entry_id", "convert_experience_id"):
        raise ValueError(f"非法字段 {field}")
    return one(f"SELECT 1 FROM approval_item WHERE module=? AND status='pending' AND {field}=?",
               (module, value)) is not None


def pending_candidates(module: str) -> list[dict]:
    return query("SELECT uid id,title,summary text FROM approval_item WHERE module=? AND status='pending'",
                 (module,))


# ---------------------------------------------------------------- capture_card

def insert_capture_card(card_id: str, session_id: str, type_: str, summary: str,
                        suggested_kb: str, tags_json: str, source: str, action: str,
                        rule: str, judged_by: str) -> None:
    """capture_judge 判定落卡：expires_at/created_at 各取一次 now()（与原实现一致）。"""
    execute("""INSERT INTO capture_card(card_id,session_id,type,summary,suggested_kb,tags,source,expires_at,
               action,rule,judged_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (card_id, session_id, type_, summary, suggested_kb, tags_json, source, now(), action,
             rule, judged_by, now()))


def mark_card_pending(card_id: str) -> None:
    execute("UPDATE capture_card SET action='pending' WHERE card_id=?", (card_id,))


def list_cards(session_id: str = "") -> list[dict]:
    sql = "SELECT * FROM capture_card"
    args: list = []
    if session_id:
        sql += " WHERE session_id=?"
        args.append(session_id)
    sql += " ORDER BY created_at DESC LIMIT 50"
    return query(sql, args)


# ---------------------------------------------------------------- 查重候选

def knowledge_candidates() -> list[dict]:
    return query("SELECT entry_id id,title,summary text FROM knowledge_entry")


def experience_candidates() -> list[dict]:
    return query("SELECT id,title,statement text FROM memory_experience")


# ---------------------------------------------------------------- 分类暂存（approval 载体）

def stage_tags(item_uid: str, tag_ids: list[str]) -> None:
    for tid in dict.fromkeys(tag_ids or []):
        execute("""INSERT OR IGNORE INTO taxonomy_link(entity_type,entity_id,tag_id,origin,created_at)
                   VALUES('approval',?,?, 'manual', ?)""", (item_uid, tid, now()))


def staged_tags(item_uid: str) -> list[str]:
    return [r["tag_id"] for r in query(
        "SELECT tag_id FROM taxonomy_link WHERE entity_type='approval' AND entity_id=?", (item_uid,))]


def clear_staged(item_uid: str) -> None:
    execute("DELETE FROM taxonomy_link WHERE entity_type='approval' AND entity_id=?", (item_uid,))


# ---------------------------------------------------------------- 批准/驳回的跨表副作用
# 注意：以下两条 INSERT 的列值对应关系（project/model 取 a.model 等）是历史口径，
# 原样保留，不在搬移中「顺手修正」，避免引入语义变化。

def insert_knowledge_entry(eid: str, lib: str, title: str, summary: str, tags_json: str,
                           source: str, scope: str, owner: str, project: str,
                           domain: str, model: str, part: str) -> None:
    execute("""INSERT INTO knowledge_entry(entry_id,library_id,title,summary,tags,source,scope,owner,team,project,
               domain,model,part,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, lib, title, summary, tags_json, source, scope, owner, "", project,
             domain, model, part, now()))


def bump_library(lib: str) -> None:
    execute("UPDATE knowledge_library SET docs=docs+1, vectors=vectors+1, updated_at=? WHERE library_id=?",
            (now(), lib))


def decrement_library(lib: str) -> None:
    execute("UPDATE knowledge_library SET docs=MAX(0,docs-1), vectors=MAX(0,vectors-1) WHERE library_id=?",
            (lib,))


def publish_param(pid: str) -> None:
    execute("UPDATE memory_param SET status='published',updated_at=? WHERE id=?", (now(), pid))


def insert_experience(eid: str, title: str, statement: str, evidence: str, scope: str,
                      domain: str, model: str, part: str, owner: str, project: str) -> None:
    execute("""INSERT INTO memory_experience(id,title,statement,evidence,scope,status,frequency,updated_at,
               domain,model,part,owner,team,project) VALUES(?,?,?,?,?,'published',1,?,?,?,?,?,?,?)""",
            (eid, title, statement, evidence, scope, now(), domain, model, part, owner, "", project))


def get_knowledge_entry(entry_id: str) -> dict | None:
    return one("SELECT * FROM knowledge_entry WHERE entry_id=?", (entry_id,))


def delete_knowledge_entry(entry_id: str) -> None:
    execute("DELETE FROM knowledge_entry WHERE entry_id=?", (entry_id,))
