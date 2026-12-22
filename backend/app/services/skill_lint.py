"""Skill 治理 lint（P1-6）。

在 Skill 导入/保存时检查已知的平台不一致与治理问题：
- 引用已废弃的 enable_tool_group（平台能力实时发现，无分组开关）；
- 正文超长（会被 read_skill 截断，应拆分 references/）；
- 缺失版本字段。
纯规则、离线、可解释；返回 issues 列表供 API 拒绝或提示。
"""
from __future__ import annotations

import re
from typing import Any

MAX_BODY_CHARS = 12000

_DEPRECATED = (
    ("enable_tool_group", re.compile(r"enable_tool_group\s*\(")),
    ("GetToolGroups", re.compile(r"\bGetToolGroups\b")),
)


def lint_skill(content: str, meta: dict | None = None) -> list[dict]:
    """返回问题列表；空列表表示通过。"""
    issues: list[dict] = []
    text = content or ""
    for name, pat in _DEPRECATED:
        n = len(pat.findall(text))
        if n:
            issues.append({"level": "error", "code": "deprecated_api",
                           "detail": f"引用了平台已废弃的 {name}（共 {n} 处）；"
                                     "工具实时发现，无需分组开关"})
    if len(text) > MAX_BODY_CHARS:
        issues.append({"level": "warn", "code": "body_too_long",
                       "detail": f"正文 {len(text)} 字超过 {MAX_BODY_CHARS}，"
                                 "read_skill 会截断；建议拆分到 references/ 分节读取"})
    m = meta or {}
    if not (m.get("version") or "").strip() and "version" not in text[:400].lower():
        issues.append({"level": "info", "code": "no_version",
                       "detail": "缺少版本字段，建议声明 version 便于演进追踪"})
    return issues


def lint_ok(issues: list[dict]) -> bool:
    """只有 error 级问题才阻断保存。"""
    return not any(i["level"] == "error" for i in issues)
