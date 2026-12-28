"""领域注册表：设置页「领域」与数据集目录的共同数据源。

只保存领域本身（id/名称/描述/排序），技能数与数据集数由调用方在读接口时
实时统计，避免两处状态各说各话。文件放在数据集根目录下，<root>/domains.json
跟着数据集目录一起搬走即可保留「领域 -> 数据」的对应关系。
"""
import json
import logging
import re
import threading
from pathlib import Path
from typing import List, Optional

from paths import DOMAINS_PATH
from utility import atomic_write

logger = logging.getLogger(__name__)

# 首次启动播种四个内置领域，保证聊天分类下拉框与服务端既有分类一致。
DEFAULT_DOMAINS = [
    {"id": "aircraft", "name": "飞机", "desc": "", "order": 10},
    {"id": "aerospace", "name": "航天", "desc": "", "order": 20},
    {"id": "missile", "name": "导弹", "desc": "", "order": 30},
    {"id": "common", "name": "通用", "desc": "", "order": 40},
]

DOMAIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_MAX_NAME = 32
_MAX_DESC = 200

_LOCK = threading.RLock()


class DomainError(Exception):
    """领域操作失败；status 直接透传给 HTTP 层。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _path() -> Path:
    return Path(DOMAINS_PATH)


def _read_state() -> dict:
    """读取注册表；文件不存在时返回空状态并标记需要播种。"""
    path = _path()
    if not path.exists():
        return {"revision": 0, "domains": [], "_seeded": False}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DomainError("领域配置读取失败：%s" % exc, 500) from exc
    if not isinstance(raw, dict):
        raise DomainError("领域配置格式错误", 500)
    domains = []
    for item in raw.get("domains") or []:
        entry = _coerce_entry(item, strict=False)
        if entry:
            domains.append(entry)
    return {
        "revision": int(raw.get("revision") or 0),
        "domains": domains,
        "_seeded": True,
    }


def _coerce_entry(item: dict, strict: bool = True) -> Optional[dict]:
    if not isinstance(item, dict):
        if strict:
            raise DomainError("领域条目格式错误")
        return None
    domain_id = str(item.get("id") or "").strip().lower()
    name = str(item.get("name") or "").strip()
    if not DOMAIN_ID_RE.match(domain_id):
        if strict:
            raise DomainError("领域标识只能使用 1-32 位小写字母、数字、下划线或连字符")
        return None
    if not name:
        if strict:
            raise DomainError("领域名称不能为空")
        name = domain_id
    try:
        order = int(item.get("order"))
    except (TypeError, ValueError):
        order = 0
    return {
        "id": domain_id,
        "name": name[:_MAX_NAME],
        "desc": str(item.get("desc") or "").strip()[:_MAX_DESC],
        "order": order,
    }


def _write_state(revision: int, domains: List[dict]) -> int:
    state = {
        "revision": revision,
        "domains": sorted(domains, key=lambda item: (item["order"], item["id"])),
    }
    atomic_write(str(_path()), json.dumps(state, ensure_ascii=False, indent=2))
    return revision


def _ensure_seeded() -> dict:
    state = _read_state()
    if state.pop("_seeded"):
        return state
    domains = [dict(item) for item in DEFAULT_DOMAINS]
    revision = _write_state(1, domains)
    logger.info("领域注册表已初始化，内置 %d 个领域", len(domains))
    return {"revision": revision, "domains": domains}


def list_domains() -> dict:
    """返回注册表快照（按 order 排序）。"""
    with _LOCK:
        state = _ensure_seeded()
        return {
            "revision": state["revision"],
            "domains": sorted(state["domains"], key=lambda item: (item["order"], item["id"])),
        }


def get_domain(domain_id: str) -> Optional[dict]:
    target = str(domain_id or "").strip().lower()
    for item in list_domains()["domains"]:
        if item["id"] == target:
            return item
    return None


def domain_ids() -> List[str]:
    return [item["id"] for item in list_domains()["domains"]]


def create_domain(payload: dict) -> dict:
    payload = payload or {}
    domain_id = str(payload.get("id") or "").strip().lower()
    if not domain_id:
        raise DomainError("领域标识不能为空")
    if not DOMAIN_ID_RE.match(domain_id):
        raise DomainError("领域标识只能使用 1-32 位小写字母、数字、下划线或连字符")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise DomainError("领域名称不能为空")
    desc = str(payload.get("desc") or "").strip()
    if len(name) > _MAX_NAME:
        raise DomainError("领域名称最长 %d 个字符" % _MAX_NAME)
    if len(desc) > _MAX_DESC:
        raise DomainError("领域描述最长 %d 个字符" % _MAX_DESC)
    with _LOCK:
        state = _ensure_seeded()
        if any(item["id"] == domain_id for item in state["domains"]):
            raise DomainError("领域标识已存在", 409)
        try:
            order = int(payload.get("order"))
        except (TypeError, ValueError):
            order = max([item["order"] for item in state["domains"]] + [0]) + 10
        entry = {"id": domain_id, "name": name, "desc": desc, "order": order}
        domains = state["domains"] + [entry]
        revision = _write_state(state["revision"] + 1, domains)
        logger.info("领域已创建: %s (%s)", name, domain_id)
        return {"revision": revision, "domain": entry}


def update_domain(domain_id: str, payload: dict) -> dict:
    target = str(domain_id or "").strip().lower()
    payload = payload or {}
    with _LOCK:
        state = _ensure_seeded()
        current = next((item for item in state["domains"] if item["id"] == target), None)
        if current is None:
            raise DomainError("领域不存在", 404)
        entry = dict(current)
        if "name" in payload:
            name = str(payload.get("name") or "").strip()
            if not name:
                raise DomainError("领域名称不能为空")
            if len(name) > _MAX_NAME:
                raise DomainError("领域名称最长 %d 个字符" % _MAX_NAME)
            entry["name"] = name
        if "desc" in payload:
            desc = str(payload.get("desc") or "").strip()
            if len(desc) > _MAX_DESC:
                raise DomainError("领域描述最长 %d 个字符" % _MAX_DESC)
            entry["desc"] = desc
        if "order" in payload:
            try:
                entry["order"] = int(payload.get("order"))
            except (TypeError, ValueError):
                raise DomainError("排序必须是数字") from None
        domains = [entry if item["id"] == target else item for item in state["domains"]]
        revision = _write_state(state["revision"] + 1, domains)
        logger.info("领域已更新: %s (%s)", entry["name"], target)
        return {"revision": revision, "domain": entry}


def delete_domain(domain_id: str) -> dict:
    target = str(domain_id or "").strip().lower()
    with _LOCK:
        state = _ensure_seeded()
        if not any(item["id"] == target for item in state["domains"]):
            raise DomainError("领域不存在", 404)
        domains = [item for item in state["domains"] if item["id"] != target]
        revision = _write_state(state["revision"] + 1, domains)
        logger.info("领域已删除: %s", target)
        return {"revision": revision, "domains": domains}
