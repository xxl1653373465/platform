"""审批域 repo 下沉离线回归（临时库隔离，不发 HTTP、不依赖 Milvus）。

覆盖 approve/reject/edit/transfer/dedup/promote/demote/stats 全 saga，
重点验证搬移后列值口径与历史一致（含 knowledge_entry/memory_experience 的
project/model 历史映射），以及参数记忆「批准只改状态不插经验」的防重口径。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_approval_check.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import db                              # noqa: E402
from app.core.errors import ApiError                 # noqa: E402
from app.migrations import run_migrations            # noqa: E402

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def must(row):
    """回归口径：行必须存在，缺失即显式失败（与原 TypeError 崩溃等价，信息更可读）。"""
    assert row is not None, "预期行不存在"
    return row


def expect_err(name, fn, code):
    try:
        fn()
        rec(name, False, "未抛错")
    except ApiError as e:
        rec(name, e.code == code, f"实际 {e.code}")
    except Exception as e:
        rec(name, False, f"异常类型 {type(e).__name__}: {e}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="approval_check_"))
    c = sqlite3.connect(str(tmp / "approval.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c
    db.execute("INSERT INTO knowledge_library(library_id,name) VALUES('lib-mesh','网格知识库')")

    from app.services import approvals as svc
    from app.repo import approval_repo as repo, memory_repo

    # ---- A1 知识审批：批准入库 + 库计数 + 历史列值口径 ----
    r = svc.create_pending("knowledge", title="边界层加密经验", summary="y+ 取 1 效果最好",
                           tags=["网格"], source="对话沉淀", scope="项目", submitter="王工",
                           domain="气动", model="DF", part="弹身", target="lib-mesh")
    uid1 = r["uid"]
    res = svc.approve(uid1, "审核员")
    e = repo.get_knowledge_entry(res["entry_id"])
    rec("A1: 批准生成知识条目", e is not None and e["title"] == "边界层加密经验")
    assert e is not None
    rec("A1: 历史口径 project=model", e["project"] == "DF" and e["model"] == "DF"
        and e["domain"] == "气动" and e["part"] == "弹身", f"实际 {dict(e)}")
    lib = db.one("SELECT docs,vectors FROM knowledge_library WHERE library_id='lib-mesh'")
    assert lib is not None
    rec("A1: 库计数 +1", lib["docs"] == 1 and lib["vectors"] == 1)
    rec("A1: 状态 approved", must(repo.get_item(uid1))["status"] == "approved")
    expect_err("A1: 重复批准报错", lambda: svc.approve(uid1, "x"), "TASK_STATE_INVALID")

    # ---- A2 经验审批：批准发布 + 历史口径 ----
    r2 = svc.create_pending("memory", title="湍流模型选择", summary="SST k-omega 适合分离流",
                            type_="experience", scope="项目", submitter="李工", model="DF")
    res2 = svc.approve(r2["uid"], "审核员")
    exp = memory_repo.get_experience(res2["entry_id"])
    rec("A2: 批准生成经验", exp is not None and exp["status"] == "published")
    assert exp is not None
    rec("A2: 历史口径 project=model", exp["project"] == "DF" and exp["owner"] == "审核员")

    # ---- A3 参数记忆：批准只改状态，不插经验 ----
    memory_repo.add_param("mp-t1", key="y_plus", value="1.0", scope="项目", source_task="",
                          confidence=0.9, domain="", model="", part="", owner="王工", team="", project="")
    n_exp_before = len(memory_repo.list_experiences())
    r3 = svc.create_pending("memory", title="参数记忆：y_plus", summary="y_plus = 1.0",
                            type_="param", target="mp-t1", scope="项目", submitter="王工")
    res3 = svc.approve(r3["uid"], "审核员")
    rec("A3: 批准只发布参数", res3["entry_id"] == "mp-t1"
        and must(db.one("SELECT status FROM memory_param WHERE id='mp-t1'"))["status"] == "published")
    rec("A3: 不重复插经验", len(memory_repo.list_experiences()) == n_exp_before)

    # ---- A4 驳回：理由必填 + 参数驳回删行 ----
    expect_err("A4: 驳回必须填理由", lambda: svc.reject(r3["uid"], "  ", "x"), "VALIDATION_ERROR")
    memory_repo.add_param("mp-t2", key="k2", value="v", scope="项目", source_task="",
                          confidence=0.8, domain="", model="", part="", owner="王工", team="", project="")
    r4 = svc.create_pending("memory", title="参数记忆：k2", summary="k2 = v",
                            type_="param", target="mp-t2", scope="项目", submitter="王工")
    svc.reject(r4["uid"], "口径不对", "审核员")
    rec("A4: 驳回删除参数行", memory_repo.get_experience("mp-t2") is None
        and db.one("SELECT 1 FROM memory_param WHERE id='mp-t2'") is None)
    rec("A4: 状态 rejected 带理由", must(repo.get_item(r4["uid"]))["reason"] == "口径不对")

    # ---- A5 编辑白名单 ----
    r5 = svc.create_pending("knowledge", title="原标题", summary="原摘要", scope="项目", submitter="王工")
    svc.edit(r5["uid"], {"title": "新标题", "status": "approved", "submitter": "黑客"})
    it = repo.get_item(r5["uid"])
    assert it is not None
    rec("A5: 白名单内生效", it["title"] == "新标题")
    rec("A5: 越权字段忽略", it["status"] == "pending" and it["submitter"] == "王工")
    svc.edit(r5["uid"], {"tags": ["a", "b"]})
    import json as _json
    rec("A5: tags 列表自动序列化", _json.loads(must(repo.get_item(r5["uid"]))["tags"]) == ["a", "b"])

    # ---- A6 改投 ----
    res6 = svc.transfer(r5["uid"], "memory", by="审核员")
    rec("A6: 改投成功", res6["ok"] and must(repo.get_item(r5["uid"]))["module"] == "memory"
        and must(repo.get_item(r5["uid"]))["moved_from"] == "knowledge")
    expect_err("A6: 同模块改投报错", lambda: svc.transfer(r5["uid"], "memory"), "TRANSFER_SAME_MODULE")
    expect_err("A6: 非法模块报错", lambda: svc.transfer(r5["uid"], "bogus"), "VALIDATION_ERROR")

    # ---- A7 查重 ----
    dups = svc.dedup("knowledge", "边界层加密经验", "")
    rec("A7: 相似标题命中", any(d["id"] == e["entry_id"] for d in dups))

    # ---- A8 升级/降级转化：批准后移除源对象 ----
    res8 = svc.promote(exp["id"], force=True, by="王工")
    rec("A8: 升级创建待审", res8["status"] == "pending_approval" or res8.get("uid"))
    expect_err("A8: 重复升级拦截", lambda: svc.promote(exp["id"], force=True), "TRANSFER_ALREADY_PENDING")
    svc.approve(res8["uid"], "审核员")
    rec("A8: 批准后源经验移除", memory_repo.get_experience(exp["id"]) is None)
    new_entry = repo.get_knowledge_entry(must(db.one(
        "SELECT entry_id FROM knowledge_entry WHERE title='湍流模型选择'"))["entry_id"])
    rec("A8: 目标知识生成", new_entry is not None)
    assert new_entry is not None
    res9 = svc.demote(new_entry["entry_id"], force=True, by="王工")
    svc.approve(res9["uid"], "审核员")
    rec("A8: 降级批准后源条目移除", repo.get_knowledge_entry(new_entry["entry_id"]) is None)
    lib2 = db.one("SELECT docs FROM knowledge_library WHERE library_id='lib-mesh'")
    assert lib2 is not None
    rec("A8: 降级库计数 -1", lib2["docs"] == 1, f"实际 {lib2['docs']}")

    # ---- A9 统计 / 卡片 / 分层约束 ----
    st = svc.stats()
    rec("A9: stats 结构", st["knowledge"]["approved"] >= 1 and st["memory"]["rejected"] >= 1)
    db.execute("INSERT INTO capture_card(card_id,session_id,type,summary,action,created_at) "
               "VALUES('cc-1','s-1','param','s','none','2026-01-01')")
    repo.mark_card_pending("cc-1")
    rec("A9: 卡片标记 pending", repo.list_cards("s-1")[0]["action"] == "pending")
    rec("A9: 卡片会话过滤", repo.list_cards("nope") == [])
    for f in ("backend/app/api/approvals.py", "backend/app/services/approvals.py"):
        src = (ROOT / f).read_text(encoding="utf-8")
        rec(f"A9: {f.split('/')[-1]} 无直写 SQL",
            "SELECT " not in src and "INSERT INTO" not in src and "UPDATE " not in src
            and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("审批域回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
