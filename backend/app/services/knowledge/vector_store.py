from __future__ import annotations
import hashlib, json, os, re, threading, time
from ...core.config import MILVUS_DB, COLLECTION
from .embed import embed, embed_many, dimension

_lock = threading.RLock()
_client = None
_error = ""
_next_retry = 0.0   # worker 启动失败/崩溃后的重拉退避截止（monotonic）
# 已确认存在的 collection 名（含按维度派生的多模型 collection）
_ready: set[str] = set()

# 可注入替代实现（离线回归 / 沙箱演示用，见 fake_vector_store.py）。
# None = 真实 Milvus Lite。注入后所有公开函数直接委托，不触碰 pymilvus/onnx，
# Milvus 的 gRPC keepalive 崩溃因此与测试彻底隔离。
_backend = None


def set_backend(backend) -> None:
    """注入替代向量后端；传 None 恢复真实 Milvus。

    backend 需实现：available()/last_error()/upsert()/delete()/search()/status()，
    签名与本模块同名函数一致。search_multi 构建在 search 之上，自动生效。
    """
    global _backend
    _backend = backend


_COLLECTION_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _sanitize_model_tag(model_id: str) -> str:
    """将任意 model_id 转为合法 Milvus 标识符片段（仅字母/数字/下划线 + 8 位摘要防碰撞）。"""
    raw = (model_id or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_") or "m"
    digest = hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:16]}_{digest}"


def _set_error(msg: str) -> None:
    global _error
    with _lock:
        _error = msg


def _collection_for(model_id: str | None, dim: int) -> str:
    """向量空间隔离：不同 embedding 模型的向量绝不混进同一 collection。

    本地 bge（512 维）沿用原 COLLECTION，老数据零迁移；
    远程模型派生 `<COLLECTION>_d<dim>_<合法清洗标识_hash8>`，同模型同维度复用且满足 Milvus 命名规范。
    """
    if not model_id or model_id == "local-bge":
        return COLLECTION
    name = f"{COLLECTION}_d{int(dim)}_{_sanitize_model_tag(model_id)}"
    assert _COLLECTION_RE.match(name), f"illegal collection name: {name}"
    return name


def _ensure_collection_loaded(collection_name: str, dim: int):
    """在锁内确保隔离 worker 进程存活且目标 collection 已建表并加载（不做外部网络探测）。"""
    global _client, _error, _next_retry
    with _lock:
        if _client is not None and not getattr(_client, "alive", lambda: True)():
            _client = None
            _ready.clear()          # 新进程需要重新 load_collection
            _next_retry = time.monotonic() + 5.0   # 崩溃重拉退避，防崩溃循环
        if _client is None:
            if time.monotonic() < _next_retry:
                return None
            try:
                if os.environ.get("BS_VECTOR_INPROC") == "1":
                    from pymilvus import MilvusClient
                    _client = MilvusClient(str(MILVUS_DB))
                else:
                    from .milvus_proxy import WorkerClient
                    _client = WorkerClient(str(MILVUS_DB),
                                           worker_script=os.environ.get("BS_MILVUS_WORKER") or None)
            except Exception as exc:
                _error = f"{type(exc).__name__}: {exc}"
                _client = None
                _next_retry = time.monotonic() + 30.0   # 启动失败退避
                return None
        cli = _client
        try:
            if collection_name not in _ready:
                if not cli.has_collection(collection_name):
                    cli.create_collection(collection_name=collection_name, dimension=int(dim), metric_type="COSINE")
                cli.load_collection(collection_name)
                _ready.add(collection_name)
            return cli
        except Exception as exc:
            _error = f"{type(exc).__name__}: {exc}"
            return None


def _get_client(model_id: str | None = None):
    """锁外解析维度（避免持锁发起远程 HTTP 与 db._lock 交叉等待），锁内确保 collection 就绪。"""
    try:
        dim = dimension(model_id)
        name = _collection_for(model_id, dim)
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return None
    return _ensure_collection_loaded(name, dim)


def _ensure(model_id: str | None = None) -> bool:
    return _get_client(model_id) is not None


def available() -> bool:
    if _backend is not None:
        return _backend.available()
    return _ensure()


def last_error() -> str:
    if _backend is not None:
        return _backend.last_error()
    with _lock:
        return _error


def upsert(chunk_id: int, library_id: str, tags: list[str], text: str,
           model_id: str | None = None) -> bool:
    if _backend is not None:
        return _backend.upsert(chunk_id, library_id, tags, text, model_id)
    try:
        vec = embed(text, model_id)
        dim = len(vec)
        name = _collection_for(model_id, dim)
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return False
    cli = _ensure_collection_loaded(name, dim)
    if cli is None:
        return False
    try:
        cli.upsert(collection_name=name, data=[{
            "id": int(chunk_id), "vector": vec, "library_id": str(library_id),
            "tags": json.dumps(tags, ensure_ascii=False)}])
        return True
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return False


def upsert_many(items: list[dict], model_id: str | None = None) -> int:
    """批量向量化并写入 Milvus（替代逐 chunk 单条 HTTP + IPC 往返）。返回成功写入条数。"""
    if not items:
        return 0
    if _backend is not None:
        if hasattr(_backend, "upsert_many"):
            return _backend.upsert_many(items, model_id)
        ok_cnt = 0
        for it in items:
            if _backend.upsert(int(it["chunk_id"]), str(it["library_id"]),
                               list(it.get("tags") or []), str(it.get("text") or ""), model_id):
                ok_cnt += 1
        return ok_cnt
    try:
        texts = [str(it.get("text") or "") for it in items]
        vecs = embed_many(texts, model_id)
        if not vecs or len(vecs) != len(items):
            return 0
        dim = len(vecs[0])
        name = _collection_for(model_id, dim)
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return 0
    cli = _ensure_collection_loaded(name, dim)
    if cli is None:
        return 0
    written = 0
    try:
        rows = [
            {
                "id": int(it["chunk_id"]),
                "vector": vec,
                "library_id": str(it["library_id"]),
                "tags": json.dumps(it.get("tags") or [], ensure_ascii=False),
            }
            for it, vec in zip(items, vecs)
        ]
        for start in range(0, len(rows), 64):
            batch = rows[start:start + 64]
            cli.upsert(collection_name=name, data=batch)
            written += len(batch)
        return written
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return written


def delete(ids: list[int], model_id: str | None = None) -> bool:
    if not ids:
        return False
    if _backend is not None:
        return _backend.delete(ids, model_id)
    cli = _get_client(model_id)
    if cli is None:
        return False
    try:
        name = _collection_for(model_id, dimension(model_id))
        cli.delete(collection_name=name, ids=[int(i) for i in ids])
        return True
    except Exception:
        return False


def search(query_text: str, top_k: int = 20, library_ids: list[str] | None = None,
           model_id: str | None = None) -> list[dict]:
    if _backend is not None:
        return _backend.search(query_text, top_k=top_k, library_ids=library_ids, model_id=model_id)
    try:
        qvec = embed(query_text, model_id)
        dim = len(qvec)
        name = _collection_for(model_id, dim)
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return []
    cli = _ensure_collection_loaded(name, dim)
    if cli is None:
        return []
    try:
        flt = ""
        if library_ids:
            flt = "library_id in [%s]" % ",".join(json.dumps(x) for x in library_ids)
        res = cli.search(collection_name=name, data=[qvec], limit=top_k,
                         output_fields=["library_id", "tags"], filter=flt or "")
        out = []
        for hit in (res[0] if res else []):
            ent = hit.get("entity", {}) if isinstance(hit, dict) else {}
            out.append({"chunk_id": int(hit.get("id") or 0), "score": float(hit.get("distance", 0)),
                        "library_id": ent.get("library_id", ""), "tags": ent.get("tags", "[]")})
        return out
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return []


def search_multi(query_text: str, top_k: int, groups: dict[str, list[str] | None]) -> list[dict]:
    """跨向量空间检索：groups = {model_id: library_ids 或 None}。

    每个模型只搜属于它的库（库的 embed_model 决定），各自空间内余弦可比；
    跨空间的分数不直接比大小，由上层 RRF 按「名次」融合，天然免疫量纲差异。
    """
    out: list[dict] = []
    for mid, libs in groups.items():
        if libs is not None and not libs:
            continue          # 该模型下没有目标库，跳过
        for h in search(query_text, top_k=top_k, library_ids=libs, model_id=mid):
            out.append({**h, "embed_model": mid or "local-bge"})
    return out


def status() -> dict:
    if _backend is not None:
        return _backend.status()
    ok = _ensure()
    with _lock:
        return {"available": ok, "collection": COLLECTION, "db": str(MILVUS_DB), "error": _error,
                "collections": sorted(_ready)}


# ---------------------------------------------------------------- 多模态向量通道（独立 collection）
def _mm_collection_for(model_id: str | None, dim: int) -> str:
    """多模态向量空间隔离：与纯文本 gridstar_kb_chunk 严格分离，且严格遵守 Milvus 标识符规范。"""
    tag = _sanitize_model_tag(model_id or "local-visual-hash")
    name = f"{COLLECTION}_mm_d{int(dim)}_{tag}"
    assert _COLLECTION_RE.match(name), f"illegal mm collection name: {name}"
    return name


def _ensure_mm_client(model_id: str | None, dim: int):
    """复用现有隔离 worker 进程，确保指定多模态 collection 已创建并加载。"""
    name = _mm_collection_for(model_id, int(dim))
    cli = _ensure_collection_loaded(name, int(dim))
    if cli is None:
        return None, ""
    return cli, name


def mm_upsert(
    item_id: int,
    vector: list[float],
    *,
    library_id: str = "",
    asset_type: str = "defect",
    vehicle_category: str = "",
    defect_type: str = "",
    view_angle: str = "",
    model_id: str | None = None,
) -> bool:
    if _backend is not None and hasattr(_backend, "mm_upsert"):
        return _backend.mm_upsert(
            item_id, vector,
            library_id=library_id, asset_type=asset_type,
            vehicle_category=vehicle_category, defect_type=defect_type,
            view_angle=view_angle, model_id=model_id,
        )
    cli, name = _ensure_mm_client(model_id, len(vector))
    if cli is None:
        return False
    try:
        cli.upsert(collection_name=name, data=[{
            "id": int(item_id),
            "vector": [float(x) for x in vector],
            "library_id": str(library_id or ""),
            "asset_type": str(asset_type or ""),
            "vehicle_category": str(vehicle_category or ""),
            "defect_type": str(defect_type or ""),
            "view_angle": str(view_angle or ""),
        }])
        return True
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return False


def mm_delete(ids: list[int], model_id: str | None = None, dim: int = 128) -> bool:
    if not ids:
        return False
    if _backend is not None and hasattr(_backend, "mm_delete"):
        return _backend.mm_delete(ids, model_id=model_id, dim=dim)
    cli, name = _ensure_mm_client(model_id, dim)
    if cli is None:
        return False
    try:
        cli.delete(collection_name=name, ids=[int(i) for i in ids])
        return True
    except Exception:
        return False


def _build_mm_filter(filters: dict | None) -> str:
    if not filters:
        return ""
    allowed = {"library_id", "asset_type", "vehicle_category", "defect_type", "view_angle"}
    parts: list[str] = []
    for k, v in filters.items():
        if k not in allowed or v is None or v == "":
            continue
        if isinstance(v, (list, tuple, set)):
            vals = [str(x) for x in v if x not in (None, "")]
            if not vals:
                continue
            parts.append(f"{k} in [%s]" % ",".join(json.dumps(x) for x in vals))
        else:
            parts.append(f"{k} == {json.dumps(str(v))}")
    return " and ".join(parts)


def mm_search(
    query_vector: list[float],
    top_k: int = 5,
    filters: dict | None = None,
    model_id: str | None = None,
) -> list[dict]:
    if _backend is not None and hasattr(_backend, "mm_search"):
        return _backend.mm_search(query_vector, top_k=top_k, filters=filters, model_id=model_id)
    cli, name = _ensure_mm_client(model_id, len(query_vector))
    if cli is None:
        return []
    try:
        flt = _build_mm_filter(filters)
        res = cli.search(
            collection_name=name,
            data=[[float(x) for x in query_vector]],
            limit=int(top_k),
            output_fields=["library_id", "asset_type", "vehicle_category", "defect_type", "view_angle"],
            filter=flt,
        )
        out: list[dict] = []
        for hit in (res[0] if res else []):
            ent = hit.get("entity", {}) if isinstance(hit, dict) else {}
            out.append({
                "item_id": int(hit.get("id") or 0),
                "score": float(hit.get("distance", 0)),
                "library_id": ent.get("library_id", ""),
                "asset_type": ent.get("asset_type", ""),
                "vehicle_category": ent.get("vehicle_category", ""),
                "defect_type": ent.get("defect_type", ""),
                "view_angle": ent.get("view_angle", ""),
            })
        return out
    except Exception as exc:
        _set_error(f"{type(exc).__name__}: {exc}")
        return []
