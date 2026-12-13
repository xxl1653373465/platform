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
from contextlib import contextmanager

from .embed import _tokenize


class FakeVectorStore:
    def __init__(self):
        self._data: dict[str, dict[int, dict]] = {}

    @staticmethod
    def _key(model_id: str | None) -> str:
        return model_id or "local-bge"

    def available(self) -> bool:
        return True

    def last_error(self) -> str:
        return ""

    def upsert(self, chunk_id: int, library_id: str, tags: list[str], text: str,
               model_id: str | None = None) -> bool:
        self._data.setdefault(self._key(model_id), {})[int(chunk_id)] = {
            "library_id": str(library_id),
            "tags": json.dumps(tags, ensure_ascii=False),
            "text": str(text or ""),
        }
        return True

    def delete(self, ids: list[int], model_id: str | None = None) -> bool:
        space = self._data.get(self._key(model_id), {})
        for i in ids:
            space.pop(int(i), None)
        return True

    def search(self, query_text: str, top_k: int = 20, library_ids: list[str] | None = None,
               model_id: str | None = None) -> list[dict]:
        q = set(_tokenize(query_text))
        hits = []
        for cid, rec in self._data.get(self._key(model_id), {}).items():
            if library_ids and rec["library_id"] not in library_ids:
                continue
            toks = set(_tokenize(rec["text"]))
            score = len(q & toks) / len(q) if q and toks else 0.0
            hits.append({"chunk_id": cid, "score": score,
                        "library_id": rec["library_id"], "tags": rec["tags"]})
        hits.sort(key=lambda h: (-h["score"], h["chunk_id"]))
        return hits[:top_k]

    def status(self) -> dict:
        return {"available": True, "collection": "fake", "db": ":memory:", "error": "",
                "collections": sorted(self._data)}


@contextmanager
def use_fake_vector_store():
    from . import vector_store
    fake = FakeVectorStore()
    vector_store.set_backend(fake)
    try:
        yield fake
    finally:
        vector_store.set_backend(None)
