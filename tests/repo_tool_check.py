"""tools 域 repo 下沉离线回归（临时库隔离，不发 HTTP、不依赖 GridStar/MCP）。

覆盖：tool CRUD/分类聚合、mcp_service 草稿发布、mcp_client 注册测试停用、
skill 导入幂等、日志限流、分层约束。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\repo_tool_check.py
"""
import json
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


def must(row):
    """回归口径：行必须存在，缺失即显式失败（与原 TypeError 崩溃等价，信息更可读）。"""
    assert row is not None, "预期行不存在"
    return row


def main():
    tmp = Path(tempfile.mkdtemp(prefix="tool_check_"))
    c = sqlite3.connect(str(tmp / "tool.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    run_migrations(c)
    db._conn = c

    from app.repo import tool_repo as repo

    # ---- T1 tool CRUD / 聚合 ----
    repo.insert_service("svc-1", "网格 MCP", "http://127.0.0.1:5656", "mesh", "1.0.0")
    repo.publish_service("svc-1")
    repo.insert_tool("tool.a", "工具A", "mesh", "svc-1", "描述", "{}")
    repo.insert_tool("tool.b", "工具B", "defect", "svc-1", "描述", "{}")
    rec("T1: 列表按域过滤", [t["tool_id"] for t in repo.list_tools("mesh")] == ["tool.a"])
    rec("T1: 全量排序", len(repo.list_tools()) == 2)
    repo.set_tool_enabled("tool.a", 0)
    rec("T1: 停用", must(repo.get_tool("tool.a"))["enabled"] == 0)
    repo.update_tool("tool.a", {"label": "新名", "category": "网格生成",
                                "tags": json.dumps(["t1"], ensure_ascii=False)})
    t = repo.get_tool("tool.a")
    assert t is not None
    rec("T1: 白名单更新+时间戳", t["label"] == "新名" and t["category"] == "网格生成" and t["updated_at"])
    cats = {r["name"]: r["count"] for r in repo.tool_categories()}
    rec("T1: 分类聚合（空分类回落 domain）", cats.get("网格生成") == 1 and cats.get("defect") == 1, f"实际 {cats}")
    rec("T1: 按服务计数", repo.count_tools_by_service()[0]["n"] == 2)
    rec("T1: 服务挂工具", repo.tool_of_service("svc-1") is not None)
    repo.delete_tool("tool.b")
    rec("T1: 删除", repo.tool_exists("tool.b") is None)

    # ---- T2 mcp_service ----
    repo.insert_service("svc-2", "草稿服务", "", "mesh", "1.0.0")
    rec("T2: 初始 draft", must(repo.get_mcp_service("svc-2"))["status"] == "draft")
    repo.update_service("svc-2", {"name": "改名", "endpoint": "http://x"})
    rec("T2: 编辑", must(repo.get_mcp_service("svc-2"))["name"] == "改名")
    repo.publish_service("svc-2")
    rec("T2: 发布", must(repo.get_mcp_service("svc-2"))["status"] == "published")
    repo.delete_service("svc-2")
    rec("T2: 删除", repo.service_exists("svc-2") is None)
    rec("T2: 列表", len(repo.list_services()) == 1)

    # ---- T3 mcp_client ----
    db.execute("INSERT INTO mcp_client(client_id,name,endpoint,transport,auth,token,status,created_at) "
               "VALUES('mc-1','客户端','http://127.0.0.1:9000','sse','none','','draft','2026-01-01')")
    repo.update_client_register("mc-1", "描述", 1)
    rec("T3: 注册回填", must(repo.get_client("mc-1"))["enabled"] == 1)
    repo.update_client_test("mc-1", "online", 3, '[{"name":"x"}]', "")
    cl = repo.get_client("mc-1")
    assert cl is not None
    rec("T3: 测试结果", cl["status"] == "online" and cl["tools_count"] == 3)
    repo.update_client("mc-1", {"name": "新名", "enabled": 0})
    rec("T3: 编辑", must(repo.get_client("mc-1"))["name"] == "新名" and must(repo.get_client("mc-1"))["enabled"] == 0)
    repo.set_client_disabled_tools("mc-1", '["x"]')
    rec("T3: 停用名单", must(repo.get_client("mc-1"))["disabled_tools_json"] == '["x"]')
    repo.stop_client("mc-1")
    rec("T3: 停止", must(repo.get_client("mc-1"))["status"] == "stopped")
    rec("T3: 列表", len(repo.list_clients()) == 1)
    repo.delete_client("mc-1")
    rec("T3: 删除", repo.client_exists("mc-1") is None)

    # ---- T4 skill 导入幂等 ----
    repo.insert_skill("sk-1", "技能", "mesh", "触发", "描述", "正文", "[]", "manual", "", 1, "1.0.0", "[]")
    rec("T4: 新建", repo.skill_exists("sk-1") is not None)
    repo.update_skill("sk-1", {"name": "改名", "enabled": 0})
    rec("T4: 编辑", must(repo.get_skill_meta("sk-1"))["name"] == "改名")
    db.execute("UPDATE skill SET source_path='E:/x/SKILL.md' WHERE skill_id='sk-1'")
    exist = repo.skill_by_source_path("E:/x/SKILL.md")
    rec("T4: 按路径查重", exist and exist["skill_id"] == "sk-1")
    repo.update_skill_import("sk-1", "导入名", "新描述", "新正文", "mesh", "2.0.0", "[]", "[]")
    rec("T4: 导入更新", must(repo.get_skill_meta("sk-1"))["name"] == "导入名")
    rec("T4: source_path 读取", must(repo.get_skill_source_path("sk-1"))["source_path"] == "E:/x/SKILL.md")
    repo.delete_skill("sk-1")
    rec("T4: 删除", repo.skill_exists("sk-1") is None)

    # ---- T5 日志 ----
    for i in range(5):
        db.execute("INSERT INTO mcp_log(ts,level,message) VALUES('2026-01-01','info',?)", (f"m{i}",))
    rec("T5: 限流倒序", [r["message"] for r in repo.list_logs(3)] == ["m4", "m3", "m2"])

    # ---- T6 分层约束 ----
    src = (ROOT / "backend/app/api/tools.py").read_text(encoding="utf-8")
    rec("T6: API 无直写 SQL", "SELECT " not in src and "INSERT " not in src
        and "UPDATE " not in src and "DELETE FROM" not in src)

    c.close()
    db._conn = None
    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("tools 域回归全部通过（临时库已隔离，生产库未触碰）")


if __name__ == "__main__":
    main()
