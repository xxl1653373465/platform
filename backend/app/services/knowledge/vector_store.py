from __future__ import annotations
import json, os, threading, time
from ...core.config import MILVUS_DB, COLLECTION
from .embed import embed, dimension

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


def _collection_for(model_id: str | None, dim: int) -> str:
    """向量空间隔离：不同 embedding 模型的向量绝不混进同一 collection。

    本地 bge（512 维）沿用原 COLLECTION，老数据零迁移；
    远程模型派生 `<COLLECTION>_d<dim>_<model短id>`，同模型同维度复用。
    """
    if not model_id or model_id == "local-bge":
        return COLLECTION
    short = model_id.replace("lm-", "")[:12]
    return f"{COLLECTION}_d{dim}_{short}"


def _ensure(model_id: str | None = None) -> bool:
    """确保向量通道可用。

    v3.29 起 MilvusClient 托管在独立 worker 子进程（milvus_proxy.WorkerClient）：
    Milvus Lite 的 gRPC keepalive 硬退出只会杀死 worker，后端进程不受影响；
    检测到 worker 死亡后按退避窗口自动重拉。BS_VECTOR_INPROC=1 可回退进程内直连
    （仅调试用，会重新暴露崩溃风险）。
    """
    global _client, _error, _next_retry
    with _lock:
        if _client is not None and not getattr(_client, "alive", lambda: True)():
            _client = None
            _ready.clear()          # 新进程需要重新 load_collection
            _next_retry = time.monotonic() + 5.0   # 崩溃重拉退避，防崩溃循环
        if _client is None:
            if time.monotonic() < _next_retry:
                return False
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
                return False
        try:
            dim = dimension(model_id)
            name = _collection_for(model_id, dim)
            if name not in _ready:
                if not _client.has_collection(name):
                    _client.create_collection(collection_name=name, dimension=dim, metric_type="COSINE")
                _client.load_collection(name)
                _ready.add(name)
            return True
        except Exception as exc:
            _error = f"{type(exc).__name__}: {exc}"
            return False


def available() -> bool:
    if _backend is not None:
        return _backend.available()
    return _ensure()


def last_error() -> str:
    if _backend is not None:
        return _backend.last_error()
    return _error


def upsert(chunk_id: int, library_id: str, tags: list[str], text: str,
           model_id: str | None = None) -> bool:
    if _backend is not None:
        return _backend.upsert(chunk_id, library_id, tags, text, model_id)
    if not _ensure(model_id):
        return False
    assert _client is not None  # _ensure 成功即客户端就绪
    try:
        name = _collection_for(model_id, dimension(model_id))
        _client.upsert(collection_name=name, data=[{
            "id": int(chunk_id), "vector": embed(text, model_id), "library_id": str(library_id),
            "tags": json.dumps(tags, ensure_ascii=False)}])
        return True
    except Exception as exc:
        global _error
        _error = f"{type(exc).__name__}: {exc}"
        return False


def delete(ids: list[int], model_id: str | None = None) -> bool:
    if not ids:
        return False
    if _backend is not None:
        return _backend.delete(ids, model_id)
    if not _ensure(model_id):
        return False
    assert _client is not None  # _ensure 成功即客户端就绪
    try:
        name = _collection_for(model_id, dimension(model_id))
        _client.delete(collection_name=name, ids=[int(i) for i in ids])
        return True
    except Exception:
        return False


def search(query_text: str, top_k: int = 20, library_ids: list[str] | None = None,
           model_id: str | None = None) -> list[dict]:
    if _backend is not None:
        return _backend.search(query_text, top_k=top_k, library_ids=library_ids, model_id=model_id)
    if not _ensure(model_id):
        return []
    assert _client is not None  # _ensure 成功即客户端就绪
    try:
        flt = ""
        if library_ids:
            flt = "library_id in [%s]" % ",".join(json.dumps(x) for x in library_ids)
        name = _collection_for(model_id, dimension(model_id))
        res = _client.search(collection_name=name, data=[embed(query_text, model_id)], limit=top_k,
                             output_fields=["library_id", "tags"], filter=flt or "")
        out = []
        for hit in (res[0] if res else []):
            ent = hit.get("entity", {}) if isinstance(hit, dict) else {}
            out.append({"chunk_id": int(hit.get("id") or 0), "score": float(hit.get("distance", 0)),
                        "library_id": ent.get("library_id", ""), "tags": ent.get("tags", "[]")})
        return out
    except Exception as exc:
        global _error
        _error = f"{type(exc).__name__}: {exc}"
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
    return {"available": ok, "collection": COLLECTION, "db": str(MILVUS_DB), "error": _error,
            "collections": sorted(_ready)}
