"""知识库多维分面接口回归。

覆盖：维度增删改 / 章节树增删改 / 打标 / 自动打标 / 视图库 / 交叉矩阵 / 执行期取知识。
用法：环境\\03-Python运行时\\runtime\\python.exe platform\\tools\\kb_facet_smoke.py
"""
from __future__ import annotations

import json
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8010/api/v1"
PASS, FAIL = [], []


def call(method: str, path: str, body=None, user="u-admin"):
    url = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-User-Id", user)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}


def check(name: str, cond: bool, extra=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {extra}")


def main():
    # 1 维度列表
    s, r = call("GET", "/kb/facets")
    items = r.get("items", [])
    # 基线快照：用户可以在界面上自建维度（如「密级」），那是合法业务数据，
    # 回归不得把它当残留删掉。收尾断言只校验「回到跑本脚本之前的状态」。
    baseline_ids = {i["facet_id"] for i in items}
    check("维度列表 5 个内置维度", s == 200 and len(items) >= 5, f"{len(items)} 个")
    codes = {i["facet_id"] for i in items}
    check("含 domain/discipline/nature/object/model",
          {"domain", "discipline", "nature", "object", "model"} <= codes)

    # 2 章节树
    s, r = call("GET", "/kb/tags?facet_id=nature")
    tags = r.get("items", [])
    check("性质维度章节树", s == 200 and len(tags) >= 6, f"{len(tags)} 章节")
    names = {t["name"] for t in tags}
    check("含成功经验/失败教训/参考规范", {"成功经验", "失败教训", "参考规范"} <= names)

    # 3 新增自定义维度（用户可自建，如「密级」）
    s, r = call("POST", "/kb/facets", {"name": "密级", "description": "自定义维度验证", "color": "#888888"})
    fid = r.get("facet_id")
    check("新增自定义维度", s == 200 and bool(fid), str(fid))

    # 4 自定义维度下建章节
    s, r = call("POST", "/kb/tags", {"facet_id": fid, "name": "内部", "code": "internal"})
    tid = r.get("tag_id")
    check("自定义维度建章节", s == 200 and bool(tid), str(tid))
    s, r = call("POST", "/kb/tags", {"facet_id": fid, "name": "受限", "code": "restricted", "parent_id": tid})
    child = r.get("tag_id")
    check("建子章节", s == 200 and bool(child), str(child))

    # 5 防成环
    s, r = call("PATCH", f"/kb/tags/{tid}", {"parent_id": child})
    check("拒绝把父章节挂到子章节下（防成环）", s >= 400, f"HTTP {s}")

    # 6 内置维度不可删
    s, r = call("DELETE", "/kb/facets/domain")
    check("内置维度受保护不可删", s >= 400, f"HTTP {s}")

    # 7 改名 + 删自定义维度
    s, _ = call("PATCH", f"/kb/facets/{fid}", {"name": "密级(改)"})
    check("维度改名", s == 200)

    # 8 视图库
    s, r = call("GET", "/kb/views")
    views = r.get("items", [])
    check("视图库 >= 8", s == 200 and len(views) >= 8, f"{len(views)} 个")
    vn = {v["name"]: v["count"] for v in views}
    check("成功经验库有条目", vn.get("成功经验库", 0) > 0, str(vn.get("成功经验库")))
    check("失败教训库有条目", vn.get("失败教训库", 0) > 0, str(vn.get("失败教训库")))
    check("处理方法库有条目", vn.get("处理方法库", 0) > 0, str(vn.get("处理方法库")))

    # 9 视图取条目
    s, r = call("GET", "/kb/views/v-method/entries")
    check("处理方法库取条目", s == 200 and len(r.get("items", [])) > 0, f"{len(r.get('items', []))} 条")
    ok_facets = all("facets" in e for e in r.get("items", []))
    check("视图条目带分面标签", ok_facets)

    # 10 自建视图：航天领域 + 失败教训（跨维 AND）
    s, r = call("POST", "/kb/views", {"name": "航天失败教训", "filters": {"domain": ["space"], "nature": ["failure"]}})
    vid = r.get("view_id")
    check("自建跨维视图", s == 200 and bool(vid), str(vid))
    s, r = call("GET", f"/kb/views/{vid}/entries")
    check("跨维视图可查询（当前应为空，库中无航天内容）", s == 200, f"{r.get('total')} 条")

    # 11 任意维度组合查询
    s, r = call("POST", "/kb/query", {"filters": {"domain": ["missile"], "nature": ["method"]}})
    check("导弹×处理方法 组合查询", s == 200 and r.get("total", 0) > 0, f"{r.get('total')} 条")

    # 12 交叉矩阵
    s, r = call("GET", "/kb/matrix")
    check("领域×性质 交叉矩阵", s == 200 and len(r.get("rows", [])) >= 7, f"{len(r.get('rows', []))} 行")

    # 13 规则自动打标建议
    s, r = call("POST", "/kb/suggest", {"text": "船舶水动力网格划分失败，自由边未清零，需调整公差重试", "title": "船舶网格失败教训"})
    sug = r.get("items", [])
    scodes = {x["code"] for x in sug}
    check("自动打标命中船舶领域", "ship" in scodes, str(sorted(scodes)))
    check("自动打标命中失败教训", "failure" in scodes)
    check("自动打标带证据词", all(x.get("evidence") for x in sug))

    # 14 打标 CRUD（拿一条真实条目）
    s, r = call("POST", "/kb/query", {"filters": {"nature": ["success"]}, "limit": 1})
    eid = (r.get("items") or [{}])[0].get("entry_id")
    if eid:
        s, before = call("GET", f"/kb/entries/{eid}/tags")
        s, r = call("POST", f"/kb/entries/{eid}/tags", {"tag_ids": [tid]})
        check("增量挂自定义标签", s == 200 and r.get("added", 0) >= 1)
        s, mid = call("GET", f"/kb/entries/{eid}/tags")
        check("标签已生效", any(t["tag_id"] == tid for t in mid.get("items", [])))
        s, r = call("DELETE", f"/kb/entries/{eid}/tags/{tid}")
        check("解挂标签", s == 200)
        s, after = call("GET", f"/kb/entries/{eid}/tags")
        check("解挂后恢复原状", len(after.get("items", [])) == len(before.get("items", [])))
    else:
        check("取到样本条目", False, "无条目")

    # 15 执行期取知识（02A/02/编排统一入口）
    s, r = call("POST", "/kb/resolve", {"domain": "导弹 Ma6", "part": "弹身", "stage": "水密"})
    g = r.get("groups", {})
    check("执行期 resolve 返回分组", s == 200 and bool(g), str({k: len(v) for k, v in g.items()}))
    check("resolve 领域归一 导弹 Ma6→missile", r.get("filters", {}).get("domain") == ["missile"],
          str(r.get("filters")))
    check("resolve 有方法或经验可用", len(g.get("method", [])) + len(g.get("experience", [])) > 0)

    # 16 权限：viewer 不能写
    s, r = call("POST", "/kb/facets", {"name": "越权维度"}, user="u-viewer")
    check("viewer 建维度被拒", s >= 400, f"HTTP {s}")

    # 17 清理：删自建视图与自定义维度（连带章节）
    call("DELETE", f"/kb/views/{vid}")
    s, r = call("DELETE", f"/kb/facets/{fid}")
    check("删自定义维度连带清理", s == 200)
    s, r = call("GET", "/kb/facets")
    after_ids = {i["facet_id"] for i in r.get("items", [])}
    # 口径修正（v3.27）：原来写死 == 5，与开头 L41 的 >= 5 自相矛盾 ——
    # 只要用户在界面上自建过维度（真实数据），这条就必然假失败。
    # 改为「与开跑前基线完全一致」：既证明本脚本自清理彻底，又不动用户数据。
    check("清理后回到跑前基线（含用户自建维度）", after_ids == baseline_ids,
          f"{len(after_ids)} 个；多出={sorted(after_ids - baseline_ids)} "
          f"缺失={sorted(baseline_ids - after_ids)}")
    check("5 个内置维度始终在位",
          {"domain", "discipline", "nature", "object", "model"} <= after_ids)

    print(f"\n结果：{len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("失败项：" + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
