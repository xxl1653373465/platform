from __future__ import annotations
import json
import time
from ..core.errors import err
from ..core.http_pool import sync_client
from . import llm_config


def _rejects_thinking_param(status_code: int, detail: str) -> bool:
    if status_code != 400:
        return False
    low = (detail or "").lower()
    return "enable_thinking" in low or "extra_forbidden" in low or "unrecognized" in low or "unknown" in low


def _rejects_multimodal(status_code: int, detail: str) -> bool:
    if status_code not in (400, 422):
        return False
    low = (detail or "").lower()
    return any(k in low for k in ("image_url", "multimodal", "vision", "content", "array", "list"))


def chat(messages: list[dict], *, model: str | None = None, model_id: str | None = None,
         temperature: float = 0.3, max_tokens: int = 1200, timeout: float = 90.0,
         json_mode: bool = False, enable_thinking: bool | None = False) -> dict:
    """统一对话入口。

    model_id：平台配置中心的模型 id（推荐，对话选模型走这里）；
    model：兼容旧调用方，直接给服务商侧模型名（用默认 provider 发）。
    两者都不传 → 配置中心默认 chat 模型 → .env 兜底。
    enable_thinking：默认 False（避免 Qwen/DeepSeek 等思考型模型在辅助调用与常规问答时产生 10-25s 隐藏思考延迟）。
    """
    cfg = llm_config.resolve(model_id, kind="chat")
    if not cfg["api_key"] and cfg["api"] == "openai-chat" and "Authorization" not in cfg["headers"]:
        # 本地 vLLM 等无鉴权网关允许空 key；有 headers 自定义鉴权也放行
        if cfg["base_url"].startswith("https://"):
            raise err("LLM_UNAVAILABLE", "该服务商未配置 api_key")
    api_model = model or cfg["model"]
    started = time.time()
    if cfg["api"] == "anthropic-messages":
        return _anthropic(cfg, messages, api_model, temperature, max_tokens, timeout, started)
    url = llm_config.build_chat_url(cfg["base_url"])
    body: dict = {"model": api_model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if enable_thinking is not None:
        body["enable_thinking"] = bool(enable_thinking)
    try:
        r = sync_client().post(url, headers=llm_config.auth_headers(cfg), json=body, timeout=timeout)
        if _rejects_thinking_param(r.status_code, r.text) and "enable_thinking" in body:
            body.pop("enable_thinking", None)
            r = sync_client().post(url, headers=llm_config.auth_headers(cfg), json=body, timeout=timeout)
        if _rejects_multimodal(r.status_code, r.text):
            from .document_loader import flatten_multimodal_messages
            flat_msgs, changed = flatten_multimodal_messages(body["messages"])
            if changed:
                body["messages"] = flat_msgs
                r = sync_client().post(url, headers=llm_config.auth_headers(cfg), json=body, timeout=timeout)
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"LLM 请求异常：{type(exc).__name__}: {exc}") from exc
    if r.status_code >= 400:
        raise err("LLM_UNAVAILABLE", f"LLM HTTP {r.status_code}: {r.text[:500]}")
    try:
        data = r.json()
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise err("LLM_UNAVAILABLE", f"LLM 响应格式异常：{r.text[:300]}") from None
    return {"content": content, "model": data.get("model", api_model),
            "model_id": cfg["model_id"], "label": cfg["label"],
            "usage": data.get("usage", {}), "latency_ms": int((time.time() - started) * 1000)}


def chat_stream(messages: list[dict], *, model_id: str | None = None,
                temperature: float = 0.3, max_tokens: int = 1200, timeout: float = 90.0,
                enable_thinking: bool | None = False):
    """流式对话：逐块 yield 思考/正文增量文本，最后 yield 一条汇总。

    yield 的三种事件（调用方按 kind 分流）：
      {"kind":"reasoning","text":"..."}                  —— 深度思考增量（开启思考时）
      {"kind":"delta","text":"..."}                      —— 正文增量片段
      {"kind":"done","content":全文,"model":...,"usage":...,"latency_ms":...}

    解耦说明：配置解析/鉴权与 chat() 共用 llm_config.resolve + auth_headers，
    只是把「一次性 POST 取 json」换成「stream=True 逐行读 SSE」。
    老 chat() 一行没改，非流式调用方（判定器/摘要/Agent 循环）完全不受影响。

    降级：若网关不支持 stream（返回非 SSE），自动整段读出后一次性 yield，
    保证前端在任何 provider 下都能拿到回答，不会白屏卡住。
    """
    cfg = llm_config.resolve(model_id, kind="chat")
    if not cfg["api_key"] and cfg["api"] == "openai-chat" and "Authorization" not in cfg["headers"]:
        if cfg["base_url"].startswith("https://"):
            raise err("LLM_UNAVAILABLE", "该服务商未配置 api_key")
    api_model = cfg["model"]
    started = time.time()
    # Anthropic 协议的 SSE 事件名不同，这里统一归一成 delta
    anthropic = cfg["api"] == "anthropic-messages"
    if anthropic:
        system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
        msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") != "system"]
        url = cfg["base_url"] + "/messages"
        body = {"model": api_model, "messages": msgs, "max_tokens": max_tokens,
                "temperature": temperature, "stream": True}
        if system:
            body["system"] = system
    else:
        url = llm_config.build_chat_url(cfg["base_url"])
        body = {"model": api_model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens, "stream": True}
        if enable_thinking is not None:
            body["enable_thinking"] = bool(enable_thinking)
    buf: list[str] = []
    usage: dict = {}
    model_name = api_model
    try:
        for _attempt in range(2):
            retry_without_thinking = False
            with sync_client().stream("POST", url, headers=llm_config.auth_headers(cfg), json=body, timeout=timeout) as r:
                if r.status_code >= 400:
                    detail = r.read().decode("utf-8", errors="ignore")[:500]
                    if _attempt == 0 and "enable_thinking" in body and _rejects_thinking_param(r.status_code, detail):
                        body.pop("enable_thinking", None)
                        retry_without_thinking = True
                    elif _attempt == 0 and _rejects_multimodal(r.status_code, detail):
                        from .document_loader import flatten_multimodal_messages
                        flat_msgs, changed = flatten_multimodal_messages(body["messages"])
                        if changed:
                            body["messages"] = flat_msgs
                            retry_without_thinking = True
                        else:
                            raise err("LLM_UNAVAILABLE", f"LLM HTTP {r.status_code}: {detail}")
                    else:
                        raise err("LLM_UNAVAILABLE", f"LLM HTTP {r.status_code}: {detail}")
                if not retry_without_thinking:
                    ctype = (r.headers.get("content-type") or "").lower()
                    if "event-stream" not in ctype:
                        # 网关忽略 stream 参数：整段返回，退化成一次性输出
                        data = json.loads(r.read().decode("utf-8", errors="ignore"))
                        if anthropic:
                            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                        else:
                            text = data["choices"][0]["message"]["content"]
                        if text:
                            buf.append(text)
                            yield {"kind": "delta", "text": text}
                        usage = data.get("usage", {}) or {}
                        model_name = data.get("model", api_model)
                    else:
                        for line in r.iter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            payload = line[5:].strip()
                            if payload == "[DONE]":
                                break
                            try:
                                d = json.loads(payload)
                            except Exception:
                                continue
                            piece = ""
                            r_piece = ""
                            if anthropic:
                                if d.get("type") == "content_block_delta":
                                    piece = (d.get("delta") or {}).get("text", "")
                                if d.get("type") == "message_delta":
                                    usage = d.get("usage", usage) or usage
                            else:
                                for ch in d.get("choices") or []:
                                    dl = ch.get("delta") or {}
                                    r_piece += (dl.get("reasoning_content") or dl.get("thinking") or dl.get("reasoning_text") or "")
                                    piece += dl.get("content") or ""
                                if d.get("usage"):
                                    usage = d["usage"]
                                model_name = d.get("model", model_name)
                            if r_piece:
                                yield {"kind": "reasoning", "text": r_piece}
                            if piece:
                                buf.append(piece)
                                yield {"kind": "delta", "text": piece}
            if not retry_without_thinking:
                break
    except Exception as exc:
        if isinstance(exc, Exception) and getattr(exc, "code", "") == "LLM_UNAVAILABLE":
            raise
        raise err("LLM_UNAVAILABLE", f"LLM 流式请求异常：{type(exc).__name__}: {exc}") from exc
    yield {"kind": "done", "content": "".join(buf), "model": model_name,
           "model_id": cfg["model_id"], "label": cfg["label"], "usage": usage,
           "latency_ms": int((time.time() - started) * 1000)}


def _anthropic(cfg: dict, messages: list[dict], api_model: str, temperature: float,
               max_tokens: int, timeout: float, started: float) -> dict:
    """Anthropic messages 协议：system 单独提出来，其余 messages 直传。"""
    system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
    msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") != "system"]
    body = {"model": api_model, "messages": msgs, "max_tokens": max_tokens, "temperature": temperature}
    if system:
        body["system"] = system
    try:
        r = sync_client().post(cfg["base_url"] + "/messages", headers=llm_config.auth_headers(cfg), json=body, timeout=timeout)
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"LLM 请求异常：{type(exc).__name__}: {exc}") from exc
    if r.status_code >= 400:
        raise err("LLM_UNAVAILABLE", f"LLM HTTP {r.status_code}: {r.text[:500]}")
    data = r.json()
    content = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    usage = data.get("usage", {})
    return {"content": content, "model": data.get("model", api_model),
            "model_id": cfg["model_id"], "label": cfg["label"],
            "usage": {"prompt_tokens": usage.get("input_tokens", 0),
                      "completion_tokens": usage.get("output_tokens", 0)},
            "latency_ms": int((time.time() - started) * 1000)}


def models() -> list[str]:
    """默认服务商的模型列表（兼容旧调用方；新代码用 llm_config.discover_models）。"""
    cfg = llm_config.resolve(None, kind="chat")
    if not cfg["api_key"] and cfg["base_url"].startswith("https://"):
        return []
    try:
        r = sync_client().get(llm_config.build_models_url(cfg["base_url"]),
                              headers=llm_config.auth_headers(cfg), timeout=20)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    except Exception:
        return []
