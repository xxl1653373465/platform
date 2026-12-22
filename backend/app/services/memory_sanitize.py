"""记忆与知识沉淀脱敏防线（自 GridStarAgent `memory_sanitize.py` 合并适配）。

作用：在对话内容送入 `capture_judge` 沉淀判定器及写入待审卡片前，自动脱敏高危密钥、
Bearer Token、口令字段与本机用户绝对路径，防止内网凭证或个人路径误入全平台共享记忆/知识库。
"""
from __future__ import annotations

import re

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI / Anthropic / DashScope / 常见云密钥
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,})\b"), "[已脱敏密钥]"),
    (re.compile(r"\b(Bearer\s+[A-Za-z0-9._\-]{16,})", re.I), "Bearer [已脱敏令牌]"),
    (re.compile(r'(?i)(api[_-]?key|access[_-]?token|secret[_-]?key|password|passwd|pwd)\s*[:=]\s*["\']?([^\s"\',;]{6,})["\']?'), r"\1=[已脱敏]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[已脱敏私钥块]"),
    # URL 内嵌凭证 http://user:pass@host
    (re.compile(r"(https?://)([^:@\s/]+):([^@\s/]+)@"), r"\1[已脱敏凭证]@"),
    # Windows 用户目录路径脱敏（保留文件名与相对语义，去掉账号名）
    (re.compile(r"(?i)[A-Z]:\\Users\\[^\\/:*?\"<>|\r\n]+\\"), r"<USER_HOME>\\"),
    (re.compile(r"(?i)[A-Z]:/Users/[^\\/:*?\"<>|\r\n]+/"), "<USER_HOME>/"),
)


def sanitize_text(text: str) -> str:
    """对文本执行幂等脱敏；无敏感命中时原样返回。"""
    s = str(text or "")
    if not s:
        return ""
    for pat, repl in _SECRET_PATTERNS:
        s = pat.sub(repl, s)
    return s


def contains_secret(text: str) -> bool:
    s = str(text or "")
    if not s:
        return False
    # 仅检测密钥/私钥类（前 5 条），路径脱敏后仍可正常沉淀
    return any(pat.search(s) for pat, _ in _SECRET_PATTERNS[:5])
