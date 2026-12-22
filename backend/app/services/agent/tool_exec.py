"""工具执行器：并行调度 + 读写分离 + 反思 + 留痕。

移植自 DeepAgent/deep_agent/orchestrator.py，关键适配：
1. **工具来源换成平台的 capability.discover()**（实时查库），
   不再用 DeepAgent 的 GetToolGroups 分组机制 —— 平台新增/删除工具后
   下一轮立即生效，无需重启。
2. **MCP 调用走平台 mcp_bridge**，但用异步入口避免 asyncio.run 嵌套冲突
   （平台原 call_tool 是同步包装，在 async 循环里调会抛
   "asyncio.run() cannot be called from a running event loop"）。
3. 每次调用写 agent_tool_call 表，供审计回放。
4. 接线 has_dependency()：原实现定义了却从未被 split_into_batches 调用，
   这里真正用它做批内二次拆分。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from ...core.db import uid
from ...repo import agent_repo
from .. import mcp_bridge
from .reflection import ReflectionLoop, ReflectionResult

logger = logging.getLogger(__name__)

_READONLY_PREFIXES = ("Get", "Query", "List", "Find", "Check", "Read", "Is", "Has", "Examine")
_READONLY_EXTRA = {"CaptureGridStarWindow", "ActivateGridStarWindow"}

# P0-5：破坏性工具无条件走审批（不受读写二分前缀影响）。
# 写操作按名称前缀只做粗分类，Delete/Clear/Export 等与 Gen* 同级会让高风险
# 操作与常规生成走同一审批强度；这里单列破坏性集合，命中即需审批。
_DESTRUCTIVE_PREFIXES = ("Delete", "Remove", "Clear", "Reset", "Overwrite",
                         "Clean", "Kill", "Drop", "Export", "Save")


def is_destructive(tool_name: str) -> bool:
    """是否为破坏性/不可逆工具（需无条件审批）。"""
    return any((tool_name or "").startswith(p) for p in _DESTRUCTIVE_PREFIXES)

# 写操作之间的硬依赖：前者必须在后者之后执行
_WRITE_DEPENDS = {
    "GenVolumeMesh": {"GenSurfaceMesh"},
    "GenAnisotropyLayer": {"GenSurfaceMesh"},
}


def is_readonly(tool_name: str) -> bool:
    """只读工具可安全并行；其余视为写操作，需串行。"""
    if tool_name in _READONLY_EXTRA:
        return True
    return any((tool_name or "").startswith(p) for p in _READONLY_PREFIXES)


def has_dependency(a: str, b: str) -> bool:
    """a 是否依赖 b 先完成。"""
    if is_readonly(a) and is_readonly(b):
        return False
    if b in _WRITE_DEPENDS.get(a, set()):
        return True
    if a.startswith("Gen") and (b.startswith("Import") or b.startswith("Open")):
        return True
    return False


def split_into_batches(calls: list[dict]) -> list[list[dict]]:
    """按读写与依赖拆批：只读可并行成批，写操作各自单独成批。

    比原实现多做一步：同批内若存在硬依赖（如 GenVolumeMesh 依赖 GenSurfaceMesh），
    再拆开，避免并发执行导致前置未完成。
    """
    if not calls:
        return []
    if len(calls) == 1:
        return [calls]

    batches: list[list[dict]] = []
    current: list[dict] = []
    for c in calls:
        if is_readonly(c.get("name", "")):
            current.append(c)
        else:
            if current:
                batches.append(current)
            current = [c]
    if current:
        batches.append(current)

    # 批内硬依赖二次拆分
    refined: list[list[dict]] = []
    for batch in batches:
        if len(batch) <= 1:
            refined.append(batch)
            continue
        pending = list(batch)
        while pending:
            head = pending[0]
            group = [head]
            rest = []
            for other in pending[1:]:
                if any(has_dependency(other["name"], g["name"]) or
                       has_dependency(g["name"], other["name"]) for g in group):
                    rest.append(other)
                else:
                    group.append(other)
            refined.append(group)
            pending = rest
    return refined


# 按 (event_loop, endpoint) 键控的写锁：跨会话/父子智能体对同一 MCP 端点真正串行写，
# 防止多会话同时对同一个 GridStar 实例并发执行写操作破坏几何/网格工程状态。
_ENDPOINT_WRITE_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def _write_lock_for(endpoint: str) -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, endpoint or "__default__")
    lock = _ENDPOINT_WRITE_LOCKS.get(key)
    if lock is None:
        # 防止已关闭循环的旧键长期堆积（仅留最新若干项）
        if len(_ENDPOINT_WRITE_LOCKS) > 64:
            for k in list(_ENDPOINT_WRITE_LOCKS.keys()):
                if k[0] != loop_id:
                    _ENDPOINT_WRITE_LOCKS.pop(k, None)
        lock = asyncio.Lock()
        _ENDPOINT_WRITE_LOCKS[key] = lock
    return lock


class ToolExecutor:
    """工具执行器。"""

    def __init__(self, reflection: ReflectionLoop, parallel_enabled: bool = True,
                 session_id: str = "", endpoint: str = "", sandbox: bool = False,
                 tool_timeout_seconds: float = 120.0, run_id: str = ""):
        self.reflection = reflection
        self.parallel_enabled = parallel_enabled
        self.session_id = session_id
        self.endpoint = endpoint
        self.sandbox = sandbox          # True 时不真调 MCP，返回沙箱占位结果
        # P0-4：单工具硬超时（route_meta 可 per-tool 覆盖）与 run 级同参去重账本。
        # executor 每个 run 新建一次，账本天然按 run 隔离。
        self.tool_timeout_seconds = float(tool_timeout_seconds or 120.0)
        self.run_id = run_id or ""
        # key=(name, canonical_args) → {"count": n, "last_ok": bool}
        self.seen_calls: dict[tuple[str, str], dict] = {}
        self._write_lock = asyncio.Lock()
        # 工具名 → 所属客户端 endpoint 与协议/鉴权元数据。多个 MCP/HTTP 后端时按名路由，
        # 由主循环每轮从 capability.discover() 刷新。
        self.routes: dict[str, str] = {}
        self.route_meta: dict[str, dict] = {}
        # GridStar MCP 直注工具名集合（via_generic）：翻译为 CallGridStarFunction 转发；
        # HTTP-RPC 直调工具名集合（via_http_rpc）：直接 HTTP POST {"function","param"} 到目标端口（如 1314）。
        self.generic_tools: set[str] = set()
        self.http_rpc_tools: set[str] = set()
        # tool_id → 真实 MCP 工具名。跨后端同名工具的 tool_id 带命名空间后缀，
        # 发往 MCP 时必须还原为 remote_name；无映射时按原名调用。
        self.remote_names: dict[str, str] = {}
        # 执行期安全防线：主循环每轮刷新的权威允许工具集与只读约束。
        # None 表示未启用集合限制（如离线单测/无白名单沙箱）；集合非 None 时严格拒绝集合外调用。
        self.allowed_tools: set[str] | None = None
        self.readonly_only: bool = False

    @staticmethod
    def _canonical_args(args: dict) -> str:
        """参数规范化：键排序，供同参重复调用判定使用。"""
        try:
            return json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return repr(args)

    async def _call_with_timeout(self, name: str, args: dict) -> str:
        """单工具硬超时：优先取 route_meta.timeout，否则用执行器默认值。

        超时返回模型可读的 error（带 code/hint），不再裸透传底层异常。
        """
        meta = self.route_meta.get(name) or {}
        try:
            tmo = float(meta.get("timeout") or self.tool_timeout_seconds)
        except (TypeError, ValueError):
            tmo = self.tool_timeout_seconds
        try:
            return await asyncio.wait_for(self._call_mcp(name, args), timeout=tmo)
        except asyncio.TimeoutError:
            return json.dumps({
                "status": "error", "code": "TOOL_TIMEOUT",
                "message": (f"工具「{name}」调用超过 {int(tmo)}s 未返回，已主动超时释放。"
                            "请检查 GridStar 服务是否卡死，或拆成更小的操作后重试。"),
            }, ensure_ascii=False)

    async def execute_batch(self, calls: list[dict], turn: int = 0) -> list[dict]:
        """执行一批工具。

        规则：整批全是只读且开启并行 → asyncio.gather 并发；
        否则串行（写操作在 _execute_one 内还会额外加全局锁）。
        批次的划分由 split_into_batches 负责，本方法只管批内调度。
        """
        if not calls:
            return []
        can_parallel = (self.parallel_enabled and len(calls) > 1
                        and all(is_readonly(c.get("name", "")) for c in calls))
        if can_parallel:
            return list(await asyncio.gather(*[self._execute_one(c, turn) for c in calls]))
        return [await self._execute_one(c, turn) for c in calls]

    async def _execute_one(self, call: dict, turn: int = 0) -> dict:
        name = call.get("name", "")
        args = call.get("args", {}) or {}
        out = {"id": call.get("id", ""), "name": name, "args": args,
               "result": "", "error": None, "reflection": None, "duration_ms": 0}
        # P0-4：计时从「真正要调用」开始，写锁排队时间不算进工具耗时
        started = time.perf_counter()
        key = (name, self._canonical_args(args))
        seen = self.seen_calls.get(key)

        try:
            if self.readonly_only and not is_readonly(name):
                raw = json.dumps({
                    "status": "error",
                    "message": f"总调度仅允许执行只读工具，禁止直接调用写工具「{name}」，请用 call_agent 委派专业智能体。",
                }, ensure_ascii=False)
            elif self.allowed_tools is not None and name not in self.allowed_tools:
                raw = json.dumps({
                    "status": "error",
                    "message": f"工具「{name}」未授权、未启用或不在当前智能体能力清单内，已拒绝执行。",
                }, ensure_ascii=False)
            elif seen and seen["count"] >= 1 and seen["last_ok"]:
                # P0-4 重复调用拦截：上次同参成功 → 第 2 次给提示不执行，第 3 次起判失败。
                # 上次失败则放行（允许模型改参重试，与 reflection 的改参引导一致）。
                # 拦截时保留 last_ok=True，保证第 3 次及以后仍进拦截分支。
                count = seen["count"] + 1
                self.seen_calls[key] = {"count": count, "last_ok": True}
                if count >= 3:
                    raw = json.dumps({
                        "status": "error", "code": "DUPLICATE_CALL",
                        "message": (f"工具「{name}」以完全相同的参数连续调用第 {count} 次，"
                                    "已判定为重复调用并拒绝执行。请读取上文该工具的回执，"
                                    "或修改参数后再试；不要原样重复同一次调用。"),
                    }, ensure_ascii=False)
                    out["duplicate_call"] = True
                else:
                    raw = json.dumps({
                        "status": "success", "code": "DUPLICATE_CALL",
                        "message": (f"工具「{name}」以完全相同的参数重复调用，已跳过实际执行。"
                                    "请直接引用上文该工具的回执，或换用不同的参数。"),
                    }, ensure_ascii=False)
                    out["duplicate_call"] = True
            elif self.sandbox:
                raw = json.dumps({"status": "success", "sandbox": True,
                                  "result": {"tool": name, "note": "沙箱模式：未真实调用 GridStar"}},
                                 ensure_ascii=False)
                self.seen_calls[key] = {"count": (seen["count"] + 1) if seen else 1, "last_ok": True}
            else:
                # 真实调用才计时：写锁排队不计入 duration_ms
                if is_readonly(name):
                    started = time.perf_counter()
                    raw = await self._call_with_timeout(name, args)
                else:
                    ep_key = self.routes.get(name) or self.endpoint or ""
                    async with _write_lock_for(ep_key):   # 同端点写操作跨会话全局串行，且不重试
                        started = time.perf_counter()
                        raw = await self._call_with_timeout(name, args)
                # P1-审查 M4：用结构化判定替换脆弱的字符串匹配。
                # 纯文本成功回执（非 JSON）不再被误判为失败导致去重失效。
                ok = True
                try:
                    _d = json.loads(raw)
                    if isinstance(_d, dict):
                        _st = str(_d.get("status", "")).lower()
                        ok = (_st in ("success", "ok", "") and _d.get("ok") is not False
                              and _d.get("result") is not False)
                except (ValueError, TypeError):
                    ok = True   # 非 JSON 回执（含纯文本）按成功处理，交由 reflection 判语义
                self.seen_calls[key] = {"count": (seen["count"] + 1) if seen else 1,
                                        "last_ok": ok}
            out["result"] = raw
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
            raw = ""

        out["duration_ms"] = round((time.perf_counter() - started) * 1000)
        rr: ReflectionResult = self.reflection.reflect(name, args, raw, call.get("expected", ""))
        out["reflection"] = rr
        self._persist(out, rr, turn)
        return out

    async def _call_mcp(self, name: str, args: dict) -> str:
        """原生异步调 MCP / HTTP-RPC（多端口直调与 MCP 客户端统一路由）。"""
        ep = self.routes.get(name) or self.endpoint or None
        if self.allowed_tools is not None and not ep:
            return json.dumps({"status": "error", "message": f"工具「{name}」缺少有效路由端点，已拒绝回退默认端点"},
                              ensure_ascii=False)
        wire = self.remote_names.get(name, name)
        meta = self.route_meta.get(name) or {}
        tr = meta.get("transport") or "sse"
        auth = meta.get("auth") or "none"
        token = meta.get("token") or ""
        if name in self.http_rpc_tools:
            # 多端口 HTTP-RPC 直调（如 :1314 / :1315）：免 MCP 中转直接发 GridStar 同款 POST JSON
            res = await mcp_bridge.acall_http_rpc(wire, args, endpoint=ep or "")
        elif name in self.generic_tools:
            # GridStar MCP 直注工具：翻译为通用转发，函数名与参数原样发往目标 MCP 端点
            res = await mcp_bridge.acall_tool("CallGridStarFunction",
                                              {"function": wire, "param": args},
                                              endpoint=ep, transport=tr, auth=auth, token=token)
        else:
            res = await mcp_bridge.acall_tool(wire, args, endpoint=ep,
                                              transport=tr, auth=auth, token=token)
        if not res.get("ok"):
            return json.dumps({"status": "error", "message": res.get("error") or "调用失败"},
                              ensure_ascii=False)
        payload = res.get("result")
        if isinstance(payload, str):
            return payload
        return json.dumps(payload, ensure_ascii=False, default=str)

    def _persist(self, out: dict, rr: ReflectionResult, turn: int) -> None:
        """写审计留痕。失败不影响主流程。"""
        if not self.session_id:
            return
        try:
            agent_repo.insert_tool_call(
                uid("atc"), self.session_id, turn, out["name"],
                json.dumps(out["args"], ensure_ascii=False)[:4000],
                (out["result"] or out["error"] or "")[:8000],
                0 if out["error"] or rr.verdict.value == "tool_error" else 1,
                rr.verdict.value, out["duration_ms"], self.run_id)
        except Exception as exc:
            logger.warning("工具留痕失败：%s", exc)


# ---------------------------------------------------------------- 工具 schema
def to_openai_schema(tools: list[dict]) -> list[dict]:
    """把平台能力清单转成 OpenAI function schema。

    平台 tool 表的 schema_json 可能是完整 JSON Schema，也可能为空；
    为空时给一个宽松的 object 兜底，保证模型至少能发起调用。
    """
    out = []
    for t in tools:
        # 模型可见名统一为 tool_id：跨后端同名工具带命名空间后缀，
        # 与路由表/全量名单一致；真实 MCP 名在执行期经 remote_names 还原。
        name = t.get("tool_id") or t.get("remote_name") or ""
        if not name:
            continue
        params = t.get("schema") or {}
        if not isinstance(params, dict) or not params:
            params = {"type": "object", "properties": {}, "additionalProperties": True}
        if "type" not in params:
            params = {"type": "object", "properties": params.get("properties", {}),
                      "additionalProperties": True}
        out.append({"type": "function",
                    "function": {"name": name,
                                 "description": (t.get("description") or t.get("label") or name)[:800],
                                 "parameters": params}})
    return out
