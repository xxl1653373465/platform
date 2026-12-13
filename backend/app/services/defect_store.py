"""02A 缺陷目录 · 数据库 CRUD 服务（v3.25）。

将原来硬编码在 defect_catalog.py / defect_definitions.py 的数据迁移到 SQLite，
支持界面增删改查。首次启动时自动 seed（从 Python 常量导入），之后以 DB 为准。

读取优先级：DB 有数据 → 用 DB；DB 空 → fallback 到 Python 常量（兼容未迁移场景）。
SQL 已下沉 repo/defect_catalog_repo（目录域单一落点）；本层只留业务编排：
fallback、输出格式化、存在性/内置校验、事务边界。
"""
from __future__ import annotations
from ..core.db import uid, transaction
from ..repo import defect_catalog_repo as repo
# v3.48：分类 taxonomy 单一权威源在 defect_catalog，本模块导入派生（不再各写一份）。
from .defect_catalog import CATEGORY_NAMES, GROUPS


def _must(row):
    """刚插入/更新的行必存在；缺失即断言失败（与原返回 None 后调用方崩溃等价）。"""
    assert row is not None, "预期行不存在"
    return row


# ==================== Seed（首次迁移） ====================

def seed_if_empty() -> None:
    """如果 defect_type 表为空，从 Python 常量导入初始数据。幂等。"""
    if repo.has_any_type():
        # 即使 type 已有数据，也确保 group 表有初始数据
        _seed_groups()
        return
    from . import defect_catalog as dc
    from . import defect_definitions as dd

    with transaction():
        _seed_groups()
        for i, t in enumerate(dc.TYPES):
            repo.insert_type(t["key"], t.get("category", "A"), t["name"], t["model"],
                             t["ver"], t["acc"], t["f1"], t["samples"], t["impact"],
                             1, 1, i, ignore=True)
            for j, m in enumerate(t["methods"]):
                repo.insert_method(t["key"], m[0], m[1], 1 if m[2] else 0, m[3], j, ignore=True)

        for i, row in enumerate(dd._ROWS):
            key, grp, name, definition, criteria, cause, impact, family, tools, maps = row
            repo.insert_definition(key, grp, name, definition, criteria, cause, impact,
                                   family, tools, maps, 1, 1, i, ignore=True)


# v3.48：由 defect_catalog.GROUPS 单一权威源派生（code, name, kind, color, sort）。
_DEFAULT_GROUPS = [(g["code"], g["name"], g["kind"], g["color"], g["sort"]) for g in GROUPS]


def _seed_groups() -> None:
    if repo.has_any_group():
        return
    for code, name, kind, color, sort in _DEFAULT_GROUPS:
        repo.insert_group(code, name, kind, color, sort, 1, ignore=True)


# ==================== 读取（供 catalog / definitions 接口） ====================

def list_types() -> list[dict]:
    """从 DB 读取缺陷类型 + 方法，输出与 defect_catalog.catalog() 同格式。"""
    types = repo.list_enabled_types()
    if not types:
        # fallback：DB 空时用 Python 常量
        from . import defect_catalog as dc
        return dc.catalog()
    out = []
    for t in types:
        methods = repo.methods_of(t["type_key"])
        out.append({
            "key": t["type_key"],
            "category": t["category"],
            "category_name": CATEGORY_NAMES.get(t["category"], ""),
            "name": t["name"],
            "model": t["model"] or "",
            "ver": t["ver"] or "v1.0",
            "acc": t["acc"] or 0,
            "f1": t["f1"] or 0,
            "samples": t["samples"] or 0,
            "impact": t["impact"] or "",
            "enabled": t["enabled"],
            "builtin": t["builtin"],
            "methods": [{"key": m["method_key"], "name": m["name"],
                         "default": bool(m["is_default"]), "desc": m["description"] or ""}
                        for m in methods],
            "defaults": [m["name"] for m in methods if m["is_default"]],
        })
    return out


def list_definitions() -> list[dict]:
    """从 DB 读取定义层，输出与 defect_definitions.items() 同格式。"""
    defs = repo.list_enabled_definitions()
    if not defs:
        from . import defect_definitions as dd
        return dd.items()
    types_map = {t["key"]: t for t in list_types()}
    out = []
    for d in defs:
        grp = d["group_code"]
        kind = "feature" if grp in ("D", "E") else "defect"
        t = types_map.get(d["maps_to"]) if d["maps_to"] else None
        out.append({
            "key": d["def_key"],
            "group": grp,
            "group_name": CATEGORY_NAMES.get(grp, grp),
            "kind": kind,
            "name": d["name"],
            "definition": d["definition"] or "",
            "criteria": d["criteria"] or "",
            "cause": d["cause"] or "",
            "impact": d["impact"] or "",
            "family": d["family"] or "",
            "tools": [x.strip() for x in (d["tools_text"] or "").replace("；", ";").split(";") if x.strip()],
            "tools_text": d["tools_text"] or "",
            "maps_to": d["maps_to"] or "",
            "covered": bool(t),
            "platform_type": t["name"] if t else "",
            "platform_model": t["model"] if t else "",
            "methods": t["methods"] if t else [],
            "enabled": d["enabled"],
            "builtin": d["builtin"],
        })
    return out


def definitions_summary() -> dict:
    its = list_definitions()
    groups_order = ["A", "B", "C", "D", "E"]
    return {
        "total": len(its),
        "covered": sum(1 for x in its if x["covered"]),
        "pending": sum(1 for x in its if not x["covered"]),
        "defects": sum(1 for x in its if x["kind"] == "defect"),
        "features": sum(1 for x in its if x["kind"] == "feature"),
        "families": len({x["family"] for x in its if x["family"]}),
        "groups": [{"code": g, "name": CATEGORY_NAMES.get(g, g),
                    "kind": "feature" if g in ("D", "E") else "defect",
                    "count": sum(1 for x in its if x["group"] == g),
                    "covered": sum(1 for x in its if x["group"] == g and x["covered"])}
                   for g in groups_order],
    }


# ==================== CRUD：缺陷类型 ====================

def create_type(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("类型名称不能为空")
    key = data.get("key") or uid("dt-")
    if repo.type_key_exists(key):
        raise ValueError(f"类型 key '{key}' 已存在")
    methods = data.get("methods") or []
    for m in methods:
        if not isinstance(m, dict) or not (m.get("name") or "").strip():
            raise ValueError("处理方法名称不能为空")
    with transaction():
        repo.insert_type(key, data.get("category", "A"), name, data.get("model", ""),
                         data.get("ver", "v1.0"), data.get("acc", 0), data.get("f1", 0),
                         data.get("samples", 0), data.get("impact", ""),
                         1 if data.get("enabled", True) else 0, 0, data.get("sort", 99))
        # 同时创建方法
        for i, m in enumerate(methods):
            repo.insert_method(key, m.get("key", uid("m-")), m["name"].strip(),
                               1 if m.get("default") else 0, m.get("desc", ""), i)
    return _must(get_type(key))


def get_type(key: str) -> dict | None:
    t = repo.get_type_row(key)
    if not t:
        return None
    methods = repo.methods_of(key)
    return {**t, "methods": methods}


def update_type(key: str, data: dict) -> dict:
    t = repo.get_type_row(key)
    if not t:
        raise ValueError(f"类型 '{key}' 不存在")
    fields: dict = {}
    for col in ("category", "name", "model", "ver", "acc", "f1", "samples", "impact", "sort"):
        if col in data:
            fields[col] = data[col]
    if "enabled" in data:
        fields["enabled"] = 1 if data["enabled"] else 0
    if "methods" in data:
        for m in data["methods"] or []:
            if not isinstance(m, dict) or not (m.get("name") or "").strip():
                raise ValueError("处理方法名称不能为空")
    with transaction():
        repo.update_type(key, fields)
        # 如果传了 methods，整体替换
        if "methods" in data:
            repo.delete_methods_of(key)
            for i, m in enumerate(data["methods"] or []):
                repo.insert_method(key, m.get("key", uid("m-")), m["name"].strip(),
                                   1 if m.get("default") else 0, m.get("desc", ""), i)
    return _must(get_type(key))


def delete_type(key: str) -> None:
    t = repo.get_type_row(key)
    if not t:
        raise ValueError(f"类型 '{key}' 不存在")
    if t["builtin"]:
        raise ValueError("内置类型不可删除，可停用")
    with transaction():
        repo.delete_methods_of(key)
        repo.delete_type_row(key)


# ==================== CRUD：定义层 ====================

def create_definition(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("定义名称不能为空")
    key = data.get("key") or uid("dd-")
    if repo.def_key_exists(key):
        raise ValueError(f"定义 key '{key}' 已存在")
    repo.insert_definition(key, data.get("group", "A"), name, data.get("definition", ""),
                           data.get("criteria", ""), data.get("cause", ""), data.get("impact", ""),
                           data.get("family", ""), data.get("tools_text", ""), data.get("maps_to", ""),
                           1 if data.get("enabled", True) else 0, 0, data.get("sort", 99))
    return _must(get_definition(key))


def get_definition(key: str) -> dict | None:
    return repo.get_definition_row(key)


def update_definition(key: str, data: dict) -> dict:
    d = repo.get_definition_row(key)
    if not d:
        raise ValueError(f"定义 '{key}' 不存在")
    col_map = {"group": "group_code", "name": "name", "definition": "definition",
               "criteria": "criteria", "cause": "cause", "impact": "impact",
               "family": "family", "tools_text": "tools_text", "maps_to": "maps_to", "sort": "sort"}
    fields: dict = {}
    for api_col, db_col in col_map.items():
        if api_col in data:
            fields[db_col] = data[api_col]
    if "enabled" in data:
        fields["enabled"] = 1 if data["enabled"] else 0
    repo.update_definition(key, fields)
    return _must(get_definition(key))


def delete_definition(key: str) -> None:
    d = repo.get_definition_row(key)
    if not d:
        raise ValueError(f"定义 '{key}' 不存在")
    if d["builtin"]:
        raise ValueError("内置定义不可删除，可停用")
    repo.delete_definition_row(key)


# ==================== CRUD：分类（defect_group） ====================

def list_groups() -> list[dict]:
    """返回所有分类（含自定义），按 sort 排序。"""
    rows = repo.list_groups()
    if not rows:
        # fallback
        return [{"code": c, "name": n, "kind": k, "color": cl, "sort": s, "builtin": 1}
                for c, n, k, cl, s in _DEFAULT_GROUPS]
    return rows


def create_group(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("分类名称不能为空")
    code = data.get("code") or uid("G-")
    if repo.group_code_exists(code):
        raise ValueError(f"分类 code '{code}' 已存在")
    repo.insert_group(code, name, data.get("kind", "defect"), data.get("color", "#6b7280"),
                      data.get("sort", 99), 0)
    return _must(repo.get_group_row(code))


def update_group(code: str, data: dict) -> dict:
    g = repo.get_group_row(code)
    if not g:
        raise ValueError(f"分类 '{code}' 不存在")
    fields = {c: data[c] for c in ("name", "kind", "color", "sort") if c in data}
    repo.update_group(code, fields)
    return _must(repo.get_group_row(code))


def delete_group(code: str) -> None:
    g = repo.get_group_row(code)
    if not g:
        raise ValueError(f"分类 '{code}' 不存在")
    if g["builtin"]:
        raise ValueError("内置分类不可删除")
    # 检查是否有关联的定义
    cnt = repo.count_definitions_of_group(code)
    if cnt > 0:
        raise ValueError(f"该分类下还有 {cnt} 条定义，请先移除或改组")
    repo.delete_group_row(code)
