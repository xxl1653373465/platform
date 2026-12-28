"""大模型配置域数据访问：llm_provider / llm_model。

SQL 自 services/llm_config.py 原样搬移，语义零变化。
httpx 裸调、鉴权头构造、embedding/rerank、脱敏与校验留在服务层。
delete_model 的跨表引用检查（knowledge_library / agent_def）作为删除守卫归此。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- llm_provider
def has_any_provider() -> bool:
    return one("SELECT provider_id FROM llm_provider LIMIT 1") is not None


def get_provider_row(pid: str) -> dict | None:
    return one("SELECT * FROM llm_provider WHERE provider_id=?", (pid,))


def provider_exists(pid: str) -> bool:
    return one("SELECT provider_id FROM llm_provider WHERE provider_id=?", (pid,)) is not None


def list_provider_rows() -> list[dict]:
    return query("SELECT * FROM llm_provider ORDER BY is_default DESC, created_at")


def seed_provider(pid: str, name: str, base_url: str, api_key: str, api: str) -> None:
    """ensure_seed 专用：enabled=1 / is_default=1，无 headers_json 列。"""
    execute("""INSERT INTO llm_provider(provider_id,name,base_url,api_key,api,enabled,is_default,created_at,updated_at)
               VALUES(?,?,?,?,?,1,1,?,?)""",
            (pid, name, base_url, api_key, api, now(), now()))


def insert_provider(pid: str, name: str, base_url: str, api_key: str, api: str,
                    headers_json: str, enabled: int) -> None:
    execute("""INSERT INTO llm_provider(provider_id,name,base_url,api_key,api,headers_json,enabled,is_default,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,0,?,?)""",
            (pid, name, base_url, api_key, api, headers_json, enabled, now(), now()))


def update_provider(pid: str, name: str, base_url: str, api_key: str, api: str,
                    headers_json: str, enabled: int) -> None:
    execute("""UPDATE llm_provider SET name=?,base_url=?,api_key=?,api=?,headers_json=?,
               enabled=?,updated_at=? WHERE provider_id=?""",
            (name, base_url, api_key, api, headers_json, enabled, now(), pid))


def clear_default_provider() -> None:
    execute("UPDATE llm_provider SET is_default=0")


def set_default_provider(pid: str) -> None:
    execute("UPDATE llm_provider SET is_default=1 WHERE provider_id=?", (pid,))


def delete_provider_row(pid: str) -> None:
    execute("DELETE FROM llm_provider WHERE provider_id=?", (pid,))


def provider_has_models(pid: str) -> bool:
    return one("SELECT model_id FROM llm_model WHERE provider_id=? LIMIT 1", (pid,)) is not None


# ---------------------------------------------------------------- llm_model
def seed_model(mid: str, pid: str, api_model: str, label: str, kind: str) -> None:
    """ensure_seed 专用：enabled=1 / is_default=1。"""
    execute("""INSERT INTO llm_model(model_id,provider_id,api_model,label,kind,enabled,is_default,created_at,updated_at)
               VALUES(?,?,?,?,?,1,1,?,?)""",
            (mid, pid, api_model, label, kind, now(), now()))


def get_model_row(mid: str) -> dict | None:
    return one("SELECT * FROM llm_model WHERE model_id=?", (mid,))


def model_exists(mid: str) -> dict | None:
    """轻量存在性检查（agent_registry 绑定模型校验用）。"""
    return one("SELECT model_id FROM llm_model WHERE model_id=?", (mid,))


def model_kind(mid: str) -> str | None:
    row = one("SELECT kind FROM llm_model WHERE model_id=?", (mid,))
    return row["kind"] if row else None


def resolve_by_id(mid: str) -> dict | None:
    return one("""SELECT m.*, p.base_url, p.api_key, p.api, p.headers_json, p.enabled AS p_enabled
                 FROM llm_model m JOIN llm_provider p ON p.provider_id=m.provider_id
                 WHERE m.model_id=?""", (mid,))


def resolve_default(kind: str) -> dict | None:
    return one("""SELECT m.*, p.base_url, p.api_key, p.api, p.headers_json, p.enabled AS p_enabled
                 FROM llm_model m JOIN llm_provider p ON p.provider_id=m.provider_id
                 WHERE m.kind=? AND m.enabled=1 AND p.enabled=1
                 ORDER BY m.is_default DESC, m.created_at LIMIT 1""", (kind,))


def list_model_rows(kind: str | None = None, enabled_only: bool = True) -> list[dict]:
    sql = """SELECT m.*, p.name AS provider_name, p.enabled AS p_enabled
             FROM llm_model m JOIN llm_provider p ON p.provider_id=m.provider_id"""
    args: list = []
    conds = []
    if kind:
        conds.append("m.kind=?"); args.append(kind)
    if enabled_only:
        conds.append("m.enabled=1 AND p.enabled=1")
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY m.kind, m.is_default DESC, m.created_at"
    return query(sql, args)


def insert_model(mid: str, pid: str, api_model: str, label: str, kind: str,
                 dimension: int, context_window: int, enabled: int) -> None:
    execute("""INSERT INTO llm_model(model_id,provider_id,api_model,label,kind,dimension,context_window,enabled,is_default,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?, ?,0,?,?)""",
            (mid, pid, api_model, label, kind, dimension, context_window, enabled, now(), now()))


def update_model(mid: str, pid: str, api_model: str, label: str, kind: str,
                 dimension: int, context_window: int, enabled: int) -> None:
    execute("""UPDATE llm_model SET provider_id=?,api_model=?,label=?,kind=?,dimension=?,
               context_window=?,enabled=?,updated_at=? WHERE model_id=?""",
            (pid, api_model, label, kind, dimension, context_window, enabled, now(), mid))


def clear_default_model(kind: str) -> None:
    execute("UPDATE llm_model SET is_default=0 WHERE kind=?", (kind,))


def set_default_model(mid: str) -> None:
    execute("UPDATE llm_model SET is_default=1 WHERE model_id=?", (mid,))


def set_dimension(mid: str, dim: int) -> None:
    execute("UPDATE llm_model SET dimension=?,updated_at=? WHERE model_id=?", (dim, now(), mid))


def delete_model_row(mid: str) -> None:
    execute("DELETE FROM llm_model WHERE model_id=?", (mid,))


# ---------------------------------------------------------------- 删除守卫（跨表引用检查）
def model_used_by_library_embed(mid: str) -> dict | None:
    return one("SELECT library_id FROM knowledge_library WHERE embed_model=? LIMIT 1", (mid,))


def model_used_by_library_rerank(mid: str) -> dict | None:
    return one("SELECT library_id FROM knowledge_library WHERE rerank_model=? LIMIT 1", (mid,))


def model_used_by_agent(mid: str) -> dict | None:
    return one("SELECT agent_id FROM agent_def WHERE model_id=? LIMIT 1", (mid,))


def model_used_by_mm_kb(mid: str) -> dict | None:
    return one("SELECT item_id FROM kb_image_item WHERE embed_model=? LIMIT 1", (mid,))
