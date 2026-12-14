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
                 session_id: str = "", endpoint: str = "", sandbox: bool = False):
        self.reflection = reflection
        self.parallel_enabled = parallel_enabled
        self.session_id = session_id
        self.endpoint = endpoint
        self.sandbox = sandbox          # True 时不真调 MCP，返回沙箱占位结果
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
        started = time.perf_counter()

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
            elif self.sandbox:
                raw = json.dumps({"status": "success", "sandbox": True,
                                  "result": {"tool": name, "note": "沙箱模式：未真实调用 GridStar"}},
                                 ensure_ascii=False)
            elif is_readonly(name):
                raw = await self._call_mcp(name, args)
            else:
                ep_key = self.routes.get(name) or self.endpoint or ""
                async with _write_lock_for(ep_key):   # 同端点写操作跨会话全局串行，且不重试
                    raw = await self._call_mcp(name, args)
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
                rr.verdict.value, out["duration_ms"])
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
