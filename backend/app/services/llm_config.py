"""大模型配置中心 —— 多服务商适配 + 运行时切换。

借鉴 GridStarAgent（agent/agent/config.py + llm_client/）的设计：
    - provider（连接与鉴权）与 model（具体模型）两级结构；
    - 协议白名单：openai-chat（OpenAI/vLLM/一切兼容网关）与 anthropic-messages；
    - api_key 脱敏往返：读出永远 ********，保存时 ******** 还原为库中真实值；
    - 纯 httpx 裸调，零新增依赖，内网离线可用。

与 GridStarAgent 的差异（平台化改造）：
    - 配置存 SQLite（llm_provider / llm_model 两表）而非 config.json，
      增删改即时生效，无需重启，也无需 revision 乐观锁（单进程 + 全局锁）；
    - 补了它没有的 embedding 远程模型支持（kind=embedding）；
    - .env 的 LLM_* 作为首次启动种子与最终兜底，老部署零迁移。

调用入口（其他模块只用这三个函数，不直接摸表）：
    resolve(model_id=None, kind="chat") -> {base_url, api_key, api, model, headers, model_id, label}
    list_models(kind=None, enabled_only=True) -> [...]
    redact_provider(row) -> dict（api_key 打码）

SQL 已下沉 repo/llm_repo；本层只留 httpx 裸调、鉴权头、embedding/rerank、脱敏与校验。
"""
from __future__ import annotations
import json
from ..core.db import uid, transaction
from ..core.errors import err
from ..core import config
from ..repo import llm_repo

SUPPORTED_APIS = ("openai-chat", "anthropic-messages")
MASK = "********"
LOCAL_BGE = "local-bge"          # 本地 onnx bge-small-zh-v1.5 的固定标识


# ---------------------------------------------------------------- 种子与兜底
def ensure_seed() -> None:
    """首次启动把 .env 的 LLM_* 种成默认 provider/model；已有配置则不动。"""
    if llm_repo.has_any_provider():
        return
    if not config.LLM_BASE_URL:
        return
    pid = uid("lp-")
    with transaction():
        llm_repo.seed_provider(pid, "默认服务商（.env 迁移）", config.LLM_BASE_URL,
                               config.LLM_API_KEY, "openai-chat")
        if config.LLM_MODEL:
            llm_repo.seed_model(uid("lm-"), pid, config.LLM_MODEL, config.LLM_MODEL, "chat")


def _env_fallback() -> dict:
    """库里没有任何可用配置时退回 .env（保持老行为，绝不让平台因配置空而瘫痪）。"""
    return {"base_url": config.LLM_BASE_URL, "api_key": config.LLM_API_KEY,
            "api": "openai-chat", "model": config.LLM_MODEL, "headers": {},
            "model_id": "", "label": config.LLM_MODEL + "（.env 兜底）"}


# ---------------------------------------------------------------- 解析
def resolve(model_id: str | None = None, kind: str = "chat") -> dict:
    """按 model_id 解析出完整调用参数；不传则取该 kind 的默认模型。

    返回统一结构，llm.chat / llm_stream / embed 都消费它：
        {base_url, api_key, api, model, headers, model_id, label, dimension}
    """
    ensure_seed()
    row = None
    if model_id and model_id != LOCAL_BGE:
        row = llm_repo.resolve_by_id(model_id)
        if not row:
            raise err("NOT_FOUND", f"模型不存在：{model_id}")
        if not row["enabled"] or not row["p_enabled"]:
            raise err("VALIDATION_ERROR", f"模型或其服务商已停用：{row['label'] or model_id}")
        if row["kind"] != kind:
            raise err("VALIDATION_ERROR", f"模型类型不符：{model_id} 是 {row['kind']}，需要 {kind}")
    else:
        row = llm_repo.resolve_default(kind)
    if not row:
        if kind == "chat":
            return _env_fallback()
        raise err("LLM_UNAVAILABLE", f"没有可用的 {kind} 模型，请先在工具与服务页配置")
    try:
        headers = json.loads(row.get("headers_json") or "{}")
    except Exception:
        headers = {}
    return {"base_url": (row["base_url"] or "").rstrip("/"), "api_key": row["api_key"] or "",
            "api": row["api"] or "openai-chat", "model": row["api_model"],
            "headers": headers, "model_id": row["model_id"],
            "label": row["label"] or row["api_model"], "dimension": row.get("dimension") or 0}


def list_models(kind: str | None = None, enabled_only: bool = True) -> list[dict]:
    ensure_seed()
    return llm_repo.list_model_rows(kind, enabled_only)


def list_providers(redact: bool = True) -> list[dict]:
    ensure_seed()
    rows = llm_repo.list_provider_rows()
    return [redact_provider(r) if redact else r for r in rows]


def redact_provider(row: dict) -> dict:
    """api_key 脱敏：任何读出路径都不允许明文外泄。"""
    out = dict(row)
    out["api_key"] = MASK if row.get("api_key") else ""
    try:
        out["headers"] = json.loads(row.get("headers_json") or "{}")
    except Exception:
        out["headers"] = {}
    return out


# ---------------------------------------------------------------- 鉴权与请求
def auth_headers(cfg: dict) -> dict:
    """按协议构造鉴权头（GridStarAgent providers/base.py 同款思路）。"""
    h = {"Content-Type": "application/json"}
    key = cfg.get("api_key") or ""
    if cfg.get("api") == "anthropic-messages":
        h["x-api-key"] = key
        h["anthropic-version"] = "2023-06-01"
    else:
        if key:
            h["Authorization"] = "Bearer " + key
    h.update(cfg.get("headers") or {})
    return h


def build_chat_url(base_url: str) -> str:
    """智能拼接 openai-chat 端点（单一权威，llm.py 与 agent/llm_stream.py 共用）。

    兼容三种写法：完整端点、带 /v1 的基址、不带 /v1 的裸主机。
    """
    base = (base_url or "").rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if "/v1" not in base and "/chat" not in base:
        base += "/v1"
    return base + "/chat/completions"


def build_models_url(base_url: str) -> str:
    """智能拼接 /models 发现端点（兼容完整端点、/v1 基址、裸主机）。"""
    base = (base_url or "").rstrip("/")
    if base.endswith("/models"):
        return base
    for suf in ("/chat/completions", "/embeddings", "/embed", "/rerank"):
        if base.endswith(suf):
            base = base[:-len(suf)].rstrip("/")
            break
    if "/v1" not in base and "/api" not in base:
        base += "/v1"
    return base + "/models"


def build_embed_url(base_url: str) -> str:
    """智能拼接向量化端点：兼容完整端点（/embeddings、TEI /embed、Ollama /api/embed(s)）、/v1 基址与裸主机。"""
    base = (base_url or "").rstrip("/")
    for suf in ("/embeddings", "/embed", "/api/embed", "/api/embeddings"):
        if base.endswith(suf):
            return base
    if "/v1" not in base:
        base += "/v1"
    return base + "/embeddings"


def build_rerank_url(base_url: str) -> str:
    """智能拼接重排端点：兼容完整端点（/rerank、DashScope text-rerank、/score）、/v1 基址与裸主机。"""
    base = (base_url or "").rstrip("/")
    for suf in ("/rerank", "/text-rerank", "/score"):
        if base.endswith(suf):
            return base
    return base + "/rerank"


def _alt_v1_url(url: str, leaf: str) -> str | None:
    """在 /v1/<leaf> 与 /<leaf> 之间生成备用地址，抹平 vLLM/TEI/网关版本路径差异。"""
    if url.endswith(f"/v1/{leaf}"):
        return url[:-len(f"/v1/{leaf}")] + f"/{leaf}"
    if url.endswith(f"/{leaf}") and f"/v1/{leaf}" not in url:
        return url[:-len(f"/{leaf}")] + f"/v1/{leaf}"
    return None


def _normalize_vec(vec: list) -> list[float]:
    arr = [float(x) for x in vec]
    norm = sum(x * x for x in arr) ** 0.5 or 1.0
    return [float(x / norm) for x in arr]


def clean_model(model: str, known_providers: tuple = ()) -> str:
    """去掉 provider/ 前缀，只把真正的 provider 名切掉（白名单判定）。

    无条件按第一个 "/" 切分会把 vLLM 路径式模型名 `/root/models/Qwen2.5-32B`
    误切导致 404；这里只有前缀在 known_providers 里才剥离。
    """
    if not model or "/" not in model:
        return model
    head, _, tail = model.partition("/")
    if head in known_providers and tail:
        return tail
    return model


def discover_models(provider_id: str) -> list[str]:
    """调服务商 /models 接口自动发现模型列表（openai 兼容协议）。"""
    p = llm_repo.get_provider_row(provider_id)
    if not p:
        raise err("NOT_FOUND", "服务商不存在")
    if p["api"] != "openai-chat":
        raise err("VALIDATION_ERROR", "该协议不支持自动发现，请手动填写模型名")
    cfg = {"base_url": p["base_url"].rstrip("/"), "api_key": p["api_key"],
           "api": p["api"], "headers": json.loads(p.get("headers_json") or "{}")}
    try:
        from ..core.http_pool import sync_client
        r = sync_client().get(build_models_url(cfg["base_url"]), headers=auth_headers(cfg), timeout=20)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    except Exception as exc:
        raise err("LLM_UNAVAILABLE", f"模型发现失败：{type(exc).__name__}: {exc}") from exc


def test_model(model_id: str) -> dict:
    """连通性测试：chat 发一句话，embedding 编一个词并回报维度。"""
    kind = llm_repo.model_kind(model_id)
    if kind is None:
        kind = "chat"
    cfg = resolve(model_id, kind=kind)
    import time
    t0 = time.time()
    try:
        if kind == "embedding":
            vec = embed_via_api(cfg, "连通性测试")
            dim = len(vec)
            llm_repo.set_dimension(model_id, dim)
            return {"ok": True, "kind": kind, "dimension": dim, "latency_ms": int((time.time() - t0) * 1000)}
        if kind == "mm_embedding":
            from .knowledge import mm_embed
            vec = mm_embed.embed_text("连通性测试", model_id=model_id)
            dim = len(vec)
            llm_repo.set_dimension(model_id, dim)
            return {"ok": True, "kind": kind, "dimension": dim, "latency_ms": int((time.time() - t0) * 1000)}
        if kind == "reranker":
            scores = rerank_via_api(cfg, "连通性测试", ["测试文档A", "测试文档B"])
            return {"ok": True, "kind": kind, "scores": scores, "latency_ms": int((time.time() - t0) * 1000)}
        from . import llm
        r = llm.chat([{"role": "user", "content": "回复：连通成功"}], model_id=model_id,
                     max_tokens=20, timeout=30)
        return {"ok": True, "kind": kind, "reply": r["content"][:60],
                "latency_ms": int((time.time() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "kind": kind, "error": str(exc),
                "latency_ms": int((time.time() - t0) * 1000)}


# ---------------------------------------------------------------- 远程 embedding
def _parse_embed_vectors(data, expected: int) -> list[list[float]] | None:
    """统一解析 OpenAI / TEI / Ollama 多种 embedding 响应结构。"""
    if isinstance(data, list) and data:
        if isinstance(data[0], (int, float)):
            return [_normalize_vec(data)]
        if isinstance(data[0], list):
            return [_normalize_vec(v) for v in data]
    if isinstance(data, dict):
        if isinstance(data.get("data"), list) and data["data"]:
            rows = sorted(data["data"], key=lambda x: x.get("index", 0))
            if all(isinstance(it, dict) and isinstance(it.get("embedding"), list) for it in rows):
                return [_normalize_vec(it["embedding"]) for it in rows]
        if isinstance(data.get("embeddings"), list) and data["embeddings"]:
            return [_normalize_vec(v) for v in data["embeddings"]]
        if isinstance(data.get("embedding"), list) and expected == 1:
            return [_normalize_vec(data["embedding"])]
    return None


def _post_embed(cli, cfg: dict, items: list[str]) -> list[list[float]]:
    """发送一批 embedding 请求：自动适配 OpenAI/vLLM、TEI(/embed) 与 Ollama(/api/embed(s))。"""
    url = build_embed_url(cfg["base_url"])
    hdrs = auth_headers(cfg)
    if url.endswith("/api/embeddings"):
        if len(items) != 1:
            return [_post_embed(cli, cfg, [t])[0] for t in items]
        r = cli.post(url, headers=hdrs, json={"model": cfg["model"], "prompt": items[0]}, timeout=60)
    elif url.endswith("/api/embed"):
        r = cli.post(url, headers=hdrs, json={"model": cfg["model"], "input": items if len(items) > 1 else items[0]}, timeout=60)
    elif url.endswith("/embed"):
        r = cli.post(url, headers=hdrs, json={"inputs": items if len(items) > 1 else items[0]}, timeout=60)
    else:
        payload_in = items if len(items) > 1 else items[0]
        r = cli.post(url, headers=hdrs, json={"model": cfg["model"], "input": payload_in}, timeout=60)
        # 裸主机指向 TEI 服务时，/v1/embeddings 可能 404/422 → 自动回退尝试 TEI /embed
        if r.status_code in (404, 422):
            base_no_v1 = cfg["base_url"].rstrip("/")
            if base_no_v1.endswith("/v1"):
                base_no_v1 = base_no_v1[:-3].rstrip("/")
            r_tei = cli.post(base_no_v1 + "/embed", headers=hdrs,
                             json={"inputs": payload_in}, timeout=60)
            if r_tei.status_code < 400:
                r = r_tei
    if r.status_code >= 400:
        raise err("LLM_UNAVAILABLE", f"embedding HTTP {r.status_code}: {r.text[:300]}")
    vecs = _parse_embed_vectors(r.json(), len(items))
    if not vecs or len(vecs) != len(items):
        raise err("LLM_UNAVAILABLE", f"embedding 响应格式异常：{r.text[:300]}")
    return vecs


def embed_via_api(cfg: dict, text: str) -> list[float]:
    """多协议远程 embedding（OpenAI/vLLM/TEI/Ollama）；返回归一化向量。"""
    from ..core.http_pool import sync_client
    return _post_embed(sync_client(), cfg, [text])[0]


def embed_batch_via_api(cfg: dict, texts: list[str], batch_size: int = 16) -> list[list[float]]:
    """多协议批量 embedding（复用长连接，按 batch_size 切片发送，遇网关不支持数组时自动降级单条）。"""
    if not texts:
        return []
    from ..core.http_pool import sync_client
    cli = sync_client()
    out: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        chunk = texts[start:start + batch_size]
        try:
            out.extend(_post_embed(cli, cfg, chunk))
        except Exception:
            if len(chunk) == 1:
                raise
            # 某些非标准网关不接受数组 input：退回逐条复用同一长连接
            for t in chunk:
                out.extend(_post_embed(cli, cfg, [t]))
    return out


# ---------------------------------------------------------------- 远程 reranker
def _parse_rerank_items(data) -> list[dict]:
    """统一解析 Cohere/Jina/vLLM（{results/data}）、TEI（顶层 list）与 DashScope（{output:{results}}）。"""
    if isinstance(data, list):
        results = data
    elif isinstance(data, dict):
        raw_out = data.get("output")
        out_obj = raw_out if isinstance(raw_out, dict) else {}
        results = data.get("results") or data.get("data") or out_obj.get("results") or []
    else:
        results = []
    out = [
        {"index": int(item.get("index", i)),
         "relevance_score": float(item.get("relevance_score", item.get("score", 0)))}
        for i, item in enumerate(results) if isinstance(item, dict)
    ]
    out.sort(key=lambda x: -x["relevance_score"])
    return out


def rerank_via_api(cfg: dict, query_text: str, documents: list[str], top_n: int | None = None) -> list[dict]:
    """多协议 Reranker（兼容 Cohere/Jina/vLLM/Xinference、HuggingFace TEI 与 DashScope 原生接口）。

    返回：[{index, relevance_score}] 按分数降序。
    """
    from ..core.http_pool import sync_client
    cli = sync_client()
    hdrs = auth_headers(cfg)
    url = build_rerank_url(cfg["base_url"])

    # 1) 阿里云 DashScope 原生 text-rerank 协议
    if "dashscope" in url.lower() and "text-rerank" in url.lower():
        body: dict = {
            "model": cfg["model"],
            "input": {"query": query_text, "documents": documents},
            "parameters": {"return_documents": False, "top_n": top_n or len(documents)},
        }
        r = cli.post(url, headers=hdrs, json=body, timeout=60)
        if r.status_code >= 400:
            raise err("LLM_UNAVAILABLE", f"rerank HTTP {r.status_code}: {r.text[:300]}")
        return _parse_rerank_items(r.json())

    # 2) 标准 Cohere / Jina / vLLM / Xinference /rerank（404 时自动在 /rerank ↔ /v1/rerank 之间切换重试）
    body = {"model": cfg["model"], "query": query_text, "documents": documents}
    if top_n:
        body["top_n"] = top_n
    r = cli.post(url, headers=hdrs, json=body, timeout=60)
    if r.status_code == 404:
        alt = _alt_v1_url(url, "rerank")
        if alt:
            r2 = cli.post(alt, headers=hdrs, json=body, timeout=60)
            if r2.status_code != 404:
                r, url = r2, alt

    # 3) TEI /rerank 协议自动兜底（TEI 要求 {query, texts} 而非 documents，标准请求会返 422/400）
    if r.status_code in (400, 422):
        tei_body: dict = {"query": query_text, "texts": documents, "truncate": True}
        r_tei = cli.post(url, headers=hdrs, json=tei_body, timeout=60)
        if r_tei.status_code < 400:
            r = r_tei

    if r.status_code >= 400:
        raise err("LLM_UNAVAILABLE", f"rerank HTTP {r.status_code}: {r.text[:300]}")
    out = _parse_rerank_items(r.json())
    return out[:top_n] if top_n else out


# ---------------------------------------------------------------- 写操作（供 API 层）
def save_provider(body: dict, provider_id: str | None = None) -> str:
    pid = provider_id or uid("lp-")
    old = llm_repo.get_provider_row(pid) if provider_id else None
    if provider_id and not old:
        raise err("NOT_FOUND", "服务商不存在")
    api = body.get("api") or (old["api"] if old else "openai-chat")
    if api not in SUPPORTED_APIS:
        raise err("VALIDATION_ERROR", f"不支持的协议：{api}（可选 {'/'.join(SUPPORTED_APIS)}）")
    raw_url = body.get("base_url") if "base_url" in body else (old["base_url"] if old else "")
    if not raw_url:
        raise err("VALIDATION_ERROR", "base_url 必填")
    if "headers" in body:
        headers = body.get("headers") or {}
        if not isinstance(headers, dict):
            raise err("VALIDATION_ERROR", "headers 必须是对象")
        headers_json = json.dumps(headers, ensure_ascii=False)
    else:
        headers_json = (old.get("headers_json") if old else None) or "{}"
    # 脱敏还原：前端回传 ******** 或 PATCH 未传 api_key 时保留库中真值
    if "api_key" in body:
        key = body.get("api_key", "")
        if key == MASK:
            key = old["api_key"] if old else ""
    else:
        key = old["api_key"] if old else ""
    base_url = str(raw_url).rstrip("/")
    with transaction():
        if old:
            llm_repo.update_provider(pid, body.get("name", old["name"]), base_url, key, api,
                                     headers_json, int(body.get("enabled", old["enabled"])))
        else:
            llm_repo.insert_provider(pid, body.get("name", "新服务商"), base_url, key, api,
                                     headers_json, int(body.get("enabled", 1)))
        if body.get("is_default"):
            llm_repo.clear_default_provider()
            llm_repo.set_default_provider(pid)
    return pid


def save_model(body: dict, model_id: str | None = None) -> str:
    if not body.get("provider_id"):
        raise err("VALIDATION_ERROR", "provider_id 必填")
    if not llm_repo.provider_exists(body["provider_id"]):
        raise err("NOT_FOUND", "服务商不存在")
    if not body.get("api_model"):
        raise err("VALIDATION_ERROR", "api_model（服务商侧模型名）必填")
    kind = body.get("kind", "chat")
    if kind not in ("chat", "embedding", "reranker", "mm_embedding"):
        raise err("VALIDATION_ERROR", "kind 只能是 chat / embedding / reranker / mm_embedding")
    mid = model_id or uid("lm-")
    old = llm_repo.get_model_row(mid) if model_id else None
    if model_id and not old:
        raise err("NOT_FOUND", "模型不存在")
    with transaction():
        if old:
            llm_repo.update_model(mid, body["provider_id"], body["api_model"], body.get("label", old["label"]),
                                  kind, int(body.get("dimension", old["dimension"] or 0)),
                                  int(body.get("context_window", old["context_window"] or 0)),
                                  int(body.get("enabled", old["enabled"])))
        else:
            llm_repo.insert_model(mid, body["provider_id"], body["api_model"], body.get("label", body["api_model"]),
                                  kind, int(body.get("dimension", 0)), int(body.get("context_window", 0)),
                                  int(body.get("enabled", 1)))
        if body.get("is_default"):
            llm_repo.clear_default_model(kind)
            llm_repo.set_default_model(mid)
    return mid


def delete_model(model_id: str) -> None:
    m = llm_repo.get_model_row(model_id)
    if not m:
        raise err("NOT_FOUND", "模型不存在")
    used = llm_repo.model_used_by_library_embed(model_id)
    if used:
        raise err("VALIDATION_ERROR", f"该向量模型正被知识库 {used['library_id']} 使用，先改库配置再删")
    used_rr = llm_repo.model_used_by_library_rerank(model_id)
    if used_rr:
        raise err("VALIDATION_ERROR", f"该 Reranker 正被知识库 {used_rr['library_id']} 使用，先改库配置再删")
    used_agent = llm_repo.model_used_by_agent(model_id)
    if used_agent:
        raise err("VALIDATION_ERROR", f"该模型正被智能体 {used_agent['agent_id']} 绑定，先解绑再删")
    used_mm = llm_repo.model_used_by_mm_kb(model_id)
    if used_mm:
        raise err("VALIDATION_ERROR", f"该多模态向量模型已被多模态样本 #{used_mm['item_id']} 使用，先清理相关样本再删")
    llm_repo.delete_model_row(model_id)


def delete_provider(provider_id: str) -> None:
    if not llm_repo.provider_exists(provider_id):
        raise err("NOT_FOUND", "服务商不存在")
    if llm_repo.provider_has_models(provider_id):
        raise err("VALIDATION_ERROR", "该服务商下还有模型，先删除或迁移模型")
    llm_repo.delete_provider_row(provider_id)
