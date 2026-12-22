"""Reflection 错误分类验收：回放线上 agent_tool_call 的 tool_error 回执。

对应 P0-3 验收口径：46 条真实失败回执喂给 reflect() 后，
根因不得再出现「未知错误: 请求失败 HTTPConnectionPool」或泛化「操作失败」。
另含非 JSON 错误前缀、空对象改判 NEEDS_RETRY 的合成用例。

运行：
    cd platform
    python tools/check_reflection_errors.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import DB_PATH  # noqa: E402
from app.services.agent.reflection import ReflectionLoop, ReflectionVerdict  # noqa: E402

BAD_ROOT_CAUSES = ("未知错误", "操作失败")
PASS, FAIL = 0, 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {extra}")


def main() -> int:
    print("=" * 64)
    print("Reflection 错误回放验收（线上 agent_tool_call / verdict=tool_error）")
    print("=" * 64)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT tool_name, args_json, result FROM agent_tool_call WHERE verdict='tool_error'"
        ).fetchall()
    finally:
        conn.close()
    print(f"回放条数：{len(rows)}")

    rl = ReflectionLoop(enabled=True)
    verdicts: Counter[str] = Counter()
    causes: Counter[str] = Counter()
    bad: list[tuple[str, str]] = []
    for row in rows:
        try:
            args = json.loads(row["args_json"] or "{}")
        except (json.JSONDecodeError, TypeError, ValueError):
            args = {}
        rr = rl.reflect(row["tool_name"], args, row["result"] or "")
        verdicts[rr.verdict.value] += 1
        causes[rr.root_cause] += 1
        if any(bad in rr.root_cause for bad in BAD_ROOT_CAUSES):
            bad.append((row["tool_name"], rr.root_cause))

    print("verdict 分布：", dict(verdicts))
    print("root_cause 分布（前 12）：", causes.most_common(12))
    check("46 条失败回执全部判为失败类 verdict",
          all(v != ReflectionVerdict.SUCCESS.value for v in verdicts.elements()),
          str(dict(verdicts)))
    check("无泛化「操作失败」/「未知错误」根因", not bad, f"命中 {len(bad)} 条：{bad[:3]}")

    top_cause = causes.most_common(1)[0][0] if causes else ""
    check("连接类失败根因指向 GridStar 服务/端口",
          ("GridStar" in top_cause or "端口" in top_cause or "服务" in top_cause),
          top_cause)
    check("连接类失败建议含「检查 GridStar」",
          any("GridStar" in s for s in rl._suggest_fix(
              "请求失败: HTTPConnectionPool(host='127.0.0.1', port=1313): Max retries exceeded")),
          str(rl._suggest_fix("Max retries exceeded")))

    # 合成用例：非 JSON 错误前缀 / 空对象 / CFD 领域词优先级
    nonjson = rl.reflect("CallGridStar", {}, "请求失败: HTTPConnectionPool ... connection refused")
    check("非 JSON 错误文本判 TOOL_ERROR", nonjson.verdict == ReflectionVerdict.TOOL_ERROR,
          nonjson.verdict.value)
    empty = rl.reflect("QueryX", {}, json.dumps({"status": "success", "result": {}}))
    check("空对象改判 NEEDS_RETRY", empty.verdict == ReflectionVerdict.NEEDS_RETRY,
          empty.verdict.value)
    cfd = rl.reflect("GenSurfaceMesh", {}, json.dumps(
        {"status": "error", "message": "Free edge detected, failed to generate mesh"}))
    check("CFD 领域词优先于泛化 failed", "自由边" in cfd.root_cause, cfd.root_cause)

    print("\n" + "=" * 64)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
