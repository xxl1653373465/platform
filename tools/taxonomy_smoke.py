"""统一分类体系 + 图谱高亮 + 入库进度 专项回归（需求 #35/#36/#37/#38）。

覆盖：
  1. 统一分类：一处新建 → 知识库/记忆/MCP/Skill/智能体五类表单都能选到（解耦验证）
  2. 跨模块反查、同维 OR 跨维 AND、删分类不删对象
  3. 知识库库列表与原型对齐（10 个业务库 + 应用领域非空）
  4. 图谱查询返回可用于高亮的 node_id / edge_id
  5. 流式入库：六步进度逐帧到达，最后一帧带 result

用法：环境\\03-Python运行时\\runtime\\python.exe platform\\tools\\taxonomy_smoke.py
前置：后端已在 127.0.0.1:8010 运行。
"""
from __future__ import annotations

import json
import time
import urllib.request
import urllib.error
import uuid

BASE = "http://127.0.0.1:8010/api/v1"
PASS, FAIL = [], []


def call(method: str, path: str, body=None, user="u-admin"):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-User-Id", user)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {extra}")


def main():
    suffix = uuid.uuid4().hex[:6]

    # ── 1 统一分类：新建维度 + 章节 ────────────────────────────────
    s, r = call("POST", "/taxonomy/facets", {"name": "回归维度" + suffix, "description": "跨模块共用验证"})
    fid = r.get("facet_id")
    check("统一分类新建维度", s == 200 and bool(fid), str(fid))
    s, r = call("POST", "/taxonomy/tags", {"facet_id": fid, "name": "回归分类A" + suffix})
    tag_a = r.get("tag_id")
    check("统一分类新建章节", s == 200 and bool(tag_a), str(tag_a))
    s, r = call("POST", "/taxonomy/tags", {"facet_id": fid, "name": "回归分类B" + suffix})
    tag_b = r.get("tag_id")
    assert tag_a and tag_b, "回归分类创建失败"

    # picker 一次返回全部维度 + 章节树（前端表单只请求一次）
    s, r = call("GET", "/taxonomy/picker")
    facets = r.get("facets", [])
    check("picker 含新建维度（各模块表单立即可选）",
          s == 200 and any(f["facet_id"] == fid for f in facets), f"{len(facets)} 个维度")
    check("picker 带 entity_types 清单", len(r.get("entity_types", [])) >= 9,
          f"{len(r.get('entity_types', []))} 类")

    # ── 2 五类对象都能挂同一个分类（解耦核心断言）────────────────
    made = {}
    s, r = call("POST", "/knowledge/libraries",
                {"name": "回归库" + suffix, "scope": "全平台", "tag_ids": [tag_a]})
    made["kb_library"] = r.get("library_id")
    s, r = call("POST", "/memory/params",
                {"key": "reg_" + suffix, "value": "1", "scope": "全平台", "tag_ids": [tag_a]})
    made["memory_param"] = r.get("id")
    # 工具必须挂在「已发布」的 MCP 服务下（平台既有约束，不是本轮改动）
    s, r = call("POST", "/mcp/services", {"name": "回归MCP服务" + suffix, "endpoint": "http://127.0.0.1:5656/sse",
                                          "tag_ids": [tag_a]})
    made["mcp_service"] = r.get("service_id")
    call("POST", f"/mcp/services/{made['mcp_service']}/publish", {})
    s, r = call("POST", "/tools", {"label": "回归工具" + suffix, "tool_id": "reg_tool_" + suffix,
                                   "mcp_service_id": made["mcp_service"], "tag_ids": [tag_a]})
    made["tool"] = r.get("tool_id")
    s, r = call("POST", "/skills", {"name": "回归Skill" + suffix, "domain": "导弹",
                                    "tag_ids": [tag_a]})
    made["skill"] = r.get("skill_id")
    s, r = call("POST", "/agents/registry", {"name": "回归智能体" + suffix, "tag_ids": [tag_a]})
    made["agent"] = r.get("agent_id")

    for etype, eid in made.items():
        if not eid:
            check(f"{etype} 创建", False, "未返回 id")
            continue
        s, r = call("GET", f"/taxonomy/{etype}/{eid}/tags")
        got = [t["tag_id"] for t in r.get("items", [])]
        check(f"{etype} 挂上共用分类", s == 200 and tag_a in got, str(got))

    # 跨模块反查：一个分类下同时列出 5 类对象
    s, r = call("GET", f"/taxonomy/tag/{tag_a}/entities")
    types = {x["entity_type"] for x in r.get("items", [])}
    check("一个分类跨模块反查出多类对象",
          s == 200 and {"kb_library", "memory_param", "mcp_service", "tool", "skill", "agent"} <= types,
          str(sorted(types)))
    check("反查不泄露待审临时载体", "approval" not in types, str(sorted(types)))

    # 改分类：整体替换
    if made.get("skill"):
        s, r = call("PUT", f"/taxonomy/skill/{made['skill']}/tags", {"tag_ids": [tag_b]})
        s2, r2 = call("GET", f"/taxonomy/skill/{made['skill']}/tags")
        got = [t["tag_id"] for t in r2.get("items", [])]
        check("改分类整体替换（旧解挂新挂上）", got == [tag_b], str(got))

    # 同维 OR / 跨维 AND
    s, r = call("POST", "/taxonomy/query", {"filters": {fid: [tag_a.split(":")[-1], tag_b.split(":")[-1]]}})
    check("同维 OR 查询可用", s == 200 and r.get("total", 0) >= 1, f"total={r.get('total')}")

    # 权限：viewer 不能建维度
    s, r = call("POST", "/taxonomy/facets", {"name": "越权维度" + suffix}, user="u-viewer")
    check("viewer 建维度被拒", s == 403, f"HTTP {s}")

    # ── 3 删分类不删对象（解耦）───────────────────────────────────
    s, r = call("DELETE", f"/taxonomy/tags/{tag_b}")
    check("删除分类成功", s == 200, f"HTTP {s}")
    if made.get("skill"):
        s, r = call("GET", "/skills?enabled_only=0")
        check("删分类后 Skill 仍在（只是解挂）",
              any(x.get("skill_id") == made["skill"] for x in r.get("items", [])))
    call("DELETE", f"/taxonomy/tags/{tag_a}")
    call("DELETE", f"/taxonomy/facets/{fid}")
    s, r = call("GET", "/taxonomy/facets")
    check("清理后回到 5 个内置维度", len(r.get("items", [])) == 5, f"{len(r.get('items', []))} 个")

    # ── 3b 内置维度删除保护：拒绝后跨模块关联必须原样保留 ─────────
    # 历史缺陷：先 clear_tag 再判断 builtin，DELETE 虽被拒但 domain 关联已被误清。
    s, r = call("GET", "/taxonomy/kb_library/kb-fault/tags")
    before = {t["tag_id"] for t in r.get("items", [])}
    check("kb-fault 带 domain 关联（前置）", any(t.startswith("domain:") for t in before), str(sorted(before)))
    s, r = call("DELETE", "/kb/facets/domain")
    check("知识库路由删内置维度被拒", s in (400, 403, 409) and "BUILTIN" in json.dumps(r, ensure_ascii=False),
          f"HTTP {s}")
    s, r = call("DELETE", "/taxonomy/facets/domain")
    check("统一分类路由删内置维度被拒", s in (400, 403, 409), f"HTTP {s}")
    s, r = call("GET", "/taxonomy/kb_library/kb-fault/tags")
    after = {t["tag_id"] for t in r.get("items", [])}
    check("拒绝删除后跨模块关联原样保留", after == before and bool(before),
          f"前 {sorted(before)} → 后 {sorted(after)}")
    # 内置维度下的章节允许增删：用临时章节验证，不动共享的 domain:missile
    s, r = call("POST", "/taxonomy/tags", {"facet_id": "domain", "name": "回归领域" + suffix,
                                           "code": "regdom" + suffix})
    tmp_tag = r.get("tag_id")
    check("内置维度下可新建章节", s == 200 and bool(tmp_tag), str(tmp_tag))
    if made.get("skill") and tmp_tag:
        call("POST", f"/taxonomy/skill/{made['skill']}/tags", {"tag_ids": [tmp_tag]})
        s, r = call("DELETE", f"/taxonomy/tags/{tmp_tag}")
        check("内置维度下章节可删", s == 200, f"HTTP {s}")
        s, r = call("GET", f"/taxonomy/skill/{made['skill']}/tags")
        check("删章节后 Skill 关联已解挂", tmp_tag not in [t["tag_id"] for t in r.get("items", [])])

    # ── 3c 删父章节连带清子孙的跨模块关联（不留孤儿）─────────────
    s, r = call("POST", "/taxonomy/facets", {"name": "子树维度" + suffix})
    fid2 = r.get("facet_id")
    s, r = call("POST", "/taxonomy/tags", {"facet_id": fid2, "name": "父章节" + suffix, "code": "parent"})
    parent = r.get("tag_id")
    s, r = call("POST", "/taxonomy/tags", {"facet_id": fid2, "name": "子章节" + suffix,
                                           "code": "child", "parent_id": parent})
    child = r.get("tag_id")
    if made.get("skill"):
        call("PUT", f"/taxonomy/skill/{made['skill']}/tags", {"tag_ids": [parent, child]})
        s, r = call("DELETE", f"/taxonomy/tags/{parent}")
        check("删父章节成功（连带子孙）", s == 200 and r.get("removed_tags") == 2, str(r))
        s, r = call("GET", f"/taxonomy/skill/{made['skill']}/tags")
        got = [t["tag_id"] for t in r.get("items", [])]
        check("子孙章节的跨模块关联一并清除（无孤儿）", parent not in got and child not in got, str(got))
    call("DELETE", f"/taxonomy/facets/{fid2}")

    # ── 4 知识库与原型对齐 ───────────────────────────────────────
    s, r = call("GET", "/knowledge/libraries")
    libs = {x["library_id"]: x for x in r.get("items", [])}
    proto = ["kb-model", "kb-part", "kb-fault", "kb-tool", "kb-general", "kb-personal",
             "kb-grid-manual", "kb-missile-spec", "kb-aircraft", "kb-direct-engine"]
    check("原型 10 个业务库全部存在", all(k in libs for k in proto),
          f"缺 {[k for k in proto if k not in libs]}")
    check("库的应用领域非空（图谱领域过滤可用）",
          all((libs[k].get("domain") or "") for k in proto if k in libs))
    check("库带统一分类标签", all(libs[k].get("facet_tags") for k in proto if k in libs))
    check("直读库不产生向量", libs.get("kb-direct-engine", {}).get("mode") == "direct"
          and libs.get("kb-direct-engine", {}).get("vectors") == 0)

    # ── 5 图谱查询返回可高亮的 id ────────────────────────────────
    s, r = call("POST", "/graph/query", {"query": "水密", "top_k": 5})
    paths = r.get("paths", [])
    check("图谱查询有命中", s == 200 and len(paths) > 0, f"{len(paths)} 个实体")
    check("命中带 node_id（前端高亮用）", all(p["node"].get("node_id") for p in paths))
    edges = [e for p in paths for e in p.get("edges", [])]
    check("命中带 edge_id + source/target（关系高亮用）",
          len(edges) > 0 and all(e.get("edge_id") and e.get("source_id") and e.get("target_id") for e in edges),
          f"{len(edges)} 条关系")
    if paths:
        nid = paths[0]["node"]["node_id"]
        s, r = call("GET", f"/graph/entities/{nid}/refs")
        check("点节点可取关系与溯源", s == 200 and "edges" in r and "entries" in r)

    # ── 6 流式入库进度 ──────────────────────────────────────────
    body = ("水密处理要求自由边必须清零，DealWatertight 公差失败后按 x5 重试。" * 300).encode("utf-8")
    b = "----wb" + uuid.uuid4().hex
    def part(n, v):
        return ("--" + b + "\r\nContent-Disposition: form-data; name=\"" + n + "\"\r\n\r\n" + v + "\r\n").encode()
    data = part("scope", "全平台") + part("chunk_size", "512")
    data += ("--" + b + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"smoke.txt\"\r\n"
             "Content-Type: text/plain\r\n\r\n").encode() + body + b"\r\n"
    data += ("--" + b + "--\r\n").encode()
    req = urllib.request.Request(BASE + "/knowledge/libraries/kb-fault/files/stream", data=data,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + b,
                                          "X-User-Id": "u-admin"})
    steps, result, times = [], None, []
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if not line:
                    continue
                d = json.loads(line)
                steps.append(d.get("step"))
                times.append(round(time.time() - t0, 2))
                if d.get("step") == "done":
                    result = d.get("result")
    except Exception as exc:
        check("流式入库请求", False, str(exc))
    check("六步进度齐全", {"uploaded", "parsed", "chunked", "vectorized", "ready", "graph"} <= set(steps),
          str(steps))
    check("向量化分多帧推送（不是只有最后一帧）", steps.count("vectorized") >= 2,
          f"{steps.count('vectorized')} 帧")
    check("进度逐帧到达（末帧晚于首帧）", len(times) >= 2 and times[-1] > times[0],
          f"{times[0]}s → {times[-1]}s")
    check("末帧带入库结果", bool(result and result.get("entry_id")), str(result)[:90])
    if result:
        check("入库后自动抽取图谱", (result.get("graph") or {}).get("nodes_added", 0) > 0,
              str(result.get("graph")))
        call("DELETE", "/knowledge/entries/" + result["entry_id"])

    # ── 清理本轮造的對象 ────────────────────────────────────────
    if made.get("kb_library"):
        call("DELETE", f"/knowledge/libraries/{made['kb_library']}")
    if made.get("memory_param"):
        call("DELETE", f"/memory/params/{made['memory_param']}")
    if made.get("tool"):
        call("DELETE", f"/tools/{made['tool']}")
    if made.get("skill"):
        call("DELETE", f"/skills/{made['skill']}")
    if made.get("agent"):
        call("DELETE", f"/agents/{made['agent']}")

    print("\n" + "=" * 60)
    print(f"结果：{len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("失败项：" + ", ".join(FAIL))
    print("=" * 60)
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
