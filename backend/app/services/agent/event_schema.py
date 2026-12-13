"""智能体流式事件共享 schema（v3.33）——后端发射器与前端管道的单一事实源。

README「事件 → 管道动作契约（16 类）」的类型化落地：
- ``AgentEventType``：全部事件名枚举（16 类管道契约 + ``usage`` 内部计量
  + ``reasoning_chunk`` 思维链增量）。
- ``PIPELINE_CONTRACT``：前端 flow-pipeline.js 必须处理的 16 类。
- 各 ``*Event`` 模型：按发射器实际载荷建模；``extra="allow"`` 容忍发射器
  附加字段（如 B3 补的 turn、B2 done 帧带的 message），**不改变任何发射行为**。
- ``parse_event``：把一条原始事件 dict 解析为类型化模型（测试/回放/未来前端 typing 用）。

本模块只读不改：loop.py / llm_stream.py / agent_mode.py 的发射逻辑零改动。
契约漂移由 tests/event_schema_check.py 静态扫描双向锁定
（后端发射名 ⊆ 枚举；前端 case 覆盖 ⊇ 16 类契约）。
"""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict


class AgentEventType(StrEnum):
    SESSION = "session"                # 建容器（会话/沙箱/路线/智能体）
    CAPABILITIES = "capabilities"      # 工具数徽标
    KNOWLEDGE = "knowledge"            # 虚线知识节点
    PLAN_UPDATE = "plan_update"        # 计划条
    TOOL_CALL = "tool_call"            # 新增运行中节点 + 流动连线
    TOOL_RESULT = "tool_result"        # 落终态与耗时
    REFLECTION = "reflection"          # 失败归因
    AGENT_CALL = "agent_call"          # 子智能体节点
    AGENT_RESULT = "agent_result"      # 子智能体终态
    SUB_EVENT = "sub_event"            # 子智能体内部事件透传
    SKILL = "skill"                    # 虚线 Skill 节点
    ASK_USER = "ask_user"              # 暂停 + 选项卡
    WARNING = "warning"                # 黄条
    ERROR = "error"                    # 红条
    TEXT_CHUNK = "text_chunk"          # 正文气泡
    REASONING_CHUNK = "reasoning_chunk"  # 思维链增量（DeepSeek-R1 等；管道不渲染，聊天页消费）
    DONE = "done"                      # 撤流动 + 折叠摘要
    USAGE = "usage"                    # 内部 token 计量（loop 消费，不入管道）


#: 前端管道必须处理的 16 类（README v3.27 契约，usage 为内部事件不在其列）
PIPELINE_CONTRACT: frozenset[str] = frozenset({
    AgentEventType.SESSION, AgentEventType.CAPABILITIES, AgentEventType.KNOWLEDGE,
    AgentEventType.PLAN_UPDATE, AgentEventType.TOOL_CALL, AgentEventType.TOOL_RESULT,
    AgentEventType.REFLECTION, AgentEventType.AGENT_CALL, AgentEventType.AGENT_RESULT,
    AgentEventType.SUB_EVENT, AgentEventType.SKILL, AgentEventType.ASK_USER,
    AgentEventType.WARNING, AgentEventType.ERROR, AgentEventType.TEXT_CHUNK,
    AgentEventType.DONE,
})


class _Ev(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str


class SessionEvent(_Ev):
    session_id: str = ""
    sandbox: bool | str = False
    route: str = "agent"
    user_seq: int | None = None
    agent_id: str = ""
    agent_name: str = ""


class CapabilitiesEvent(_Ev):
    tool_total: int = 0
    remote_total: int = 0
    exposed: int = 0
    skills: list[str] = []
    agent: str = ""


class KnowledgeEvent(_Ev):
    groups: dict[str, int] = {}


class PlanUpdateEvent(_Ev):
    plan: dict[str, Any] | None = None
    message: str | None = None
    node_id: str | None = None


class ToolCallEvent(_Ev):
    id: str = ""
    name: str = ""
    args: dict[str, Any] = {}
    truncated_args: bool = False
    turn: int | None = None


class ToolResultEvent(_Ev):
    id: str = ""
    name: str = ""
    args: dict[str, Any] = {}
    result: str = ""
    error: str | None = None
    duration_ms: int = 0
    verdict: str = "success"
    turn: int | None = None


class ReflectionEvent(_Ev):
    verdict: str = ""
    summary: str = ""
    root_cause: str = ""
    suggestions: list[str] = []


class AgentCallEvent(_Ev):
    id: str = ""
    agent_id: str = ""
    agent_name: str = ""
    task: str = ""
    turn: int | None = None


class AgentResultEvent(_Ev):
    id: str = ""
    agent_id: str = ""
    ok: bool = False
    answer: str = ""
    turns: int = 0
    session_id: str = ""
    duration_ms: int = 0


class SubEvent(_Ev):
    call_id: str = ""
    agent_id: str = ""
    agent_name: str = ""
    event: dict[str, Any] = {}


class SkillEvent(_Ev):
    """多变体：命中（skill_id/name/content/steps）或各类拒绝消息（message）。"""
    skill_id: str | None = None
    name: str | None = None
    message: str | None = None
    path: str | None = None


class AskUserEvent(_Ev):
    id: str = ""
    question: str = ""
    options: list[str] = []


class WarningEvent(_Ev):
    message: str = ""
    plan: dict[str, Any] | None = None


class ErrorEvent(_Ev):
    code: str = ""
    message: str = ""
    detail: str | None = None
    retryable: bool = False


class TextChunkEvent(_Ev):
    delta: str = ""


class ReasoningChunkEvent(_Ev):
    delta: str = ""


class DoneEvent(_Ev):
    stop_reason: str = ""
    turns: int | None = None
    usage: dict[str, int] | None = None
    elapsed_ms: int | None = None
    plan: dict[str, Any] | None = None
    message: dict[str, Any] | None = None   # B2：与 chat 同构的落库消息


class UsageEvent(_Ev):
    input: int = 0
    output: int = 0


_MODELS: dict[str, type[_Ev]] = {
    AgentEventType.SESSION: SessionEvent,
    AgentEventType.CAPABILITIES: CapabilitiesEvent,
    AgentEventType.KNOWLEDGE: KnowledgeEvent,
    AgentEventType.PLAN_UPDATE: PlanUpdateEvent,
    AgentEventType.TOOL_CALL: ToolCallEvent,
    AgentEventType.TOOL_RESULT: ToolResultEvent,
    AgentEventType.REFLECTION: ReflectionEvent,
    AgentEventType.AGENT_CALL: AgentCallEvent,
    AgentEventType.AGENT_RESULT: AgentResultEvent,
    AgentEventType.SUB_EVENT: SubEvent,
    AgentEventType.SKILL: SkillEvent,
    AgentEventType.ASK_USER: AskUserEvent,
    AgentEventType.WARNING: WarningEvent,
    AgentEventType.ERROR: ErrorEvent,
    AgentEventType.TEXT_CHUNK: TextChunkEvent,
    AgentEventType.REASONING_CHUNK: ReasoningChunkEvent,
    AgentEventType.DONE: DoneEvent,
    AgentEventType.USAGE: UsageEvent,
}


def parse_event(ev: dict) -> _Ev:
    """按 type 分派到类型化模型；未登记类型抛 ValueError（契约漂移即失败）。"""
    t = ev.get("type", "")
    model = _MODELS.get(t)
    if model is None:
        raise ValueError(f"未登记的事件类型：{t!r}")
    return model.model_validate(ev)
