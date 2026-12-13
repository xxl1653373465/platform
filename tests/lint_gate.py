"""lint 门禁（v3.34）——基线对比，只拦新增违规，不纠存量。

为什么用基线而不是清零：存量 142 处 ruff + 23 处 pyright 错误分布在用户活跃
编辑区与历史代码中，批量自动修复会破坏 re-export、触碰并行编辑。门禁策略：
  - 存量违规记入 tests/lint_baseline.json（指纹 = 文件+规则+消息，行号漂移不误报）
  - 新增违规（指纹不在基线）→ 退出码 1，CI/提交前必拦
  - 存量被修复 → 提示可用 --update-baseline 收紧基线

运行（platform 根目录或任意位置均可）：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\lint_gate.py
  同上 --update-baseline   # 修复存量后刷新基线

依赖：ruff、pyright（已装入项目运行时）；pyright 需 node（环境已有 v24）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "lint_baseline.json"
PY = sys.executable


def _rel(p: str) -> str:
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return Path(p).as_posix()


def scan_ruff() -> set[tuple[str, str, str]]:
    r = subprocess.run([PY, "-m", "ruff", "check", ".", "--output-format", "json"],
                       cwd=ROOT, capture_output=True, encoding="utf-8")
    items = json.loads(r.stdout or "[]")
    return {(_rel(x["filename"]), x["code"] or "?", x["message"]) for x in items}


def scan_pyright() -> set[tuple[str, str, str]]:
    r = subprocess.run([PY, "-m", "pyright", "--pythonpath", PY, "--outputjson"],
                       cwd=ROOT, capture_output=True, encoding="utf-8")
    try:
        d = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        print("pyright 输出解析失败：", (r.stdout or r.stderr)[:300])
        sys.exit(2)
    out = set()
    for x in d.get("generalDiagnostics", []):
        msg = x["message"].split("\n")[0]
        out.add((_rel(x["file"]), x.get("rule") or x["severity"], msg))
    return out


def main() -> int:
    update = "--update-baseline" in sys.argv
    print("扫描 ruff …")
    ruff = scan_ruff()
    print(f"  ruff 违规 {len(ruff)} 处")
    print("扫描 pyright（约 30-60 秒）…")
    pyright = scan_pyright()
    print(f"  pyright 问题 {len(pyright)} 处")

    if update or not BASELINE.exists():
        BASELINE.write_text(json.dumps(
            {"ruff": sorted(ruff), "pyright": sorted(pyright)},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"基线已写入 {BASELINE.name}（ruff {len(ruff)} / pyright {len(pyright)}）")
        return 0

    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    b_ruff = {tuple(x) for x in base["ruff"]}
    b_py = {tuple(x) for x in base["pyright"]}
    new_r, new_p = ruff - b_ruff, pyright - b_py
    fixed_r, fixed_p = b_ruff - ruff, b_py - pyright

    for tag, new in (("ruff", new_r), ("pyright", new_p)):
        for f, rule, msg in sorted(new):
            print(f"NEW  [{tag}] {f}  {rule}  {msg[:120]}")
    if fixed_r or fixed_p:
        print(f"已修复存量：ruff {len(fixed_r)} / pyright {len(fixed_p)}"
              f"（可运行 --update-baseline 收紧基线）")
    if new_r or new_p:
        print(f"\n门禁失败：新增违规 ruff {len(new_r)} / pyright {len(new_p)}")
        return 1
    print(f"\n门禁通过：无新增违规（存量基线 ruff {len(b_ruff)} / pyright {len(b_py)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
