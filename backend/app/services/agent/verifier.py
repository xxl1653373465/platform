"""Agent 路径结果级验证（P1-2）。

把确定性引擎已用的 mesh_gates 接进 Agent 路径——此前它只被 mesh_engine.py
调用，Agent 写操作成功后「模型说完成就算完成」，没有任何结果级校验。

设计取舍：
- **闸门映射只读审计**：对写工具的成功回执做规则级 gate 评估，产出可注入
  下一轮的验收结论。不强行追加校验工具调用（那会改变工具序列、增加轮次，
  且很多工具回执本身已含 free_edge_count/min_angle 等指标）；
- **终局评审**：用独立短 prompt（可小模型）核对「用户诉求 + 计划节点 acceptance
  + 最近工具回执」是否真的满足，pass=false 回灌主循环；
- 纯 Python + 可选 LLM，失败一律 fail-open（不因为评审链路异常卡死主流程）。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from ..mesh_gates import find_key, min_angle_gate, watertight_gate

logger = logging.getLogger(__name__)

# 写工具 → gate 评估器。gate 从该工具回执里取指标；取不到指标时返回 None（不误判）。
TOOL_GATES: dict[str, Any] = {
    "DealWatertight": watertight_gate,
    "CheckGridEdge": watertight_gate,
    "MissileSurfMeshGenerate": min_angle_gate,
    "ExamineDomain": min_angle_gate,
    "CheckMissileMeshQuality": min_angle_gate,
}


def evaluate_gate(tool_name: str, result: str) -> dict | None:
    """对单个工具回执做闸门评估。无映射或无指标返回 None（不算失败）。"""
    gate_fn = TOOL_GATES.get(tool_name)
    if gate_fn is None:
        return None
    # P1-审查 M5：错误回执/无指标回执不得被闸门当成「指标=0 通过」。
    # watertight_gate 对缺失字段按 0 处理会把错误回执误判为 pass，这里前置拦截：
    # 状态为 error，或回执文本里根本不含该闸门度量的字段名 → 跳过。
    _METRIC_KEYS = {
        "DealWatertight": ("free_edge_count", "freeEdgeCount", "free_edges", "has_free_edges", "hasFreeEdges"),
        "CheckGridEdge": ("free_edge_count", "freeEdgeCount", "free_edges", "has_free_edges", "hasFreeEdges"),
        "MissileSurfMeshGenerate": ("min_angle", "minAngle", "MinimumAngle", "min"),
        "ExamineDomain": ("min_angle", "minAngle", "MinimumAngle", "min"),
        "CheckMissileMeshQuality": ("min_angle", "minAngle", "MinimumAngle", "min"),
    }
    try:
        d = json.loads(result)
        if isinstance(d, dict):
            st = str(d.get("status", "")).lower()
            if st in ("error", "failed") or d.get("ok") is False or d.get("result") is False:
                return None
            low = json.dumps(d, ensure_ascii=False).lower()
            keys = _METRIC_KEYS.get(tool_name, ())
            if keys and not any(k.lower() in low for k in keys):
                return None   # 无度量字段，闸门无依据 → 跳过
    except (ValueError, TypeError):
        pass
    try:
        g = gate_fn(result)
        # 指标缺失（如 angle=None）不算硬失败，避免把「回执没这个字段」误判为质量不合格
        if g.get("actual") is None:
            return None
        return g
    except Exception as exc:
        logger.debug("gate 评估异常 %s: %s", tool_name, exc)
        return None


def evaluate_batch(results: list[dict]) -> list[dict]:
    """对一批 tool_result 逐条评估，返回失败的闸门列表。"""
    failed: list[dict] = []
    for br in results or []:
        name = br.get("name", "")
        raw = br.get("result") or ""
        if not raw:
            continue
        g = evaluate_gate(name, raw)
        if g and not g.get("pass"):
            failed.append({"tool": name, **g})
    return failed


def acceptance_prompt(user_message: str, plan_snapshot: str,
                      recent_results: list[dict]) -> str:
    """终局评审 prompt：核对用户诉求是否被工具结果真正满足。"""
    evidence = []
    for br in (recent_results or [])[-8:]:
        raw = (br.get("result") or br.get("error") or "")[:600]
        evidence.append(f"- {br.get('name', '?')}: {raw}")
    return (
        "你是交付验收评审员。严格判断下面的任务是否已被工具结果真正完成，"
        "只依据证据、不轻信助手的自述。\n"
        "输出 JSON：{\"pass\": bool, \"missing\": [缺项], \"fix_suggestion\": str}。\n\n"
        f"## 用户诉求\n{user_message}\n\n"
        f"## 计划节点（含验收标准 acceptance）\n{plan_snapshot or '（无计划）'}\n\n"
        f"## 最近工具回执证据\n" + "\n".join(evidence) + "\n"
    )


def parse_acceptance(text: str) -> dict:
    """从评审输出里解析 pass/missing/fix_suggestion，容错裸文本。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1].lstrip("json").strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {
                "pass": bool(data.get("pass")),
                "missing": list(data.get("missing") or [])[:6],
                "fix_suggestion": str(data.get("fix_suggestion") or "")[:400],
            }
    except (ValueError, TypeError):
        pass
    # 兜底：文本里明确出现「未通过/不通过/失败」判未过（兼容紧凑写法 pass:false）
    import re as _re
    failed = (any(k in raw for k in ("未通过", "不通过", "验收失败"))
              or bool(_re.search(r'"pass"\s*:\s*false', raw, _re.IGNORECASE)))
    return {"pass": not failed and bool(raw), "missing": [],
            "fix_suggestion": raw[:400]}


def render_verification_context(failed_gates: list[dict]) -> str:
    """把失败闸门渲染成下一轮可执行的验收引导。"""
    if not failed_gates:
        return ""
    lines = ["<verification>", "## 结果级验收未通过（依据工具回执，不是模型自述）"]
    for g in failed_gates[:6]:
        lines.append(f"- 工具「{g.get('tool')}」闸门「{g.get('gate')}」："
                     f"期望 {g.get('expect')}，实测 {g.get('actual')}")
    lines.append("请修正后重新验证；未通过前不得把对应节点标记为 done、不得宣称完成。")
    lines.append("</verification>")
    return "\n".join(lines)
