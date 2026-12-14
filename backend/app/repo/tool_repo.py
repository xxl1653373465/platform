"""工具/MCP/Skill 域数据访问：tool / service / mcp_client / mcp_service / mcp_log / skill。

SQL 自 api/tools.py 原样搬移，语义零变化。
动态 UPDATE 的 ``fields`` 必须由调用方按白名单过滤（列名拼进 SQL，值走参数绑定）。
v3.32 起 services/capability.py（能力发现）、services_mgr.py（service 表）、
mcp_bridge.py（客户端注册/日志）的私有 SQL 亦收口于此。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


def _update(table: str, key_col: str, key_val: str, fields: dict, stamp: bool = True) -> None:
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    args = list(fields.values())
    if stamp:
        cols += ",updated_at=?"
        args.append(now())
    execute(f"UPDATE {table} SET {cols} WHERE {key_col}=?", (*args, key_val))


# ---------------------------------------------------------------- tool

def list_tools(domain: str = "") -> list[dict]:
    sql = "SELECT * FROM tool"
    args: list = []
    if domain:
        sql += " WHERE domain=?"
        args.append(domain)
    sql += " ORDER BY domain, tool_id"
    return query(sql, args)


def get_tool(tool_id: str) -> dict | None:
    return one("SELECT * FROM tool WHERE tool_id=?", (tool_id,))


def tool_exists(tool_id: str) -> dict | None:
    return one("SELECT tool_id FROM tool WHERE tool_id=?", (tool_id,))


def set_tool_enabled(tool_id: str, enabled: int) -> None:
    execute("UPDATE tool SET enabled=? WHERE tool_id=?", (enabled, tool_id))


def insert_tool(tid: str, label: str, domain: str, service_id: str,
                description: str, schema_json: str, gs_function: str = "") -> None:
    execute("""INSERT INTO tool(tool_id,label,domain,mcp_service_id,enabled,description,schema_json,gs_function,created_at)
               VALUES(?,?,?,?,1,?,?,?,?)""",
            (tid, label, domain, service_id, description, schema_json, gs_function or None, now()))


def update_tool(tool_id: str, fields: dict) -> None:
    _update("tool", "tool_id", tool_id, fields)


def delete_tool(tool_id: str) -> None:
    execute("DELETE FROM tool WHERE tool_id=?", (tool_id,))


def tool_categories() -> list[dict]:
    return query("""SELECT COALESCE(NULLIF(category,''), domain, '未分类') AS name,
                           COUNT(*) AS count FROM tool GROUP BY name ORDER BY count DESC""")


def count_tools_by_service() -> list[dict]:
    return query("SELECT mcp_service_id, COUNT(*) n FROM tool GROUP BY mcp_service_id")


def tool_of_service(sid: str) -> dict | None:
    return one("SELECT tool_id FROM tool WHERE mcp_service_id=? LIMIT 1", (sid,))


# ---------------------------------------------------------------- service（GridStar 连接态）

def get_service(service_id: str) -> dict | None:
    return one("SELECT * FROM service WHERE service_id=?", (service_id,))


# ---------------------------------------------------------------- mcp_client

def list_clients() -> list[dict]:
    return query("SELECT * FROM mcp_client ORDER BY created_at DESC")


def get_client(cid: str) -> dict | None:
    return one("SELECT * FROM mcp_client WHERE client_id=?", (cid,))


def client_exists(cid: str) -> dict | None:
    return one("SELECT client_id FROM mcp_client WHERE client_id=?", (cid,))


def update_client_register(cid: str, description: str, enabled: int) -> None:
    execute("UPDATE mcp_client SET description=?, enabled=?, updated_at=? WHERE client_id=?",
            (description, enabled, now(), cid))


def update_client_test(cid: str, status: str, tools_count: int,
                       discovered_json: str, last_error: str) -> None:
    execute("UPDATE mcp_client SET status=?, tools_count=?, discovered_tools_json=?, last_error=? WHERE client_id=?",
            (status, tools_count, discovered_json, last_error, cid))


def stop_client(cid: str) -> None:
    execute("UPDATE mcp_client SET status='stopped' WHERE client_id=?", (cid,))


def update_client(cid: str, fields: dict) -> None:
    _update("mcp_client", "client_id", cid, fields)


def set_client_disabled_tools(cid: str, disabled_json: str) -> None:
    execute("UPDATE mcp_client SET disabled_tools_json=?, updated_at=? WHERE client_id=?",
            (disabled_json, now(), cid))


def delete_client(cid: str) -> None:
    execute("DELETE FROM mcp_client WHERE client_id=?", (cid,))


# ---------------------------------------------------------------- mcp_service

def insert_service(sid: str, name: str, endpoint: str, domain: str, version: str,
                   protocol: str = "mcp") -> None:
    execute("INSERT INTO mcp_service(service_id,name,endpoint,domain,version,protocol,status,created_at) VALUES(?,?,?,?,?,?,'draft',?)",
            (sid, name, endpoint, domain, version, protocol or "mcp", now()))


def list_services() -> list[dict]:
    return query("SELECT * FROM mcp_service ORDER BY created_at DESC")


def service_exists(sid: str) -> dict | None:
    return one("SELECT service_id FROM mcp_service WHERE service_id=?", (sid,))


def get_mcp_service(sid: str | None) -> dict | None:
    return one("SELECT * FROM mcp_service WHERE service_id=?", (sid,))


def update_service(sid: str, fields: dict) -> None:
    _update("mcp_service", "service_id", sid, fields, stamp=False)


def delete_service(sid: str) -> None:
    execute("DELETE FROM mcp_service WHERE service_id=?", (sid,))


def publish_service(sid: str) -> None:
    execute("UPDATE mcp_service SET status='published' WHERE service_id=?", (sid,))


# ---------------------------------------------------------------- mcp_log

def list_logs(limit: int = 80) -> list[dict]:
    return query("SELECT * FROM mcp_log ORDER BY id DESC LIMIT ?", (limit,))


# ---------------------------------------------------------------- skill

def skill_exists(sid: str) -> dict | None:
    return one("SELECT skill_id FROM skill WHERE skill_id=?", (sid,))


def insert_skill(sid: str, name: str, domain: str, trigger: str, description: str,
                 content: str, steps_json: str, source: str, source_path: str,
                 enabled: int, version: str, tags_json: str) -> None:
    execute("""INSERT INTO skill(skill_id,name,domain,trigger,description,created_at,
                                 content,steps_json,source,source_path,enabled,version,tags,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, name, domain, trigger, description, now(), content, steps_json,
             source, source_path, enabled, version, tags_json, now()))


def update_skill(skill_id: str, fields: dict) -> None:
    _update("skill", "skill_id", skill_id, fields)


def delete_skill(skill_id: str) -> None:
    execute("DELETE FROM skill WHERE skill_id=?", (skill_id,))


def skill_by_source_path(path_str: str) -> dict | None:
    return one("SELECT skill_id FROM skill WHERE source_path=?", (path_str,))


def update_skill_import(skill_id: str, name: str, description: str, content: str,
                        domain: str, version: str, tags_json: str, steps_json: str) -> None:
    execute("""UPDATE skill SET name=?,description=?,content=?,source='file',
               domain=?,version=?,tags=?,steps_json=?,updated_at=? WHERE skill_id=?""",
            (name, description, content, domain, version, tags_json, steps_json, now(), skill_id))


def get_skill_meta(skill_id: str) -> dict | None:
    return one("SELECT skill_id,name,source_path FROM skill WHERE skill_id=?", (skill_id,))


def get_skill_source_path(skill_id: str) -> dict | None:
    return one("SELECT source_path FROM skill WHERE skill_id=?", (skill_id,))


def skill_ids_by_name(like: str, limit: int = 3) -> list[dict]:
    """agent_registry 种子：按名称解析 Skill 挂载（enabled 为 NULL 或 1 才算可用）。"""
    return query("SELECT skill_id FROM skill WHERE name LIKE ? AND "
                 "(enabled IS NULL OR enabled=1) LIMIT ?", (like, limit))


# ------------------------------------------------ v3.32：services/capability.py 能力发现侧收口
# SQL 自 services/capability.py 原样搬移，语义零变化（JSON 解析/装饰仍留服务层）。

def discover_tools(domain: str = "", category: str = "", only_enabled: bool = True) -> list[dict]:
    sql = "SELECT * FROM tool"
    conds, args = [], []
    if only_enabled:
        conds.append("enabled=1")
    if domain:
        conds.append("domain=?"); args.append(domain)
    if category:
        conds.append("category=?"); args.append(category)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY domain, tool_id"
    return query(sql, args)


def discover_skills(domain: str = "", only_enabled: bool = True) -> list[dict]:
    sql = "SELECT * FROM skill"
    conds, args = [], []
    if only_enabled:
        conds.append("(enabled IS NULL OR enabled=1)")
    if domain:
        conds.append("domain=?"); args.append(domain)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY created_at DESC"
    return query(sql, args)


def get_skill(skill_id: str) -> dict | None:
    return one("SELECT * FROM skill WHERE skill_id=?", (skill_id,))


def get_skill_by_name(name: str) -> dict | None:
    return one("SELECT * FROM skill WHERE LOWER(name)=LOWER(?) LIMIT 1", (name,))


def get_skill_steps(skill_id: str) -> dict | None:
    return one("SELECT steps_json FROM skill WHERE skill_id=?", (skill_id,))


# ------------------------------------------------ v3.32：services_mgr / mcp_bridge 收口
# 注意：service（本地服务注册表，无 updated_at 列）与 mcp_service（MCP 服务市场）是两张表，
# 上方 update_service / list_services 等作用于 mcp_service；本段作用于 service。

def update_local_service(sid: str, fields: dict) -> None:
    """service 表无 updated_at 列，不打时间戳（services_mgr._set 原口径）。"""
    _update("service", "service_id", sid, fields, stamp=False)


def list_local_services() -> list[dict]:
    return query("SELECT * FROM service ORDER BY CASE service_id WHEN 'geom' THEN 1 WHEN 'gridstar' THEN 2 ELSE 3 END")


def mark_gridstar_connected() -> None:
    execute("UPDATE service SET status='connected', last_check_at=?, error='' WHERE service_id='gridstar'", (now(),))


def insert_client(cid: str, name: str, endpoint: str, transport: str, auth: str, token: str,
                  status: str, discovered_json: str, error: str, tools_count: int) -> None:
    execute("""INSERT INTO mcp_client(client_id,name,endpoint,transport,auth,token,status,
               discovered_tools_json,created_at,last_error,tools_count) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, name, endpoint, transport, auth, token, status, discovered_json, now(), error, tools_count))


def insert_log(level: str, message: str) -> None:
    execute("INSERT INTO mcp_log(ts,level,message) VALUES(?,?,?)", (now(), level, message))
