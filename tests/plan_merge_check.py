"""计划幂等合并离线回归（不碰生产库、不发 HTTP）。

背景：原 create_plan 是全量重建，模型每重提一次计划就把已完成步骤抹回 pending，
快照显示「进度 0/N」→ 模型以为没建对又重建 → 死循环（实测某轮 29 次调用里
18 次是 update_plan，跑完 10 分钟计划仍是 0/8）。

验证：
  P1  首次建树：进度 0/N，含子节点的阶段自动 in_progress。
  P2  重提同一份计划 → no-op，已完成进度不被清零。
  P3  换 plan_id 写法（下划线↔连字符）重提 → 进度仍保留。
  P4  换步骤 id 但标题相同 → 按标题匹配保进度，且新 id 能被 update_node_status 找到。
  P5  入参 status 被采纳；想把它改回 pending 一律拒绝（只进不退）。
  P6  新增步骤 → total 增加，已完成保留。
  P7  删除未完成旧步骤 → 移除；删除已完成旧步骤 → 保留（不抹掉已做的工作）。
  P8  signature()：状态未变则相同，变了则不同（供 loop 去重 plan_update）。
  P9  全部完成后 is_complete() 为真（不再被强制续跑拖着空转）。
  P10 落库往返：重新 load 进度不丢。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\plan_merge_check.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import db                              # noqa: E402
from app.migrations import run_migrations            # noqa: E402

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def tree(pl):
    """取计划树并断言非空（planner.plan 是 Optional，回归里必须已建树）。"""
    assert pl.plan is not None, "计划树未建立"
    return pl.plan


def phases(step_ids=("1.1", "1.2", "2.1", "2.2")):
    """两阶段四步骤的标准计划；step_ids 可换写法模拟模型改 id。"""
    return [
        {"id": "1", "title": "表面网格", "children": [
            {"id": step_ids[0], "title": "生成面网格"},
            {"id": step_ids[1], "title": "面网格质量检查"}]},
        {"id": "2", "title": "空间网格", "children": [
            {"id": step_ids[2], "title": "生成体网格"},
            {"id": step_ids[3], "title": "体网格质量检查"}]},
    ]


def main():
    tmp = Path(tempfile.mkdtemp(prefix="plan_check_"))
    c = sqlite3.connect(str(tmp / "plan.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.services.agent.planner import HierarchicalPlanner

    sid = "plan-check-session"
    p = HierarchicalPlanner(sid, max_depth=3)

    # P1 首次建树
    p.create_plan("missile_mesh_flow", "导弹网格全流程", phases())
    d, t = tree(p).progress()
    rec("P1 首次建树 0/4 且阶段自动进行中",
        (d, t) == (0, 4) and all(ph.status == "in_progress" for ph in tree(p).children),
        f"{d}/{t}")

    # 做掉前两步
    p.update_node("1.1", "done")
    p.update_node("1.2", "done")
    sig_before = p.signature()

    # P2 重提同一份计划
    msg = p.create_plan("missile_mesh_flow", "导弹网格全流程", phases())
    d, t = tree(p).progress()
    rec("P2 重提同一份计划不清零进度", (d, t) == (2, 4), f"{d}/{t} msg={msg[:40]}")
    rec("P2b 结构未变时给出 no-op 回执", "结构未变" in msg, msg[:60])

    # P3 换 plan_id 写法
    p.create_plan("missile-mesh-flow", "导弹网格全流程", phases())
    d, t = tree(p).progress()
    rec("P3 换 plan_id 写法仍保进度", (d, t) == (2, 4), f"{d}/{t}")

    # P4 换步骤 id（标题不变）
    p.create_plan("missile_mesh_v2", "导弹网格全流程",
                  phases(("step1", "step2", "step3", "step4")))
    d, t = tree(p).progress()
    ok_id = p.update_node("step3", "done")
    d2, _ = tree(p).progress()
    rec("P4 换步骤 id 按标题保进度且新 id 可用",
        (d, t) == (2, 4) and not ok_id.startswith("Error") and d2 == 3,
        f"{d}/{t} -> {d2} msg={ok_id[:40]}")

    # P5 入参 status：前进采纳、回退拒绝
    ph = phases(("step1", "step2", "step3", "step4"))
    ph[1]["children"][1]["status"] = "done"          # step4 直接标完成
    p.create_plan("missile_mesh_v2", "导弹网格全流程", ph)
    d, t = tree(p).progress()
    rec("P5 入参 status=done 被采纳", (d, t) == (4, 4), f"{d}/{t}")

    ph_back = phases(("step1", "step2", "step3", "step4"))
    for x in ph_back:
        x["status"] = "pending"
        for ch in x["children"]:
            ch["status"] = "pending"                 # 想把已完成的改回待开始
    p.create_plan("missile_mesh_v2", "导弹网格全流程", ph_back)
    d, t = tree(p).progress()
    rec("P5b 回退 pending 被拒绝（只进不退）", (d, t) == (4, 4), f"{d}/{t}")

    # P9 全部完成
    rec("P9 全部完成后 is_complete 为真", p.is_complete())

    # P8 signature 去重口径
    sig_same = p.signature()
    p.create_plan("missile_mesh_v2", "导弹网格全流程", ph_back)   # 又一次无效重提
    rec("P8 状态未变 signature 相同", p.signature() == sig_same)
    rec("P8b 状态变化 signature 不同", sig_before != sig_same)

    # P6 新增步骤（在已完成计划上追加阶段）
    ph_add = phases(("step1", "step2", "step3", "step4"))
    ph_add.append({"id": "3", "title": "收尾", "children": [
        {"id": "step5", "title": "导出网格"}]})
    p.create_plan("missile_mesh_v3", "导弹网格全流程", ph_add)
    d, t = tree(p).progress()
    rec("P6 新增步骤 total 增加且已完成保留", (d, t) == (4, 5), f"{d}/{t}")

    # P7 删除旧步骤：未完成的移除、已完成的保留
    ph_del = [{"id": "1", "title": "表面网格", "children": [
        {"id": "step1", "title": "生成面网格"}]}]      # step2 已完成但被删；step5 未完成被删
    p.create_plan("missile_mesh_v4", "导弹网格全流程", ph_del)
    titles = [ch.title for ph in tree(p).children for ch in ph.children]
    d, t = tree(p).progress()
    # 已完成的 step2 与整个已完成的「空间网格」阶段都保留（4 步全 done）；
    # 未完成的「收尾/导出网格」被移除，不会把计划永久卡在未完成。
    rec("P7 已完成旧节点保留、未完成旧节点移除",
        "面网格质量检查" in titles and "体网格质量检查" in titles
        and "导出网格" not in titles and (d, t) == (4, 4),
        f"{titles} {d}/{t}")
    rec("P7b 移除未完成阶段后计划仍可收尾", p.is_complete())

    # P10 落库往返
    p2 = HierarchicalPlanner(sid, max_depth=3)
    d2, t2 = tree(p2).progress()
    rec("P10 重新加载进度不丢", (d2, t2) == (d, t), f"{d2}/{t2} vs {d}/{t}")

    # P11 真实抖动序列回放：复刻线上某轮 18 次 update_plan 的 plan_id 序列，
    #     中间穿插 update_node_status。改动前每次重提都把进度抹回 0/8。
    real_ids = ["missile_mesh_flow", "missile-mesh-flow", "missile_mesh_flow",
                "missile-mesh-flow", "missile-mesh-flow", "missile_mesh_full",
                "missile_mesh_full", "missile-mesh-v2", "missile-mesh-flow",
                "missile_cfd_meshing", "missile_cfd_mesh_v2", "missile-cfd-v2",
                "missile_cfd_mesh_v2", "missile_cfd_mesh_v2", "missile_cfd_mesh_v2",
                "missile_mesh_v2", "missile_cfd_meshing", "missile_mesh_workflow"]
    rp = HierarchicalPlanner("plan-replay-session", max_depth=3)
    four = [
        {"id": "1", "title": "AI分部件分割", "children": [
            {"id": "1.1", "title": "ClassifyMissile"},
            {"id": "1.2", "title": "获取分部件分组结果"}]},
        {"id": "2", "title": "表面网格生成", "children": [
            {"id": "2.1", "title": "MissileSurfMeshGenerate"},
            {"id": "2.2", "title": "面网格质量检查"}]},
        {"id": "3", "title": "各向异性处理", "children": [
            {"id": "3.1", "title": "弹身各向异性铺底"},
            {"id": "3.2", "title": "弹翼各向异性铺底"}]},
        {"id": "4", "title": "空间网格生成与质量检查", "children": [
            {"id": "4.1", "title": "生成外场与体网格"},
            {"id": "4.2", "title": "体网格质量检查"}]},
    ]
    rp.create_plan(real_ids[0], "导弹CFD网格生成全流程", four)
    rp.update_node("1.1", "done")
    rp.update_node("1.2", "done")
    rp.update_node("2.1", "in_progress")
    for pid in real_ids[1:]:
        rp.create_plan(pid, "导弹CFD网格生成全流程", four)
    d, t = tree(rp).progress()
    rec("P11 真实 18 次重提序列后进度不归零", (d, t) == (2, 8), f"{d}/{t}")
    # 模型中途改用 stepN 写法（线上 turn15 起），标题不变 → 仍认得出已完成的步骤
    renamed = [{"id": f"p{i+1}", "title": ph["title"], "children": [
        {"id": f"step{i*2+j+1}", "title": ch["title"]}
        for j, ch in enumerate(ph["children"])]} for i, ph in enumerate(four)]
    rp.create_plan("missile_cfd_meshing", "导弹CFD网格生成全流程", renamed)
    ok = rp.update_node("step3", "done")
    d, t = tree(rp).progress()
    rec("P11b 改用 stepN 写法后仍能推进", (d, t) == (3, 8) and not ok.startswith("Error"),
        f"{d}/{t} {ok[:40]}")

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("失败项：" + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
