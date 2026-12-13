"""能力注册中心回归：工具/Skill 增删改 + 智能体实时发现 + 场景知识注入。

核心验证用户要求：
  「我新增的能被发现，我删除的能感知消失，写在文件里的 Skill 能被读取」

用法：环境\\03-Python运行时\\runtime\\python.exe platform\\tools\\capability_smoke.py
"""
from __future__ import annotations

import json
import tempfile
import urllib.request
import urllib.error
from pathlib import Path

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
    # ---------- 基线 ----------
    s, base = call("GET", "/capabilities")
    check("能力发现可用", s == 200 and base.get("live") is True)
    n_tool0, n_skill0 = base["tool_total"], len(base["skills"])
    check("发现平台工具", n_tool0 > 0, f"{n_tool0} 个")
    check("发现 MCP 远程工具", base["remote_total"] > 0, f"{base['remote_total']} 个")
    check("无降级", base["degraded"] == [], str(base["degraded"]))

    # ---------- Skill 新增 → 立刻被发现 ----------
    s, r = call("POST", "/skills", {
        "name": "船舶水密处置", "domain": "ship", "trigger": "船舶,船体,水密",
        "description": "船舶船体曲面水密失败的标准处置流程",
        "content": "第一步：检查船体接缝自由边分布。第二步：公差按×5递增重试，最多8次。第三步：仍失败转人工缝合。",
        "steps": ["检查自由边", "公差递增重试", "人工缝合"],
        "tags": ["船舶", "水密"]})
    sk = r.get("skill_id")
    check("新增 Skill", s == 200 and bool(sk), str(sk))

    s, cap = call("GET", "/capabilities")
    names = [x["name"] for x in cap["skills"]]
    check("新增 Skill 立刻被发现（无需重启）", "船舶水密处置" in names, f"{len(names)} 个")
    check("Skill 计数 +1", len(cap["skills"]) == n_skill0 + 1, f"{n_skill0}→{len(cap['skills'])}")

    # ---------- Skill 正文可读取 ----------
    s, body = call("GET", f"/skills/{sk}")
    check("Skill 正文可读取", s == 200 and "公差按×5递增" in (body.get("content") or ""), f"{len(body.get('content') or '')} 字")
    check("Skill 步骤可读取", len(body.get("steps") or []) == 3, str(body.get("steps")))

    # ---------- 按问题匹配 Skill ----------
    s, cap = call("GET", "/capabilities?q=" + urllib.parse.quote("船舶船体水密自由边怎么处理"))
    ms = [x["name"] for x in cap["matched_skills"]]
    check("按问题匹配到新增 Skill", "船舶水密处置" in ms, str(ms))
    check("匹配带证据词", bool(cap["matched_skills"] and cap["matched_skills"][0].get("evidence")))

    # ---------- Skill 改 / 停用 / 删 ----------
    s, _ = call("PATCH", f"/skills/{sk}", {"description": "已修订的处置流程"})
    check("修改 Skill", s == 200)
    s, d = call("GET", f"/skills/{sk}")
    check("修改生效", d.get("description") == "已修订的处置流程")

    s, _ = call("PATCH", f"/skills/{sk}", {"enabled": False})
    s, cap = call("GET", "/capabilities")
    check("停用后默认不再发现", "船舶水密处置" not in [x["name"] for x in cap["skills"]])
    s, _ = call("PATCH", f"/skills/{sk}", {"enabled": True})

    s, _ = call("DELETE", f"/skills/{sk}")
    check("删除 Skill", s == 200)
    s, cap = call("GET", "/capabilities")
    check("删除后立刻消失（感知删除）", "船舶水密处置" not in [x["name"] for x in cap["skills"]])
    check("Skill 计数回到基线", len(cap["skills"]) == n_skill0)

    # ---------- 从磁盘 SKILL.md 导入 ----------
    tmp = Path(tempfile.mkdtemp(prefix="skillimp-"))
    sd = tmp / "ship-mesh-workflow"; sd.mkdir()
    (sd / "SKILL.md").write_text(
        "---\nname: 船舶网格全流程\ndescription: 船体数模到体网格的完整流程\nversion: 2.1.0\n---\n\n"
        "# 船舶网格全流程\n\n1. 导入船体 IGES\n2. 水密处理\n3. 面网格\n4. 体网格\n", encoding="utf-8")
    s, r = call("POST", "/skills/import", {"dir": str(tmp), "domain": "ship"})
    check("扫描目录导入 SKILL.md", s == 200 and r.get("imported") == 1, str(r.get("found")))
    s, cap = call("GET", "/capabilities")
    imp = next((x for x in cap["skills"] if x["name"] == "船舶网格全流程"), None)
    check("文件 Skill 被发现", imp is not None)
    check("文件 Skill 正文已读入", bool(imp and "导入船体 IGES" in (imp.get("content") or "")))
    check("文件 Skill 版本解析", bool(imp and imp.get("version") == "2.1.0"), str(imp and imp.get("version")))
    s, r2 = call("POST", "/skills/import", {"dir": str(tmp), "domain": "ship"})
    check("重复导入幂等（更新不新增）", r2.get("imported") == 0 and r2.get("updated") == 1,
          f"imp={r2.get('imported')} upd={r2.get('updated')}")
    if imp:
        call("DELETE", f"/skills/{imp['skill_id']}")

    # ---------- 工具增删改 ----------
    s, svc = call("GET", "/mcp/services")
    sid = next((x["service_id"] for x in svc.get("items", []) if x["status"] == "published"), None)
    if not sid:
        s, cr = call("POST", "/mcp/services", {"name": "能力测试服务", "domain": "mesh"})
        sid = cr["service_id"]
        call("POST", f"/mcp/services/{sid}/publish", {})
    s, r = call("POST", "/tools", {"tool_id": "tool.captest", "label": "能力测试工具",
                                   "domain": "mesh", "mcp_service_id": sid, "description": "验证增删改与发现"})
    check("新增工具", s == 200, str(r))
    s, cap = call("GET", "/capabilities")
    check("新增工具立刻被发现", "tool.captest" in [t["tool_id"] for t in cap["tools"]] or cap["tool_total"] == n_tool0 + 1,
          f"{n_tool0}→{cap['tool_total']}")

    s, _ = call("PATCH", "/tools/tool.captest", {"category": "测试分类", "description": "改过的描述", "tags": ["测试"]})
    check("修改工具（含分类）", s == 200)
    s, cats = call("GET", "/tools/categories")
    check("工具分类清单含新分类", "测试分类" in [c["name"] for c in cats["items"]], str([c["name"] for c in cats["items"]]))

    s, _ = call("POST", "/tools/tool.captest/enable", {"enabled": False})
    s, cap = call("GET", "/capabilities")
    check("停用工具后不再发现", "tool.captest" not in [t["tool_id"] for t in cap["tools"]])
    s, _ = call("DELETE", "/tools/tool.captest")
    check("删除工具", s == 200)
    s, cap = call("GET", "/capabilities")
    check("删除工具后计数回基线", cap["tool_total"] == n_tool0, f"{cap['tool_total']} vs {n_tool0}")

    # ---------- 权限 ----------
    s, _ = call("POST", "/skills", {"name": "越权"}, user="u-viewer")
    check("viewer 建 Skill 被拒", s >= 400, f"HTTP {s}")
    s, _ = call("DELETE", "/tools/tool.captest", user="u-viewer")
    check("viewer 删工具被拒", s >= 400, f"HTTP {s}")

    # ---------- 对话：能力发现 + 场景知识注入 ----------
    s, sess = call("POST", "/chat/sessions", {"title": "能力发现验证"})
    ssid = sess["session_id"]
    # 用导弹场景断言知识注入：库中导弹知识充足。
    # （船舶等领域当前无沉淀，注入为空是正确行为，不能用它判断功能是否可用）
    s, r = call("POST", f"/chat/sessions/{ssid}/messages", {"content": "导弹弹身水密自由边不为零怎么处理？"})
    check("对话返回成功", s == 200)
    meta = (r.get("message") or {}).get("meta") or {}
    cp = meta.get("capabilities") or {}
    check("对话携带实时能力清单", cp.get("live") is True and cp.get("tool_total", 0) > 0, str(cp.get("tool_total")))
    check("对话携带远程工具数", cp.get("remote_total", 0) > 0, str(cp.get("remote_total")))
    kg = meta.get("knowledge_groups") or {}
    check("对话按场景注入知识分组", bool(kg), str({k: len(v) for k, v in kg.items()}))
    check("场景知识含方法与参数", bool(kg.get("method")) and bool(kg.get("param")),
          f"method={len(kg.get('method', []))} param={len(kg.get('param', []))}")
    check("对话自动匹配领域 Skill", bool(cp.get("matched_skills")), str(cp.get("matched_skills")))

    # 空领域应「不注入」而非报错——验证降级正确
    s, r2 = call("POST", f"/chat/sessions/{ssid}/messages", {"content": "船舶水密怎么做？"})
    check("无沉淀领域对话仍正常返回", s == 200 and (r2.get("message") or {}).get("content"))
    check("无沉淀领域不硬造知识", not (r2["message"]["meta"].get("knowledge_groups") or {}))

    print(f"\n结果：{len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("失败项：" + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    import urllib.parse
    raise SystemExit(main())
