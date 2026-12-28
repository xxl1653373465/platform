"""离线回归 / 沙箱演示用内存向量后端（生产不启用）。

通过 ``vector_store.set_backend(FakeVectorStore())`` 注入后，
upsert/delete/search/status 全部走内存实现：
- 不 import pymilvus → Milvus gRPC keepalive 崩溃与测试彻底隔离；
- 不加载 onnx → 打分用 embed._tokenize 的词元重叠率（确定性、可断言）；
- 多模型向量空间隔离口径与真实实现一致（按 model_id 分桶）。

用法（测试）：
    from app.services.knowledge.fake_vector_store import use_fake_vector_store
    with use_fake_vector_store() as fake:
        ...  # 期间所有 vector_store 调用走内存
    # 退出后自动恢复真实 Milvus 通道
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager

from .embed import _tokenize

_COLLECTION_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FakeVectorStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._data: dict[str, dict[int, dict]] = {}
        self._mm_data: dict[str, dict[int, dict]] = {}

    @staticmethod
    def _validate_collection_names(model_id: str | None, dim: int = 512, mm: bool = False) -> None:
        from . import vector_store
        cname = (vector_store._mm_collection_for(model_id, dim)
                 if mm else vector_store._collection_for(model_id, dim))
        if not _COLLECTION_RE.match(cname):
            raise ValueError(f"Milvus collection 名称非法：{cname}")

    @staticmethod
    def _key(model_id: str | None) -> str:
        return model_id or "local-bge"

    def available(self) -> bool:
        return True

    def last_error(self) -> str:
        return ""

    def upsert(self, chunk_id: int, library_id: str, tags: list[str], text: str,
               model_id: str | None = None) -> bool:
        self._validate_collection_names(model_id, 512, mm=False)
        with self._lock:
            self._data.setdefault(self._key(model_id), {})[int(chunk_id)] = {
                "library_id": str(library_id),
                "tags": json.dumps(tags, ensure_ascii=False),
                "text": str(text or ""),
            }
        return True

    def upsert_many(self, items: list[dict], model_id: str | None = None) -> int:
        if not items:
            return 0
        self._validate_collection_names(model_id, 512, mm=False)
        with self._lock:
            bucket = self._data.setdefault(self._key(model_id), {})
            for it in items:
                bucket[int(it["chunk_id"])] = {
                    "library_id": str(it["library_id"]),
                    "tags": json.dumps(it.get("tags") or [], ensure_ascii=False),
                    "text": str(it.get("text") or ""),
                }
        return len(items)

    def delete(self, ids: list[int], model_id: str | None = None) -> bool:
        with self._lock:
            space = self._data.get(self._key(model_id), {})
            for i in ids:
                space.pop(int(i), None)
        return True

    def search(self, query_text: str, top_k: int = 20, library_ids: list[str] | None = None,
               model_id: str | None = None) -> list[dict]:
        q = set(_tokenize(query_text))
        with self._lock:
            snapshot = list(self._data.get(self._key(model_id), {}).items())
        hits = []
        for cid, rec in snapshot:
            if library_ids and rec["library_id"] not in library_ids:
                continue
            toks = set(_tokenize(rec["text"]))
            score = len(q & toks) / len(q) if q and toks else 0.0
            hits.append({"chunk_id": cid, "score": score,
                        "library_id": rec["library_id"], "tags": rec["tags"]})
        hits.sort(key=lambda h: (-h["score"], h["chunk_id"]))
        return hits[:top_k]

    def status(self) -> dict:
        with self._lock:
            cols = sorted(set(self._data) | set(self._mm_data))
        return {"available": True, "collection": "fake", "db": ":memory:", "error": "",
                "collections": cols}

    # ---- 多模态向量接口（供离线回归测试） ----
    def _mm_bucket(self, model_id: str | None, dim: int = 128) -> dict[int, dict]:
        key = f"{model_id or 'local-visual-hash'}:{int(dim)}"
        return self._mm_data.setdefault(key, {})

    def mm_upsert(
        self,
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
        self._validate_collection_names(model_id, len(vector), mm=True)
        with self._lock:
            self._mm_bucket(model_id, len(vector))[int(item_id)] = {
                "vector": [float(x) for x in vector],
                "library_id": str(library_id or ""),
                "asset_type": str(asset_type or ""),
                "vehicle_category": str(vehicle_category or ""),
                "defect_type": str(defect_type or ""),
                "view_angle": str(view_angle or ""),
            }
        return True

    def mm_delete(self, ids: list[int], model_id: str | None = None, dim: int = 128) -> bool:
        if not ids:
            return False
        with self._lock:
            bucket = self._mm_bucket(model_id, dim)
            for i in ids:
                bucket.pop(int(i), None)
        return True

    def mm_search(
        self,
        query_vector: list[float],
        top_k: int = 5,
        filters: dict | None = None,
        model_id: str | None = None,
    ) -> list[dict]:
        from .mm_embed import cosine_sim
        self._validate_collection_names(model_id, len(query_vector), mm=True)
        with self._lock:
            snapshot = list(self._mm_bucket(model_id, len(query_vector)).items())
        hits: list[dict] = []
        for iid, rec in snapshot:
            if filters:
                skip = False
                for k, v in filters.items():
                    if v is None or v == "":
                        continue
                    rv = rec.get(k, "")
                    if isinstance(v, (list, tuple, set)):
                        vals = {str(x) for x in v if x not in (None, "")}
                        if vals and rv not in vals:
                            skip = True
                            break
                    elif rv != str(v):
                        skip = True
                        break
                if skip:
                    continue
            sim = cosine_sim(query_vector, rec["vector"])
            hits.append({
                "item_id": iid,
                "score": sim,
                "library_id": rec["library_id"],
                "asset_type": rec["asset_type"],
                "vehicle_category": rec["vehicle_category"],
                "defect_type": rec["defect_type"],
                "view_angle": rec["view_angle"],
            })
        hits.sort(key=lambda h: (-h["score"], h["item_id"]))
        return hits[:int(top_k)]


@contextmanager
def use_fake_vector_store():
    from . import vector_store
    fake = FakeVectorStore()
    vector_store.set_backend(fake)
    try:
        yield fake
    finally:
        vector_store.set_backend(None)
