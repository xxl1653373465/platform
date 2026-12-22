"""工具执行反思（纯规则判定，零 LLM 开销）。

移植自 DeepAgent/deep_agent/reflection.py，改动点：
1. **max_rounds / auto_correct 真正生效**：原实现只在 __init__ 赋值、
   全仓无消费点，限流靠 agent.py 硬编码常量。这里提供 should_stop()
   供主循环直接查询，配置改了就生效。
2. 补 CFD 领域错误模式（自由边/水密/负体积/各向异性等），
   与平台 defect_catalog 的缺陷口径对齐，建议更可执行。
3. 删除未接线的 deep_reflect()（LLM 深度反思）——保留规则路线，
   符合「优先规则引擎、LLM 兜底」的既定取舍。

设计取舍：**不做参数原样自动重放**。判失败后把根因与建议注入下一轮，
由 LLM 自己决定改什么参数，比盲目重试稳健。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class ReflectionVerdict(Enum):
    SUCCESS = "success"          # 符合预期
    PARTIAL = "partial"          # 部分成功（如返回空对象）
    NEEDS_RETRY = "needs_retry"  # 建议改参重试
    NEEDS_USER = "needs_user"    # 需要用户决策
    TOOL_ERROR = "tool_error"    # 工具报错
    BLOCKED = "blocked"          # 前置条件未满足


@dataclass
class ReflectionResult:
    verdict: ReflectionVerdict
    summary: str = ""
    expected: str = ""
    actual: str = ""
    root_cause: str = ""
    suggestions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"verdict": self.verdict.value, "summary": self.summary,
                "expected": self.expected, "actual": self.actual[:500],
                "root_cause": self.root_cause, "suggestions": self.suggestions}


class ReflectionLoop:
    """反思控制器。每个工具执行完调 reflect()，批次结束调 batch_verdict()。"""

    def __init__(self, enabled: bool = True, max_rounds: int = 3, auto_correct: bool = True):
        """
        Args:
            enabled: 关掉后一律判 SUCCESS（用于对照测试）
            max_rounds: 连续失败多少轮后停下来转人工，**主循环真实消费此值**
            auto_correct: True=失败后注入诊断引导让模型改参重试；
                          False=失败即停，不再引导重试
        """
        self.enabled = enabled
        self.max_rounds = max(1, int(max_rounds or 3))
        self.auto_correct = auto_correct
        self._history: list[ReflectionResult] = []
        self._consecutive_failures = 0

    # ---------------------------------------------------------- 判定
    def reflect(self, tool_name: str, args: dict, result: str,
                expected: str = "") -> ReflectionResult:
        """规则判定单个工具结果。不调 LLM，保持低延迟。"""
        if not self.enabled:
            return ReflectionResult(ReflectionVerdict.SUCCESS, "反思已禁用")

        if not result or not str(result).strip():
            rr = ReflectionResult(
                ReflectionVerdict.TOOL_ERROR,
                summary=f"{tool_name} 返回空结果", expected=expected, actual="空",
                root_cause="工具未返回有效数据",
                suggestions=["确认 GridStar 服务是否在运行", "检查工具参数是否正确",
                             "用只读查询工具确认前置状态"])
            return self._record(rr)

        try:
            data = json.loads(result)
        except (json.JSONDecodeError, ValueError, TypeError):
            # P0-3：非 JSON 文本不再一律 SUCCESS。错误前缀判 TOOL_ERROR，
            # 让连接异常/裸异常栈也能进入硬失败流拿到诊断引导。
            text = str(result)
            if re.match(r"^\s*(error|fail(?:ed|ure)?|exception|traceback|请求失败|错误|异常)",
                        text, re.IGNORECASE):
                rr = ReflectionResult(
                    ReflectionVerdict.TOOL_ERROR,
                    summary=f"{tool_name} 返回错误文本：{text[:160]}",
                    actual=text[:500],
                    root_cause=self._classify_error(text),
                    suggestions=self._suggest_fix(text))
                return self._record(rr)
            return ReflectionResult(ReflectionVerdict.SUCCESS,
                                    f"{tool_name} 返回文本（{len(text)} 字符）",
                                    actual=text[:200])

        if not isinstance(data, dict):
            return ReflectionResult(ReflectionVerdict.SUCCESS,
                                    f"{tool_name} 执行完成", actual=str(data)[:300])

        status = str(data.get("status", "")).lower()
        if status == "success":
            # P0-3：status=success 但 result 为空对象同样是「没拿到数据」，
            # 不能因为状态字段就放行（原实现从此处直接 SUCCESS，空对象分支永不可达）。
            inner = data.get("result", {})
            if isinstance(inner, dict) and not inner:
                rr = ReflectionResult(
                    ReflectionVerdict.NEEDS_RETRY,
                    summary=f"{tool_name} 状态为成功但结果为空，需改参重试",
                    actual=str(data)[:500],
                    root_cause="工具未返回有效数据（空对象）",
                    suggestions=["确认输入参数是否正确", "尝试放宽查询条件",
                                 "用只读查询工具确认前置状态"])
                return self._record(rr)
            self._consecutive_failures = 0
            return ReflectionResult(ReflectionVerdict.SUCCESS, f"{tool_name} 执行成功",
                                    actual=self._summarize(inner))

        # 语义失败：status=error/failed、result=False、ok=False（平台 mcp_bridge 口径）
        if status in ("error", "failed") or data.get("result") is False or data.get("ok") is False:
            msg = str(data.get("message") or data.get("error") or data.get("result") or "")
            low = msg.lower()
            # P0-3：让 NEEDS_USER / BLOCKED 两个原先不可达的 verdict 在规则路径上真正产出。
            if any(k in low for k in ("需要用户", "请用户", "需要确认", "请提供", "需用户")):
                verdict = ReflectionVerdict.NEEDS_USER
            elif any(k in low for k in ("前置条件", "尚未导入", "请先运行", "未满足前提")):
                verdict = ReflectionVerdict.BLOCKED
            else:
                verdict = ReflectionVerdict.TOOL_ERROR
            rr = ReflectionResult(
                verdict,
                summary=f"{tool_name} 返回错误：{msg[:200]}",
                actual=str(data)[:500],
                root_cause=self._classify_error(msg),
                suggestions=self._suggest_fix(msg))
            return self._record(rr)

        inner = data.get("result", data)
        if isinstance(inner, dict) and len(inner) == 0:
            # P0-3：空对象原先判 PARTIAL 且不计数、不进硬失败流 → 静默放行。
            # 改为 NEEDS_RETRY（已在 loop._HARD_FAILURES 中），真正进入改参重试流。
            rr = ReflectionResult(
                ReflectionVerdict.NEEDS_RETRY,
                summary=f"{tool_name} 返回空对象，需改参重试",
                actual=str(data)[:500],
                root_cause="工具未返回有效数据（空对象）",
                suggestions=["确认输入参数是否正确", "尝试放宽查询条件",
                             "用只读查询工具确认前置状态"])
            return self._record(rr)

        self._consecutive_failures = 0
        return ReflectionResult(ReflectionVerdict.SUCCESS, f"{tool_name} 执行完成",
                                actual=str(data)[:500])

    def _record(self, rr: ReflectionResult) -> ReflectionResult:
        self._history.append(rr)
        self._consecutive_failures += 1
        return rr

    def should_stop(self) -> bool:
        """主循环每轮查询：连续失败是否已达上限（auto_correct=False 时首次失败即停）。"""
        if not self.auto_correct and self._consecutive_failures >= 1:
            return True
        return self._consecutive_failures >= self.max_rounds

    def failure_streak(self) -> int:
        return self._consecutive_failures

    def reset_streak(self) -> None:
        self._consecutive_failures = 0

    def reflect_batch(self, calls: list[dict]) -> list[ReflectionResult]:
        return [self.reflect(c.get("name", "?"), c.get("args", {}),
                             c.get("result", ""), c.get("expected", "")) for c in calls]

    @staticmethod
    def batch_verdict(results: list[ReflectionResult]) -> ReflectionVerdict:
        """合并批次结论，按严重度取最高。"""
        if not results:
            return ReflectionVerdict.SUCCESS
        vs = [r.verdict for r in results]
        for v in (ReflectionVerdict.TOOL_ERROR, ReflectionVerdict.NEEDS_USER,
                  ReflectionVerdict.BLOCKED, ReflectionVerdict.NEEDS_RETRY,
                  ReflectionVerdict.PARTIAL):
            if v in vs:
                return v
        return ReflectionVerdict.SUCCESS

    # ---------------------------------------------------------- 错误模式库
    # P0-3：dict 的顺序匹配会让泛化词 "failed" 抢在领域词前面，
    # 把「1313 端口连接被拒」错判成「操作失败」。改为**有序 list**：
    # ① 连接/服务类（最长最具体）→ ② CFD 领域词 → ③ 通用兜底词（failed 必须垫底）。
    _ERROR_PATTERNS: list[tuple[str, str, list[str]]] = [
        # ---- 连接 / 服务不可用（CFD 平台最高频的真实失败）----
        ("failed to establish a new connection",
         "无法连接 GridStar 服务（目标端口拒绝连接）",
         ["检查 GridStar 是否已启动", "确认 1313 端口正在监听（可访问 http://127.0.0.1:1313 验证）",
          "必要时重启 GridStar 服务后重试"]),
        ("max retries exceeded",
         "无法连接 GridStar 服务（重试耗尽）",
         ["检查 GridStar 是否已启动", "确认服务端口可达且未被防火墙拦截",
          "必要时重启 GridStar 服务后重试"]),
        ("connection refused",
         "无法连接 GridStar 服务（连接被拒绝）",
         ["检查 GridStar 是否已启动", "确认服务端口配置正确"]),
        ("connectionreseterror",
         "GridStar 连接被重置（对端进程可能已退出）",
         ["检查 GridStar 是否仍在运行", "确认服务未在处理中途崩溃", "重试前先做只读状态查询"]),
        ("connection aborted",
         "GridStar 连接被中断（对端进程可能已退出）",
         ["检查 GridStar 是否仍在运行", "确认网络/进程状态后重试"]),
        ("远程主机强迫关闭",
         "GridStar 连接被重置（对端进程可能已退出）",
         ["检查 GridStar 是否仍在运行", "重试前先做只读状态查询"]),
        ("连接被拒绝", "无法连接 GridStar 服务（连接被拒绝）",
         ["检查 GridStar 是否已启动", "确认服务端口配置正确"]),
        ("winerror 10061", "无法连接 GridStar 服务（目标端口拒绝连接）",
         ["检查 GridStar 是否已启动", "确认 1313 端口正在监听"]),
        ("502 bad gateway",
         "GridStar 网关返回 502（上游服务不可用）",
         ["检查 GridStar 服务是否已启动", "确认 5656 网关背后的 MCP 服务可达",
          "稍待服务恢复后重试，必要时重启服务"]),
        ("httpstatuserror",
         "服务返回 HTTP 错误（上游不可用）",
         ["检查对应服务端口是否可达", "查看服务端日志确认 5xx 具体原因", "稍后重试"]),
        ("timed out while waiting",
         "MCP 工具调用超时（服务端未在限时内响应）",
         ["检查 GridStar 是否卡死或无响应", "拆分任务为更小的操作步骤",
          "必要时重启服务后重试"]),
        ("未找到 gridstar 窗口",
         "未找到 GridStar 窗口（服务未启动或进程名不匹配）",
         ["启动 GridStar 后重试", "确认进程名为 gridstar.exe，或用 GRIDSTAR_PROCESS_NAMES 覆盖"]),
        ("gridstar 可能未启动", "GridStar 服务未启动",
         ["启动 GridStar 后重试", "确认进程名为 gridstar.exe"]),
        ("服务未启动", "依赖服务未启动",
         ["启动对应服务后重试", "确认服务端口可达"]),
        ("port=", "服务端口连接异常",
         ["检查 GridStar 服务与端口", "确认端口未被占用或被防火墙拦截"]),
        ("端口", "服务端口连接异常",
         ["检查 GridStar 服务与端口", "确认端口未被占用或被防火墙拦截"]),
        ("超时", "操作超时", ["模型可能过于复杂", "拆成更小的操作步骤分批执行"]),
        # ---- CFD 领域（与平台 defect_catalog 口径对齐）----
        ("自由边", "存在自由边，面网格未水密",
         ["用 CheckGridEdge 定位自由边位置", "先做补洞/缝合再重生成面网格",
          "检查几何是否有缝隙或重叠面"]),
        ("free edge", "存在自由边，面网格未水密",
         ["用 CheckGridEdge 定位自由边", "先补洞缝合再重生成面网格"]),
        ("水密", "水密性检查未通过",
         ["确认所有开口已封闭", "检查法向一致性", "必要时提高缝合容差"]),
        ("负体积", "体网格存在负体积单元",
         ["检查面网格法向是否朝外", "降低边界层首层高度", "检查几何自交"]),
        ("各向异性", "各向异性层生成失败",
         ["确认壁面已正确标记", "检查首层高度与增长比是否在合理区间",
          "参考对应部件的 Skill 参数基线"]),
        ("长宽比", "单元长宽比超限",
         ["调整局部加密尺度", "检查曲率自适应参数"]),
        ("skewness", "单元偏斜度超限", ["局部重划分", "调整光顺迭代次数"]),
        # ---- 通用兜底（长词/领域词之后，避免抢判）----
        ("not found", "资源不存在",
         ["确认对象 ID 是否正确", "用 GetAllObjectByType 列出可用对象"]),
        ("permission", "权限不足", ["检查工程写权限", "确认文件未被其他程序占用"]),
        ("timeout", "操作超时", ["模型可能过于复杂", "拆成更小的操作步骤分批执行"]),
        ("memory", "内存不足", ["减少一次处理的面数", "分批处理"]),
        ("invalid", "参数无效", ["检查参数类型与取值范围", "用查询工具获取合法选项"]),
        ("empty", "结果为空", ["放宽筛选条件", "确认上游步骤已产出数据"]),
        ("failed", "操作失败", ["检查前置步骤是否完成", "确认输入数据有效"]),
    ]

    @classmethod
    def _match_pattern(cls, msg: str) -> tuple[str, list[str]] | None:
        low = (msg or "").lower()
        for pat, desc, sug in cls._ERROR_PATTERNS:
            if pat in low:
                return desc, list(sug)
        return None

    @classmethod
    def _classify_error(cls, msg: str) -> str:
        hit = cls._match_pattern(msg)
        return hit[0] if hit else f"未知错误：{(msg or '')[:100]}"

    @classmethod
    def _suggest_fix(cls, msg: str) -> list[str]:
        hit = cls._match_pattern(msg)
        return hit[1] if hit else ["查看日志获取详细信息", "用只读查询工具验证前置条件",
                                   "降低操作规模后重试"]

    @staticmethod
    def _summarize(data, max_keys: int = 5) -> str:
        if not isinstance(data, dict):
            return str(data)[:200]
        parts = []
        for k in list(data.keys())[:max_keys]:
            v = data[k]
            if isinstance(v, (str, int, float, bool)):
                s = str(v)[:60]
            elif isinstance(v, list):
                s = f"[{len(v)} 项]"
            elif isinstance(v, dict):
                s = f"{{{len(v)} 键}}"
            else:
                s = type(v).__name__
            parts.append(f"{k}={s}")
        out = ", ".join(parts)
        if len(data) > max_keys:
            out += f" 等 {len(data)} 个键"
        return out

    # ---------------------------------------------------------- 渲染
    def render_reflection_context(self, results: list[ReflectionResult]) -> str:
        """把失败结论渲染成下一轮上下文；全成功则返回空串（不占预算）。"""
        if not results or all(r.verdict == ReflectionVerdict.SUCCESS for r in results):
            return ""
        lines = ["<reflection>", "## 上一步执行反思"]
        for i, r in enumerate(results, 1):
            if r.verdict == ReflectionVerdict.SUCCESS:
                continue
            lines.append(f"\n### 工具 {i}：{r.verdict.value}")
            lines.append(f"**结论**：{r.summary}")
            if r.root_cause:
                lines.append(f"**根因**：{r.root_cause}")
            if r.suggestions:
                lines.append("**建议**：")
                lines.extend(f"  - {s}" for s in r.suggestions)
        if self.auto_correct:
            lines.append("\n请据此**修改参数后重试**，不要原样重复同一次调用。")
        else:
            lines.append("\n自动纠错已关闭：请向用户说明失败原因与建议，不要继续重试。")
        if self.should_stop():
            lines.append(f"已连续失败 {self._consecutive_failures} 次（上限 {self.max_rounds}），"
                         f"请停止重试并向用户求助。")
        lines.append("</reflection>")
        return "\n".join(lines)

    def clear(self) -> None:
        self._history.clear()
        self._consecutive_failures = 0
