"""缺陷目录域数据访问：defect_type / defect_method / defect_definition / defect_group。

SQL 自 services/defect_store.py 原样搬移，语义零变化。
与 mesh_repo 的缺陷**运行时/会话**域（defect_session/round/manual_fix）分开：
本模块只管「目录定义」四张表。动态 UPDATE 的 fields 由调用方按白名单过滤。
seed 用 INSERT OR IGNORE（ignore=True），用户 CRUD 用普通 INSERT。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


def _update(table: str, key_col: str, key_val: str, fields: dict) -> None:
    if not fields:
        return
    cols = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols},updated_at=? WHERE {key_col}=?",
            (*fields.values(), now(), key_val))


# ---------------------------------------------------------------- 缺陷类型
def has_any_type() -> bool:
    return one("SELECT type_key FROM defect_type LIMIT 1") is not None


def type_key_exists(key: str) -> bool:
    return one("SELECT type_key FROM defect_type WHERE type_key=?", (key,)) is not None


def get_type_row(key: str) -> dict | None:
    return one("SELECT * FROM defect_type WHERE type_key=?", (key,))


def list_enabled_types() -> list[dict]:
    return query("SELECT * FROM defect_type WHERE enabled=1 ORDER BY sort, created_at")


def insert_type(type_key: str, category: str, name: str, model: str, ver: str, acc, f1,
                samples, impact: str, enabled: int, builtin: int, sort: int, *, ignore: bool = False) -> None:
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    execute(f"""{verb} INTO defect_type
        (type_key,category,name,model,ver,acc,f1,samples,impact,enabled,builtin,sort,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (type_key, category, name, model, ver, acc, f1, samples, impact,
             enabled, builtin, sort, now(), now()))


def update_type(key: str, fields: dict) -> None:
    _update("defect_type", "type_key", key, fields)


def delete_type_row(key: str) -> None:
    execute("DELETE FROM defect_type WHERE type_key=?", (key,))


# ---------------------------------------------------------------- 处理方法
def methods_of(type_key: str) -> list[dict]:
    return query("SELECT * FROM defect_method WHERE type_key=? ORDER BY sort, id", (type_key,))


def insert_method(type_key: str, method_key: str, name: str, is_default: int,
                  description: str, sort: int, *, ignore: bool = False) -> None:
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    execute(f"""{verb} INTO defect_method (type_key,method_key,name,is_default,description,sort)
        VALUES(?,?,?,?,?,?)""", (type_key, method_key, name, is_default, description, sort))


def delete_methods_of(type_key: str) -> None:
    execute("DELETE FROM defect_method WHERE type_key=?", (type_key,))


# ---------------------------------------------------------------- 定义层
def def_key_exists(key: str) -> bool:
    return one("SELECT def_key FROM defect_definition WHERE def_key=?", (key,)) is not None


def get_definition_row(key: str) -> dict | None:
    return one("SELECT * FROM defect_definition WHERE def_key=?", (key,))


def list_enabled_definitions() -> list[dict]:
    return query("SELECT * FROM defect_definition WHERE enabled=1 ORDER BY sort, created_at")


def insert_definition(def_key: str, group_code: str, name: str, definition: str, criteria: str,
                      cause: str, impact: str, family: str, tools_text: str, maps_to: str,
                      enabled: int, builtin: int, sort: int, *, ignore: bool = False) -> None:
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    execute(f"""{verb} INTO defect_definition
        (def_key,group_code,name,definition,criteria,cause,impact,family,tools_text,maps_to,enabled,builtin,sort,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (def_key, group_code, name, definition, criteria, cause, impact, family,
             tools_text, maps_to, enabled, builtin, sort, now(), now()))


def update_definition(key: str, fields: dict) -> None:
    _update("defect_definition", "def_key", key, fields)


def delete_definition_row(key: str) -> None:
    execute("DELETE FROM defect_definition WHERE def_key=?", (key,))


def count_definitions_of_group(group_code: str) -> int:
    return (one("SELECT COUNT(*) as c FROM defect_definition WHERE group_code=?", (group_code,)) or {"c": 0})["c"]


# ---------------------------------------------------------------- 分类（defect_group）
def has_any_group() -> bool:
    return one("SELECT code FROM defect_group LIMIT 1") is not None


def group_code_exists(code: str) -> bool:
    return one("SELECT code FROM defect_group WHERE code=?", (code,)) is not None


def get_group_row(code: str) -> dict | None:
    return one("SELECT * FROM defect_group WHERE code=?", (code,))


def list_groups() -> list[dict]:
    return query("SELECT * FROM defect_group ORDER BY sort, created_at")


def insert_group(code: str, name: str, kind: str, color: str, sort: int, builtin: int, *, ignore: bool = False) -> None:
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    execute(f"""{verb} INTO defect_group (code,name,kind,color,sort,builtin,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?)""", (code, name, kind, color, sort, builtin, now(), now()))


def update_group(code: str, fields: dict) -> None:
    _update("defect_group", "code", code, fields)


def delete_group_row(code: str) -> None:
    execute("DELETE FROM defect_group WHERE code=?", (code,))
