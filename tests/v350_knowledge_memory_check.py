"""v3.50 知识路由 / 长期记忆召回 / 会话级知识缓存 离线回归。

不走 LLM、不发 HTTP、不写库：把被测模块依赖的 repo 取数函数与 loop._knowledge_for
替换成内存假实现（签名与原函数一致），只验证 v3.50 新增的纯逻辑：
  M  memory_recall：词项打分、published 优先 + 置信度排序、领域/kind 过滤、
     零分剔除、异常降级、渲染（参数值不截断 / max_chars）。
  C  knowledge.catalog：路由强弱项打分、resolve_library 宽容匹配、目录 TTL 缓存
     与 invalidate、render_catalog 正文段数标注与预算。
  K  agent.loop._knowledge_cached：命中复用、问句归一化、key 维度（库/limit/
     智能体配置库）、session=None 旁路、64 条上限。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\v350_knowledge_memory_check.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services import memory_recall                       # noqa: E402
from app.services.knowledge import catalog                   # noqa: E402
from app.services.agent import loop                          # noqa: E402
from app.repo import memory_repo, knowledge_repo             # noqa: E402

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else FAIL}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


# ---------------------------------------------------------------- 假取数
PARAMS = [
    {"id": "mp-A", "key": "y_plus", "value": "1.0", "domain": "气动", "model": "DF",
     "part": "弹身", "confidence": 0.9, "status": "pending"},
    {"id": "mp-B", "key": "y_plus", "value": "0.8", "domain": "气动", "model": "",
     "part": "", "confidence": 0.5, "status": "published"},
    {"id": "mp-C", "key": "unrelated", "value": "zzz", "domain": "热", "model": "",
     "part": "", "confidence": 0.9, "status": "published"},
    {"id": "mp-D", "key": "y_plus", "value": "1.2", "domain": "气动", "model": "",
     "part": "", "confidence": 0.95, "status": "published"},
]
EXPS = [{"id": "me-1", "title": "y_plus 经验", "statement": "取 y_plus 1.0",
         "evidence": "", "domain": "气动", "status": "published"}]
LEDGER = [{"id": "ml-1", "task_id": "t1", "task": "生成面网格", "lesson": "y_plus 用 1.0",
           "result": "", "reusable_params": "y_plus=1.0", "domain": "气动"}]


def fake_list_params(scope: str = "") -> list[dict]:
    return [dict(p) for p in PARAMS]


def fake_list_experiences() -> list[dict]:
    return [dict(e) for e in EXPS]


def fake_list_ledger() -> list[dict]:
    return [dict(r) for r in LEDGER]


memory_repo.list_params = fake_list_params
memory_repo.list_experiences = fake_list_experiences
memory_repo.list_ledger = fake_list_ledger

LIB_ROWS = [
    {"library_id": "lib-grid", "name": "GridStar 工具参数库", "description": "网格工具参数",
     "domain": "气动", "entries": 3, "chunks": 0},
    {"library_id": "lib-aero", "name": "气动理论库", "description": "气动基础理论",
     "domain": "气动", "entries": 5, "chunks": 12},
]
TITLES = {
    "lib-grid": [{"entry_id": "e1", "title": "水密公差 0.004 的适用场景"}],
    "lib-aero": [{"entry_id": "e2", "title": "边界层理论"}],
}


def fake_catalog_rows() -> list[dict]:
    return [dict(r) for r in LIB_ROWS]


def fake_entry_titles(lid: str, limit: int = 8) -> list[dict]:
    return [dict(t) for t in TITLES.get(lid, [])][:limit]


knowledge_repo.library_catalog_rows = fake_catalog_rows
knowledge_repo.entry_titles_of = fake_entry_titles


def main():
    # ================= M memory_recall =================
    ids = [p["id"] for p in memory_recall.recall("y_plus")["param"]]
    rec("M1: published 优先 + 置信度降序 + pending 垫底", ids == ["mp-D", "mp-B", "mp-A"], f"实际 {ids}")
    rec("M2: 零分条目剔除（has_query）", "mp-C" not in ids)
    dom = [p["id"] for p in memory_recall.recall("", domain="气动")["param"]]
    rec("M3: 领域过滤剔除异领域", "mp-C" not in dom and len(dom) == 3, f"实际 {dom}")
    only = memory_recall.recall("y_plus", kind="param")
    rec("M4: kind=param 只查参数", only["experience"] == [] and only["ledger"] == [])
    rec("M5: 无问句返回全量（limit 内）", len(memory_recall.recall("")["param"]) == 4)
    rec("M6: 同分 published 按置信度排序", ids.index("mp-D") < ids.index("mp-B"))

    # 异常降级：取数抛错 → 返回空结构而非崩溃
    def boom(scope: str = "") -> list[dict]:
        raise RuntimeError("db down")
    memory_repo.list_params = boom
    deg = memory_recall.recall("y_plus")
    rec("M7: 取数异常降级为空", deg["param"] == [] and deg["experience"] == [] and deg["ledger"] == [])
    memory_repo.list_params = fake_list_params

    res = memory_recall.recall("y_plus")
    text = memory_recall.render_recall(res)
    rec("M8: 渲染含参数值与 status 标注", "y_plus = 1.2" in text and "[published" in text)
    long_res = {"param": [{"key": "k", "value": "V" * 300, "status": "published", "confidence": 0.9}]}
    rec("M8: 参数值不截断", "V" * 300 in memory_recall.render_recall(long_res))
    rec("M9: render max_chars 生效", len(memory_recall.render_recall(long_res, max_chars=20)) <= 20)
    rec("M10: 无命中 recall_prompt 返回空串", memory_recall.recall_prompt("zzzznomatch") == "")

    # ================= C knowledge.catalog =================
    catalog.invalidate()
    catalog.library_catalog(force=True)
    rec("C1: 路由强判别项命中对应库", catalog.route("GridStar 工具参数") == ["lib-grid"])
    rec("C2: 空问句路由为空", catalog.route("") == [])
    both = catalog.route("气动")
    rec("C2: 弱项路由覆盖多库（同分按 id）", set(both) == {"lib-aero", "lib-grid"}, f"实际 {both}")
    rec("C3: resolve 精确 id", catalog.resolve_library("lib-grid") == "lib-grid")
    rec("C4: resolve 去空格宽容库名", catalog.resolve_library("GridStar工具参数库") == "lib-grid")
    rec("C5: resolve 包含匹配兜底", catalog.resolve_library("工具参数库") == "lib-grid")
    rec("C6: resolve 未知返回 None", catalog.resolve_library("不存在库") is None)
    catalog.invalidate()
    a = catalog.library_catalog()
    b = catalog.library_catalog()
    rec("C7: TTL 内缓存命中（同一对象）", a is b and len(a) == 2)
    catalog.invalidate()
    c = catalog.library_catalog()
    rec("C7: invalidate 后重建", c is not a and len(c) == 2)
    rendered = catalog.render_catalog()
    rec("C8: 目录标注正文段数（0/12）", "正文 0 段" in rendered and "正文 12 段" in rendered)
    rec("C9: 小预算不附库行", "lib-grid" not in catalog.render_catalog(max_chars=10))
    rec("C10: library_names_map 正确", catalog.library_names_map() ==
        {"lib-grid": "GridStar 工具参数库", "lib-aero": "气动理论库"})

    # ================= K loop._knowledge_cached =================
    calls = {"n": 0}

    def fake_kf(text: str, limit: int = 3, agent: dict | None = None,
                library: str = "") -> tuple[str, dict]:
        calls["n"] += 1
        return (f"K:{text}:{limit}:{library}", {"g": 1})

    loop._knowledge_for = fake_kf
    s = SimpleNamespace(kb_cache={})
    r1 = loop._knowledge_cached("y_plus 气动", session=s)
    r2 = loop._knowledge_cached("y_plus 气动", session=s)
    rec("K1: 同问句命中缓存（只查一次）", calls["n"] == 1 and r1 == r2)
    loop._knowledge_cached("  Y_Plus   气动 ", session=s)
    rec("K2: 问句归一化（大小写/空白）后命中", calls["n"] == 1)
    loop._knowledge_cached("y_plus 气动", library="lib-grid", session=s)
    rec("K3: 选中库不同 → 新 key", calls["n"] == 2)
    loop._knowledge_cached("y_plus 气动", limit=5, session=s)
    rec("K4: limit 不同 → 新 key", calls["n"] == 3)
    loop._knowledge_cached("y_plus 气动", session=None)
    loop._knowledge_cached("y_plus 气动", session=None)
    rec("K5: session=None 旁路缓存（每次查）", calls["n"] == 5)
    s2 = SimpleNamespace(kb_cache={f"k{i}": ("x", {}) for i in range(64)})
    before = calls["n"]
    loop._knowledge_cached("brand new question", session=s2)
    rec("K6: 64 条上限不再写入但仍返回结果", calls["n"] == before + 1 and len(s2.kb_cache) == 64)
    s3 = SimpleNamespace(kb_cache={})
    loop._knowledge_cached("q", agent={"knowledge_libs": ["lib-grid"]}, session=s3)
    loop._knowledge_cached("q", agent={"knowledge_libs": ["lib-aero"]}, session=s3)
    rec("K7: 智能体配置库不同 → 不同 key", len(s3.kb_cache) == 2)

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("v3.50 知识/记忆/缓存离线回归全部通过（假取数隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
