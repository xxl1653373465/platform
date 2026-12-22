"""流式 LLM 客户端（支持 OpenAI 原生 function-calling）。

移植自 DeepAgent/deep_agent/llm.py，改动点：
1. 配置默认值改读平台 core.config（LLM_BASE_URL / LLM_API_KEY / LLM_MODEL），
   不再由调用方每次传三个参数；仍允许显式覆盖，便于多 Provider 切换。
2. 删除原 estimate_tokens()（全仓无调用点的死代码）。
3. 保留原有的关键工程细节：流式 tool_calls 按 index 聚合、reasoning 扩展字段兼容、
   429/5xx 指数退避重试、finish_reason=length 告警。

为什么不用 openai SDK：内网离线环境依赖越少越好，httpx 已是平台既有依赖。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import AsyncIterator

import httpx

from .. import llm_config
from ...core.config import LLM_BASE_URL, LLM_API_KEY, LLM_MODEL

logger = logging.getLogger(__name__)


async def stream_chat(
    messages: list,
    tools: list | None = None,
    system_prompt: str = "",
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    model_id: str | None = None,
    extra_headers: dict | None = None,
    max_tokens: int = 4096,
    temperature: float = 0.0,
    timeout: float = 120.0,
    known_providers: tuple = (),
    enable_thinking: bool = False,
) -> AsyncIterator[dict]:
    """SSE 流式调用 OpenAI 兼容的 Chat Completions 接口。

    Args:
        messages: 对话历史，role 序列必须合法（assistant.tool_calls 后须跟 tool 消息）
        tools: OpenAI function schema 列表，形如
               [{"type":"function","function":{"name","description","parameters"}}]
        system_prompt: 系统提示词，会被放在 messages 最前面
        base_url/api_key/model: 不传则用平台 .env 配置

    Yields:
        {"type":"text_chunk","delta":str}          正文增量
        {"type":"reasoning_chunk","delta":str}     思维链增量（DeepSeek-R1 等）
        {"type":"tool_call","id","name","args","truncated_args"}  一次完整工具调用
        {"type":"warning","message":str}           截断等非致命告警
        {"type":"usage","input","output","total"}  token 用量
        {"type":"done","stop_reason":str}          本次请求结束
        {"type":"error","message","retryable"}     失败
    """
    # 配置优先级：显式参数 > 配置中心 model_id > 配置中心默认 > .env 兜底。
    # 显式三参齐全时完全不查库（冒烟测试 FakeLLM 依赖此行为）。
    if base_url is None and api_key is None and model is None:
        cfg = llm_config.resolve(model_id, kind="chat")
        base_url = cfg["base_url"]
        api_key = cfg["api_key"]
        model = cfg["model"]
        extra_headers = {**(cfg.get("headers") or {}), **(extra_headers or {})}
    base_url = base_url or LLM_BASE_URL
    api_key = LLM_API_KEY if api_key is None else api_key
    api_model = llm_config.clean_model(model or LLM_MODEL, known_providers)

    body: dict = {
        "model": api_model,
        "messages": [],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        "enable_thinking": bool(enable_thinking),
    }
    if system_prompt:
        body["messages"].append({"role": "system", "content": system_prompt})
    body["messages"].extend(messages)

    if tools:
        body["tools"] = [
            {"type": "function",
             "function": {"name": t["function"]["name"],
                          "description": t["function"].get("description", ""),
                          "parameters": t["function"].get("parameters", {})}}
            for t in tools
        ]
        body["tool_choice"] = "auto"

    # 鉴权头统一走 llm_config.auth_headers（单一权威）。llm_stream 仅 OpenAI 协议，
    # 固定 api="openai-chat" 保 Bearer 语义；Accept 先置，extra_headers 仍可覆盖（同原顺序）。
    headers = {"Accept": "text/event-stream"}
    headers.update(llm_config.auth_headers(
        {"api": "openai-chat", "api_key": api_key, "headers": extra_headers or {}}))

    url = llm_config.build_chat_url(base_url)
    logger.info("LLM 请求 %s 模型=%s 消息=%d 工具=%d",
                url, api_model, len(body["messages"]), len(tools or []))

    retry_count = 0
    max_retries = 2

    while retry_count <= max_retries:
        # 每次重试必须重置流式聚合态，防止中途断流重连后新旧工具参数片段拼接成非法 JSON
        tool_states: dict[int, dict] = {}      # index → {id, name, args_raw}
        usage_info = {"input": 0, "output": 0, "total": 0}
        stop_reason = "stop"
        try:
            from contextlib import nullcontext
            from ...core import http_pool
            async with nullcontext(http_pool.async_client()) as client:
                async with client.stream("POST", url, json=body, headers=headers,
                                         timeout=httpx.Timeout(timeout, connect=30.0)) as response:
                    if response.status_code >= 400:
                        error_body = (await response.aread()).decode("utf-8", "replace")[:800]
                        logger.error("LLM HTTP %s: %s", response.status_code, error_body)
                        low_err = error_body.lower()
                        if (response.status_code == 400 and "enable_thinking" in body
                                and ("enable_thinking" in low_err or "extra_forbidden" in low_err or "unknown" in low_err or "unrecognized" in low_err)):
                            body.pop("enable_thinking", None)
                            continue
                        if response.status_code in (400, 422) and ("image_url" in low_err or "multimodal" in low_err or "vision" in low_err or "content" in low_err):
                            from ..document_loader import flatten_multimodal_messages
                            flat_msgs, changed = flatten_multimodal_messages(body["messages"])
                            if changed:
                                body["messages"] = flat_msgs
                                yield {"type": "warning", "message": "当前模型不支持视觉图片直读，已自动降级为文本描述继续执行"}
                                continue
                        if retry_count < max_retries and response.status_code in {429, 500, 502, 503, 504}:
                            retry_count += 1
                            await asyncio.sleep(min(2 ** retry_count, 30))
                            continue
                        yield {"type": "error",
                               "message": f"LLM 返回 HTTP {response.status_code}:\n{error_body}",
                               "retryable": False}
                        return

                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                        except (json.JSONDecodeError, ValueError):
                            continue

                        choices = data.get("choices", [])
                        if not choices:
                            # stream_options.include_usage 时 usage 单独一帧，choices 为空
                            if "usage" in data:
                                u = data["usage"] or {}
                                usage_info["input"] = u.get("prompt_tokens", 0)
                                usage_info["output"] = u.get("completion_tokens", 0)
                                usage_info["total"] = u.get("total_tokens", 0)
                            continue

                        choice = choices[0]
                        delta = choice.get("delta", {}) or {}

                        reasoning = (delta.get("reasoning_content") or delta.get("thinking")
                                     or delta.get("reasoning_text"))
                        if reasoning:
                            yield {"type": "reasoning_chunk", "delta": reasoning}

                        content = delta.get("content")
                        if content:
                            yield {"type": "text_chunk", "delta": content}

                        # 流式工具调用是分片下发的：同一个 index 的 arguments 要累加。
                        # 这是 OpenAI 流式协议最容易写错的地方，务必按 index 聚合。
                        for tc_delta in delta.get("tool_calls", []) or []:
                            idx = tc_delta.get("index", 0)
                            if idx not in tool_states:
                                tool_states[idx] = {"id": tc_delta.get("id", ""),
                                                    "name": (tc_delta.get("function") or {}).get("name", ""),
                                                    "args_raw": ""}
                            state = tool_states[idx]
                            if not state["id"] and tc_delta.get("id"):
                                state["id"] = tc_delta["id"]
                            fn = tc_delta.get("function") or {}
                            if not state["name"] and fn.get("name"):
                                state["name"] = fn["name"]
                            if fn.get("arguments"):
                                state["args_raw"] += fn["arguments"]

                        finish_reason = choice.get("finish_reason")
                        if finish_reason:
                            stop_reason = finish_reason
                            if finish_reason == "length":
                                yield {"type": "warning", "message": "模型输出被截断（达到 max_tokens 限制）"}

                    # 流结束：把累积的工具调用一次性吐出
                    for idx in sorted(tool_states.keys()):
                        state = tool_states[idx]
                        truncated = False
                        try:
                            args = json.loads(state["args_raw"] or "{}")
                            if not isinstance(args, dict):
                                args = {}
                        except (json.JSONDecodeError, ValueError):
                            logger.warning("工具参数解析失败（疑似截断）：%s", state["args_raw"][:200])
                            args, truncated = {}, True
                        yield {"type": "tool_call",
                               "id": state["id"] or f"call_{idx}",
                               "name": state["name"] or "unknown",
                               "args": args,
                               "truncated_args": truncated}

                    yield {"type": "usage", **usage_info}
                    yield {"type": "done", "stop_reason": stop_reason}
                    return

        except httpx.TransportError as exc:
            if retry_count < max_retries:
                retry_count += 1
                logger.warning("LLM 网络错误，重试 %d：%s", retry_count, exc)
                await asyncio.sleep(min(2 ** retry_count, 30))
                continue
            yield {"type": "error", "message": str(exc), "retryable": True}
            return
        except Exception as exc:
            yield {"type": "error", "message": f"{type(exc).__name__}: {exc}", "retryable": False}
            return
