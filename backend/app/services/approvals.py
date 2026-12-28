from __future__ import annotations
import json, re
from ..core.db import uid, transaction
from ..core.errors import err
from ..core import events
from ..repo import approval_repo as repo
from ..repo import memory_repo

PUNCT = r"[\s\-_/\\·:：,，。.；;!！?？\"'“”‘’()（）\[\]【】《》<>]"


def parse_tags_safe(raw) -> list[str]:
    """兼容 JSON 数组字符串、Python list 以及历史逗号分隔字符串（如种子条目 'Ma6,参考长度'）。"""
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    s = (raw or "").strip() if isinstance(raw, str) else ""
    if not s:
        return []
    if s.startswith("["):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
    return [p.strip() for p in re.split(r"[,，;；]+", s) if p.strip()]


def normalize(t: str) -> str:
    return re.sub(PUNCT, "", (t or "").lower())


def lcs_len(a: str, b: str) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b, 1):
            v = prev[j - 1] + 1 if ca == cb else 0
            cur.append(v)
            if v > best:
                best = v
        prev = cur
    return best


def text_similarity(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.92
    best = lcs_len(a, b)
    if best >= 6:
        return max(0.8, best / min(len(a), len(b)))
    sa = {a[i:i + 2] for i in range(len(a) - 1)} or {a}
    sb = {b[i:i + 2] for i in range(len(b) - 1)} or {b}
    return 2 * len(sa & sb) / (len(sa) + len(sb))


def dedup(module: str, title: str, text: str, exclude_id: str | None = None) -> list[dict]:
    cands = []
    if module == "knowledge":
        for e in repo.knowledge_candidates():
            cands.append({"id": e["id"], "kind": "entry", "title": e["title"], "text": e["text"]})
    else:
        for e in repo.experience_candidates():
            cands.append({"id": e["id"], "kind": "experience", "title": e["title"], "text": e["text"]})
    for a in repo.pending_candidates(module):
        cands.append({"id": a["id"], "kind": "pending", "title": a["title"], "text": a["text"]})
    out = []
    for c in cands:
        if exclude_id and c["id"] == exclude_id:
            continue
        s = max(text_similarity(title, c["title"]), 1.0 if normalize(text) == normalize(c["text"]) and text else 0.0)
        if s >= 0.55:
            out.append({"id": c["id"], "kind": c["kind"], "title": c["title"], "score": round(s, 3)})
    out.sort(key=lambda x: -x["score"])
    return out[:3]


def create_pending(module: str, *, title: str, summary: str, tags: list[str] | None = None,
                   source: str = "", scope: str = "全平台", submitter: str = "", rule: str = "",
                   domain: str = "", model: str = "", part: str = "", target: str = "",
                   type_: str = "knowledge", convert: dict | None = None,
                   tag_ids: list[str] | None = None) -> dict:
    item_uid = uid("ap-")
    convert = convert or {}
    # 统一分类随待审项暂存：批准落库时再挂到正式对象上（驳回则一并丢弃）。
    # 复用 taxonomy_link 表，entity_type='approval' 只是临时载体，
    # 不在 taxonomy.ENTITY_TYPES 里，因此不会出现在跨模块分类清单中。
    repo.stage_tags(item_uid, tag_ids or [])
    repo.insert_item(item_uid, module, source, type_, target, title, summary, tags or [],
                     submitter, scope, rule, convert, domain, model, part)
    events.publish("approval.created", {"uid": item_uid, "module": module, "title": title, "rule": rule,
                                       "convert_from": convert.get("from", "")}, producer="ApprovalService")
    return {"uid": item_uid, "module": module, "status": "pending"}


def approve(item_uid: str, by: str) -> dict:
    # 全链路包入单事务，并以 WHERE status='pending' 原子抢占杜绝并发双重批准（TOCTOU）
    new_kb_entry: tuple[str, str, str, str, list[str]] | None = None
    demote_entry_id: str = ""
    with transaction():
        a = repo.get_item(item_uid)
        if not a:
            raise err("NOT_FOUND", "待审项不存在")
        if a["status"] != "pending" or not repo.claim_pending_approved(item_uid, by):
            raise err("TASK_STATE_INVALID", "该待审项已处理")
        tags = parse_tags_safe(a.get("tags"))
        if a["module"] == "knowledge":
            lib = a.get("target") or "lib-mesh"
            if lib == "memory" or lib.startswith("mp-"):
                lib = "lib-mesh"
            eid = uid("ke-")
            repo.insert_knowledge_entry(eid, lib, a["title"], a["summary"],
                                        json.dumps(tags, ensure_ascii=False), a["source"] or "审批入库",
                                        a["scope"], by, a.get("model") or "", a.get("domain") or "",
                                        a.get("model") or "", a.get("part") or "")
            repo.bump_library(lib)
            new_kb_entry = (eid, lib, a["title"] or "", a["summary"] or "", tags)
        elif a.get("type") == "param" and a.get("target") and a["target"] != "memory":
            # 参数记忆：提交时已建好 memory_param 行（target=参数 id），批准只改状态，
            # 不能再插一条经验，否则同一次提交会在两个页签里各出现一次。
            eid = a["target"]
            repo.publish_param(eid)
        else:
            eid = uid("EX-")
            repo.insert_experience(eid, a["title"], a["summary"], a["source"], a["scope"],
                                   a.get("domain") or "", a.get("model") or "", a.get("part") or "",
                                   by, a.get("model") or "")
        # 把提交时选的统一分类挂到正式对象上（知识条目 / 经验记忆）
        try:
            from . import taxonomy
            pend = repo.staged_tags(item_uid)
            etype = ("kb_entry" if a["module"] == "knowledge"
                     else "memory_param" if a.get("type") == "param" else "memory_experience")
            if pend:
                taxonomy.set_tags(etype, eid, pend)
            repo.clear_staged(item_uid)
        except Exception:
            pass
        if a.get("convert_from") == "experience" and a.get("convert_experience_id"):
            memory_repo.delete_experience(a["convert_experience_id"])
            try:
                from . import taxonomy
                taxonomy.clear_entity("memory_experience", a["convert_experience_id"])
            except Exception:
                pass
        if a.get("convert_from") == "knowledge" and a.get("convert_entry_id"):
            demote_entry_id = a["convert_entry_id"]
    # 事务提交后：1) 知识降级源条目走统一 purge_entry 回收 chunk/FTS/Milvus 向量与文件；
    # 2) 新批准入库的知识条目同步建立 chunk/FTS/向量索引，立即可被向量与混合检索召回。
    if demote_entry_id:
        try:
            from .knowledge import ingest as _ingest
            _ingest.purge_entry(demote_entry_id)
        except Exception:
            pass
    if new_kb_entry is not None:
        try:
            from .knowledge import ingest as _ingest
            _ingest.index_entry_text(*new_kb_entry)
        except Exception:
            pass
    if a["module"] == "knowledge" or a.get("convert_from") == "knowledge":
        try:
            from .knowledge import catalog
            catalog.invalidate()
        except Exception:
            pass
    events.publish("approval.approved", {"uid": item_uid, "module": a["module"], "entry_id": eid, "by": by,
                                         "convert_from": a.get("convert_from") or ""}, producer="ApprovalService")
    return {"ok": True, "uid": item_uid, "entry_id": eid, "module": a["module"]}


def reject(item_uid: str, reason: str, by: str) -> dict:
    if not (reason or "").strip():
        raise err("VALIDATION_ERROR", "驳回必须填写理由")
    a = repo.get_item(item_uid)
    if not a:
        raise err("NOT_FOUND", "待审项不存在")
    if a["status"] != "pending":
        raise err("TASK_STATE_INVALID", "该待审项已处理")
    # 驳回：把提交时暂存的统一分类一并丢弃（分类只是标签，不影响其它对象）
    try:
        repo.clear_staged(item_uid)
        if a.get("type") == "param" and a.get("target") and a["target"] != "memory":
            memory_repo.delete_param(a["target"])
            from . import taxonomy
            taxonomy.clear_entity("memory_param", a["target"])
    except Exception:
        pass
    repo.mark_rejected(item_uid, reason.strip(), by)
    events.publish("approval.rejected", {"uid": item_uid, "module": a["module"], "reason": reason, "by": by},
                   producer="ApprovalService")
    return {"ok": True, "uid": item_uid, "status": "rejected"}


def delete_pending(item_uid: str, by: str = "") -> dict:
    """彻底删除一条待审项（区别于 reject 保留记录）。

    仅允许删 pending 状态的项：已批准/已驳回的是审计历史，不可删。
    清理与 reject 相同的派生物：param 类删掉 memory_param 本体与 staged 标签，
    knowledge/experience 类清掉各自实体上的 staged 标签，避免留下孤儿引用。
    """
    a = repo.get_item(item_uid)
    if not a:
        raise err("NOT_FOUND", "待审项不存在")
    if a["status"] != "pending":
        raise err("VALIDATION_ERROR", "仅待审中的卡片可删除；已批准/已驳回的历史记录不可删")
    # 与 reject 相同的派生物清理：暂存分类 + param 本体（避免留孤儿引用）
    try:
        repo.clear_staged(item_uid)
        if a.get("type") == "param" and a.get("target") and a["target"] != "memory":
            memory_repo.delete_param(a["target"])
            from . import taxonomy
            taxonomy.clear_entity("memory_param", a["target"])
    except Exception:
        pass
    repo.delete_item(item_uid)
    events.publish("approval.deleted", {"uid": item_uid, "module": a["module"], "by": by},
                   producer="ApprovalService")
    return {"ok": True, "uid": item_uid, "status": "deleted"}


def edit(item_uid: str, fields: dict) -> dict:
    a = repo.get_item(item_uid)
    if not a:
        raise err("NOT_FOUND", "待审项不存在")
    repo.update_fields(item_uid, fields)
    return {"ok": True, "uid": item_uid}


def transfer(item_uid: str, target_module: str, force: bool = False, by: str = "") -> dict:
    a = repo.get_item(item_uid)
    if not a:
        raise err("NOT_FOUND", "待审项不存在")
    if target_module not in ("knowledge", "memory"):
        raise err("VALIDATION_ERROR", "目标模块非法")
    if a["module"] == target_module:
        raise err("TRANSFER_SAME_MODULE", "改投目标与当前模块相同")
    if a["status"] != "pending":
        raise err("TRANSFER_NOT_PENDING", "对象不是待审状态")
    dups = dedup(target_module, a["title"], a["summary"], exclude_id=item_uid)
    if dups and not force:
        return {"ok": False, "duplicates": dups, "code": "DUPLICATE_FOUND"}
    repo.transfer_item(item_uid, target_module, a["module"])
    events.publish("approval.transferred", {"uid": item_uid, "from": a["module"], "to": target_module}, producer="ApprovalService")
    return {"ok": True, "uid": item_uid, "target_module": target_module, "moved_from": a["module"]}


def demote(entry_id: str, force: bool = False, by: str = "") -> dict:
    e = repo.get_knowledge_entry(entry_id)
    if not e:
        raise err("NOT_FOUND", "知识条目不存在")
    if repo.pending_convert_exists("memory", "convert_entry_id", entry_id):
        raise err("TRANSFER_ALREADY_PENDING", "已在待审，无需重复提交")
    dups = dedup("memory", e["title"], e["summary"], exclude_id=entry_id)
    if dups and not force:
        raise err("DUPLICATE_FOUND", "目标记忆存在相似条目", dups)
    return create_pending("memory", title=e["title"], summary=e["summary"], tags=parse_tags_safe(e.get("tags")),
                          source="知识降级", scope=e["scope"], submitter=by, rule="知识降级为记忆：批准后才移除源条目",
                          domain=e.get("domain") or "", model=e.get("model") or "", part=e.get("part") or "",
                          target="memory", type_="experience", convert={"from": "knowledge", "entry_id": entry_id},
                          tag_ids=_tags_of("kb_entry", entry_id))


def _tags_of(etype: str, eid: str) -> list[str]:
    """取源对象的统一分类，随「升级/降级」一起带到目标模块（分类跨模块共用）。"""
    try:
        from . import taxonomy
        return [t["tag_id"] for t in taxonomy.tags_of(etype, eid)]
    except Exception:
        return []


def promote(experience_id: str, force: bool = False, by: str = "") -> dict:
    e = memory_repo.get_experience(experience_id)
    if not e:
        raise err("NOT_FOUND", "经验条目不存在")
    if repo.pending_convert_exists("knowledge", "convert_experience_id", experience_id):
        raise err("TRANSFER_ALREADY_PENDING", "已在待审，无需重复提交")
    dups = dedup("knowledge", e["title"], e["statement"], exclude_id=experience_id)
    if dups and not force:
        raise err("DUPLICATE_FOUND", "目标知识库存在相似条目", dups)
    return create_pending("knowledge", title=e["title"], summary=e["statement"], tags=["经验升级"],
                          source="记忆升级", scope=e["scope"], submitter=by, rule="记忆升级为知识：批准后才移除源经验",
                          domain=e.get("domain") or "", model=e.get("model") or "", part=e.get("part") or "",
                          target="lib-mesh", type_="knowledge", convert={"from": "experience", "experience_id": experience_id},
                          tag_ids=_tags_of("memory_experience", experience_id))


def stats() -> dict:
    out = {"knowledge": {"pending": 0, "approved": 0, "rejected": 0},
           "memory": {"pending": 0, "approved": 0, "rejected": 0}}
    for r in repo.stats_rows():
        out.setdefault(r["module"], {})[r["status"]] = r["c"]
    return out
