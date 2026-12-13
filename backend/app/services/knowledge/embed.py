from __future__ import annotations
import hashlib, math, re, threading
from ...core.config import EMBED_MODEL_DIR, EMBED_DIM
from ...repo import llm_repo

_lock = threading.RLock()
_state = {"session": None, "tokenizer": None, "error": "", "loaded": False, "kind": ""}


def _tokenize(text: str) -> list[str]:
    out, buf = [], ""
    for ch in str(text or ""):
        if re.match(r"[A-Za-z0-9_.-]", ch):
            buf += ch; continue
        if buf:
            out.append(buf.lower()); buf = ""
        if re.match(r"[\u4e00-\u9fff]", ch):
            out.append(ch)
    if buf:
        out.append(buf.lower())
    return out


def _hash_embed(text: str) -> list[float]:
    tokens = _tokenize(text) or ["_"]
    vec = [0.0] * EMBED_DIM
    for tok in tokens:
        for salt in (1, 2):
            h = int.from_bytes(hashlib.blake2b(f"{salt}:{tok}".encode(), digest_size=8).digest(), "big")
            vec[h % EMBED_DIM] += 1.0 / math.sqrt(len(tokens))
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def _load():
    with _lock:
        if _state["loaded"]:
            return
        _state["loaded"] = True
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
            model = EMBED_MODEL_DIR / "model.onnx"
            tok = EMBED_MODEL_DIR / "tokenizer.json"
            if not model.exists() or not tok.exists():
                raise FileNotFoundError(str(model))
            _state["session"] = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
            _state["tokenizer"] = Tokenizer.from_file(str(tok))
            _state["kind"] = "bge-small-zh-v1.5/onnx"
        except Exception as exc:
            _state["error"] = f"{type(exc).__name__}: {exc}"
            _state["kind"] = "hash-fallback"


def _local_embed(text: str) -> list[float]:
    """本地 onnx bge（512 维）；onnx 不可用时降级特征哈希（维度仍 512）。"""
    _load()
    if _state["session"] is None:
        return _hash_embed(text)
    enc = _state["tokenizer"].encode(str(text or ""))
    ids = [int(i) for i in enc.ids][:512] or [0]
    out = _state["session"].run(None, {"input_ids": [ids], "attention_mask": [[1] * len(ids)],
                                       "token_type_ids": [[0] * len(ids)]})[0]
    import numpy as np
    v = out[0][0].astype("float64")
    n = float(np.linalg.norm(v)) or 1.0
    return [float(x / n) for x in v]


def _local_embed_batch(texts: list[str]) -> list[list[float]]:
    """单批（≤64 条）onnx 真批量推理：padding 到批内最长（≤512），一次 run。

    池化口径与 _local_embed 完全一致——取 CLS（第 0 token）做句向量再 L2 归一化，
    保证批量与单条产出同一向量空间，入库检索不受影响。
    """
    import numpy as np
    tok = _state["tokenizer"]
    ids_list = [[int(i) for i in tok.encode(str(t or "")).ids][:512] or [0] for t in texts]
    maxlen = max(len(x) for x in ids_list)
    b = len(ids_list)
    input_ids = np.zeros((b, maxlen), dtype=np.int64)
    attention = np.zeros((b, maxlen), dtype=np.int64)
    token_type = np.zeros((b, maxlen), dtype=np.int64)
    for i, ids in enumerate(ids_list):
        input_ids[i, :len(ids)] = ids
        attention[i, :len(ids)] = 1   # 右侧 padding 由 mask 屏蔽，不影响 CLS
    out = _state["session"].run(None, {"input_ids": input_ids, "attention_mask": attention,
                                       "token_type_ids": token_type})[0]
    cls = out[:, 0, :].astype("float64")
    norms = np.linalg.norm(cls, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return [[float(x) for x in row] for row in (cls / norms)]


def _local_embed_many(texts: list[str]) -> list[list[float]]:
    """本地批量入口：onnx 可用走真批量（分块 64 防 OOM），否则逐条降级特征哈希。"""
    _load()
    if _state["session"] is None:
        return [_hash_embed(t) for t in texts]
    out: list[list[float]] = []
    for start in range(0, len(texts), 64):
        out.extend(_local_embed_batch(texts[start:start + 64]))
    return out


def embed(text: str, model_id: str | None = None) -> list[float]:
    """统一向量入口。

    model_id=None / 'local-bge' → 本地 onnx（默认，兼容全部既有调用）；
    其他 model_id → 配置中心的远程 embedding 模型（llm_config.embed_via_api）。
    远程失败直接抛异常：向量模型不可用时宁可入库报错，也不能混入不同空间的向量。
    """
    if not model_id or model_id == "local-bge":
        return _local_embed(text)
    from .. import llm_config
    cfg = llm_config.resolve(model_id, kind="embedding")
    return llm_config.embed_via_api(cfg, text)


def embed_many(texts: list[str], model_id: str | None = None) -> list[list[float]]:
    if not texts:
        return []
    if not model_id or model_id == "local-bge":
        return _local_embed_many(texts)   # 本地真批量，不再逐条 run
    from .. import llm_config
    cfg = llm_config.resolve(model_id, kind="embedding")
    return llm_config.embed_batch_via_api(cfg, texts)


def dimension(model_id: str | None = None) -> int:
    """该模型的向量维度：本地固定 512；远程读配置（未探测过则现场编一词探测并回写）。"""
    if not model_id or model_id == "local-bge":
        return EMBED_DIM
    from .. import llm_config
    cfg = llm_config.resolve(model_id, kind="embedding")
    if cfg.get("dimension"):
        return int(cfg["dimension"])
    dim = len(llm_config.embed_via_api(cfg, "维度探测"))
    llm_repo.set_dimension(model_id, dim)
    return dim


def status() -> dict:
    _load()
    out = {"available": _state["session"] is not None, "kind": _state["kind"],
           "dimension": EMBED_DIM, "error": _state["error"], "model_dir": str(EMBED_MODEL_DIR),
           "model_id": "local-bge", "remote": []}
    # 附带配置中心里可用的远程 embedding 模型清单（建库下拉框数据源）
    try:
        from .. import llm_config
        out["remote"] = [{"model_id": m["model_id"], "label": m["label"],
                          "dimension": m.get("dimension") or 0,
                          "provider": m.get("provider_name", "")}
                         for m in llm_config.list_models(kind="embedding")]
    except Exception:
        pass
    return out
