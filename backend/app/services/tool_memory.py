"""工具参数默认值记忆（自 GridStarAgent `tool_memory.py` 合并适配）。

记录用户在「写工具执行前审批卡」里确认或修正过的常用工具参数，下次同一工具被调用时，
自动把未显式提供（或为空）的字段用用户偏好补齐，减少重复填参。
存储于 `DATA_DIR / "tool_parameter_memory.json"`（原子写盘，零表结构侵入）。
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

from ..core.config import DATA_DIR
from ..core.db import now

MEMORY_FILE = DATA_DIR / "tool_parameter_memory.json"
_LOCK = threading.RLock()


def _load() -> dict[str, dict[str, Any]]:
    if not MEMORY_FILE.is_file():
        return {}
    try:
        raw = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict[str, dict[str, Any]]) -> None:
    MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = MEMORY_FILE.with_name(MEMORY_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(MEMORY_FILE))


def catalog() -> dict[str, dict[str, Any]]:
    with _LOCK:
        return _load()


def remember(tool_name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """记住用户确认后的工具参数（只记录非空且可 JSON 序列化的标量/短列表值）。"""
    name = str(tool_name or "").strip()
    if not name or not isinstance(args, dict):
        return {}
    clean: dict[str, Any] = {}
    for k, v in args.items():
        if v is None or v == "":
            continue
        if isinstance(v, (str, int, float, bool)):
            if isinstance(v, str) and len(v) > 500:
                continue
            clean[str(k)] = v
        elif isinstance(v, (list, dict)):
            try:
                if len(json.dumps(v, ensure_ascii=False)) <= 600:
                    clean[str(k)] = v
            except Exception:
                continue
    if not clean:
        return {}
    with _LOCK:
        data = _load()
        raw_entry = data.get(name)
        entry: dict[str, Any] = raw_entry if isinstance(raw_entry, dict) else {}
        raw_prev = entry.get("params")
        prev: dict[str, Any] = raw_prev if isinstance(raw_prev, dict) else {}
        merged = {**prev, **clean}
        data[name] = {"params": merged, "updated_at": now()}
        _save(data)
        return merged


def merge_defaults(tool_name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """用已记住的用户默认参数补齐缺失字段（模型显式给出的非空参数优先）。"""
    base = dict(args or {})
    name = str(tool_name or "").strip()
    if not name:
        return base
    with _LOCK:
        entry = _load().get(name)
    if not isinstance(entry, dict):
        return base
    raw_saved = entry.get("params")
    saved: dict[str, Any] = raw_saved if isinstance(raw_saved, dict) else {}
    for k, v in saved.items():
        if k not in base or base[k] in (None, ""):
            base[k] = v
    return base


def delete_tool(tool_name: str) -> bool:
    name = str(tool_name or "").strip()
    with _LOCK:
        data = _load()
        if name not in data:
            return False
        data.pop(name, None)
        _save(data)
        return True


def clear_all() -> int:
    with _LOCK:
        data = _load()
        n = len(data)
        if n:
            _save({})
        return n
