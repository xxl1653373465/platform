"""多模态向量嵌入适配层（图文共享向量空间）。

支持三类后端（通过 model_id / 环境变量切换，互不混用向量空间）：
  1. 远程多模态向量 API（兼容 Qwen-VL-Embedding / Jina-CLIP-v2 / BGE-VL / vLLM）
     通过环境变量 CFD_MM_EMBED_BASE_URL / CFD_MM_EMBED_MODEL / CFD_MM_EMBED_API_KEY
     / CFD_MM_EMBED_DIM 配置，或传入已登记的 model_id。
  2. 本地 ONNX 多模态模型（预留接口，放于 MILVUS_ENV/models/<name>/ 下）。
  3. 离线兜底特征（local-visual-hash）：使用 Pillow + NumPy 提取图像颜色/梯度/
     空间网格特征 + 航空航天领域概念锚点（用于离线演示/回归，status 会如实标注 degraded）。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import re
from pathlib import Path
from typing import Any

import numpy as np

from ...core.http_pool import sync_client
from ...repo import llm_repo

LOCAL_VISUAL_HASH = "local-visual-hash"
DEFAULT_FALLBACK_DIM = 128

# 与 defect_catalog / builtin_skills 对齐的领域概念槽位（图文共享前 N 维）
_CONCEPT_SLOTS: dict[str, list[str]] = {
    "aircraft": ["aircraft", "airplane", "jet", "wing", "fixed-wing", "飞机", "固定翼", "战斗机", "客机", "机翼"],
    "missile": ["missile", "projectile", "slender", "fin", "弹", "导弹", "细长体", "弹体", "弹翼", "尾翼"],
    "spaceplane": ["spaceplane", "hypersonic", "lifting", "delta", "orbiter", "spacecraft", "空天飞机", "升力体", "三角翼", "航天器", "飞行器"],
    "rocket": ["rocket", "launch", "fairing", "multistage", "火箭", "运载火箭", "整流罩", "箭体"],
    "uav": ["uav", "drone", "unmanned", "无人机", "轻型飞行器"],
    "helicopter": ["helicopter", "rotor", "rotorcraft", "直升机", "旋翼机", "尾桨"],
    "hole": ["hole", "gap", "crack", "opening", "破面", "孔洞", "缝隙", "裂缝", "漏面"],
    "badface": ["badface", "distorted", "skew", "skewness", "坏面", "畸变", "扭曲"],
    "curvegap": ["curvegap", "curve_gap", "曲线间隙", "间隙"],
    "overlap": ["overlap", "self_intersection", "intersection", "重叠", "搭接", "自相交", "穿插"],
    "nonmanifold": ["nonmanifold", "non_manifold", "非流形", "拓扑错误"],
    "leak": ["leak", "leakage", "泄漏", "不封闭", "漏气"],
    "redun": ["redun", "redundant", "多余", "冗余", "分割线"],
    "curve": ["curve", "spline", "曲线", "样条"],
    "inexact": ["inexact", "tolerance", "精度", "公差"],
    "baffle": ["baffle", "隔板", "进气道"],
    "tangent": ["tangent", "相切", "过渡"],
    "normal": ["normal", "clean", "valid", "good", "ok", "正常", "无缺陷", "合格"],
}
_SLOT_NAMES = list(_CONCEPT_SLOTS.keys())


def normalize_vec(vec: list[float]) -> list[float]:
    arr = np.asarray(vec, dtype=np.float64)
    n = float(np.linalg.norm(arr))
    if n <= 0.0:
        return [0.0] * len(arr)
    return [float(x) for x in (arr / n)]


def cosine_sim(a: list[float], b: list[float]) -> float:
    va = np.asarray(a, dtype=np.float64)
    vb = np.asarray(b, dtype=np.float64)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 0.0 or nb <= 0.0 or va.shape != vb.shape:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def _detect_image_mime(raw: bytes) -> str:
    """按图片文件头魔数识别真实 MIME，避免硬编码 image/png 导致严格多模态网关报错。"""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if raw.startswith(b"BM"):
        return "image/bmp"
    return "image/png"


def _env_remote_cfg() -> dict[str, Any] | None:
    base = os.environ.get("CFD_MM_EMBED_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("CFD_MM_EMBED_MODEL", "").strip()
    if not base or not model:
        return None
    return {
        "base_url": base,
        "api_key": os.environ.get("CFD_MM_EMBED_API_KEY", "").strip(),
        "api": "openai-chat",
        "headers": {},
        "model": model,
        "dimension": int(os.environ.get("CFD_MM_EMBED_DIM", "1024") or "1024"),
        "model_id": os.environ.get("CFD_MM_EMBED_ID", f"mm-{hashlib.md5(model.encode()).hexdigest()[:8]}"),
        "label": model,
        "source": "env",
    }


def _row_to_cfg(row: dict) -> dict[str, Any]:
    try:
        headers = json.loads(row.get("headers_json") or "{}")
    except Exception:
        headers = {}
    return {
        "base_url": (row.get("base_url") or "").rstrip("/"),
        "api_key": row.get("api_key") or "",
        "api": row.get("api") or "openai-chat",
        "headers": headers,
        "model": row["api_model"],
        "dimension": int(row.get("dimension") or 0),
        "model_id": row["model_id"],
        "label": row.get("label") or row["api_model"],
        "source": "llm_config",
    }


def _resolve_remote_cfg(model_id: str | None = None) -> dict[str, Any] | None:
    """解析多模态向量模型配置：显式 model_id > 配置中心默认 mm_embedding > 环境变量 CFD_MM_EMBED_*。"""
    mid = (model_id or "").strip()
    if mid == LOCAL_VISUAL_HASH:
        return None
    env_cfg = _env_remote_cfg()
    if mid:
        if env_cfg and env_cfg["model_id"] == mid:
            return env_cfg
        try:
            row = llm_repo.resolve_by_id(mid)
        except Exception:
            row = None
        if row and row.get("enabled") and row.get("p_enabled") and row.get("kind") in ("mm_embedding", "embedding"):
            return _row_to_cfg(row)
        return None
    # 未显式指定 model_id：优先配置中心默认 mm_embedding，其次环境变量
    try:
        row = llm_repo.resolve_default("mm_embedding")
    except Exception:
        row = None
    if row:
        return _row_to_cfg(row)
    return env_cfg


def active_model_id(model_id: str | None = None) -> str:
    mid = (model_id or "").strip()
    if mid == LOCAL_VISUAL_HASH:
        return LOCAL_VISUAL_HASH
    cfg = _resolve_remote_cfg(mid or None)
    if cfg:
        return cfg["model_id"]
    if mid:
        return mid
    return LOCAL_VISUAL_HASH


def dimension(model_id: str | None = None) -> int:
    mid = active_model_id(model_id)
    if mid == LOCAL_VISUAL_HASH:
        return DEFAULT_FALLBACK_DIM
    cfg = _resolve_remote_cfg(mid)
    if cfg:
        if cfg.get("dimension", 0) > 0:
            return int(cfg["dimension"])
        vec = _post_remote_embedding(cfg, [{"text": "维度探测"}], text_fallback="维度探测")
        dim = len(vec)
        if cfg.get("source") == "llm_config":
            try:
                llm_repo.set_dimension(cfg["model_id"], dim)
            except Exception:
                pass
        return dim
    return DEFAULT_FALLBACK_DIM


def _encode_concepts(text_lower: str, dim: int) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float64)
    for idx, slot in enumerate(_SLOT_NAMES):
        if idx >= dim:
            break
        hits = sum(1 for kw in _CONCEPT_SLOTS[slot] if kw in text_lower)
        if hits > 0:
            vec[idx] = 2.5 + 0.5 * min(hits, 4)
    return vec


def _visual_signature(raw: bytes, span: int) -> np.ndarray:
    """用 Pillow + NumPy 从真实图片提取轻量视觉描述子（失败时退回字节哈希）。"""
    out = np.zeros(span, dtype=np.float64)
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw)).convert("RGB").resize((16, 16))
        arr = np.asarray(img, dtype=np.float64) / 255.0  # (16, 16, 3)
        # 4x4 灰度网格（16）+ 梯度能量（16）+ RGB 均值/标准差（6）+ 直方图（24）
        gray = arr.mean(axis=2)
        grid = gray.reshape(4, 4, 4, 4).mean(axis=(1, 3)).flatten()  # 16
        gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1])).reshape(4, 4, 4, 4).mean(axis=(1, 3)).flatten()  # 16
        rgb_mean = arr.mean(axis=(0, 1))
        rgb_std = arr.std(axis=(0, 1))
        hists = [np.histogram(arr[:, :, c], bins=8, range=(0.0, 1.0))[0] for c in range(3)]
        hist = np.concatenate(hists).astype(np.float64)
        hist = hist / (hist.sum() or 1.0)
        feat = np.concatenate([grid, gx, rgb_mean, rgb_std, hist])
        take = min(span, len(feat))
        out[:take] = feat[:take]
        return out
    except Exception:
        digest = hashlib.sha256(raw).digest()
        for i in range(span):
            out[i] = (digest[i % len(digest)] / 255.0) * 2.0 - 1.0
        return out


def _fallback_embed_text(text: str, dim: int = DEFAULT_FALLBACK_DIM) -> list[float]:
    low = (text or "").lower()
    vec = _encode_concepts(low, dim)
    has_concept = bool(np.any(vec > 0))
    start = len(_SLOT_NAMES)
    tokens = re.findall(r"[A-Za-z0-9_.\-]+|[\u4e00-\u9fff]", low) or ["_"]
    scale = (0.25 if has_concept else 1.0) / math.sqrt(len(tokens))
    span = dim - start
    if span > 0:
        for tok in tokens:
            h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "big")
            vec[start + (h % span)] += scale
    return normalize_vec(vec.tolist())


def _fallback_embed_image(raw: bytes, hint_text: str = "", dim: int = DEFAULT_FALLBACK_DIM) -> list[float]:
    # 兼容合成测试样本里内嵌的 ASCII 文本提示，以及显式 hint_text（如文件名/标签）
    decoded = raw.decode("utf-8", errors="ignore").lower() if len(raw) < 4096 else ""
    combined_hint = f"{hint_text} {decoded}".lower().strip()
    vec = _encode_concepts(combined_hint, dim)
    has_concept = bool(np.any(vec > 0))
    start = len(_SLOT_NAMES)
    span = dim - start
    if span > 0:
        sig = _visual_signature(raw, span)
        vec[start:] = sig * (0.30 if has_concept else 1.0)
    return normalize_vec(vec.tolist())


def _post_remote_embedding(
    cfg: dict[str, Any],
    input_payload: object,
    *,
    text_fallback: str | None = None,
) -> list[float]:
    from .. import llm_config
    url = llm_config.build_embed_url(cfg["base_url"])
    headers = llm_config.auth_headers(cfg)
    cli = sync_client()
    r = cli.post(
        url,
        headers=headers,
        json={"model": cfg["model"], "input": input_payload},
        timeout=60,
    )
    # 兼容部分 CLIP/vLLM 网关对纯文本仅接受 input="<str>" 而非 input=[{"text":...}]
    if r.status_code in (400, 422) and text_fallback is not None:
        r2 = cli.post(
            url,
            headers=headers,
            json={"model": cfg["model"], "input": text_fallback},
            timeout=60,
        )
        if r2.status_code < 400:
            r = r2
    if r.status_code >= 400:
        raise RuntimeError(f"多模态向量 API HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    vecs = llm_config._parse_embed_vectors(data, 1)
    if vecs:
        vec = vecs[0]
    else:
        vec = data["data"][0]["embedding"]
    normed = normalize_vec([float(x) for x in vec])
    if cfg.get("source") == "llm_config" and not cfg.get("dimension"):
        try:
            llm_repo.set_dimension(cfg["model_id"], len(normed))
        except Exception:
            pass
    return normed


def embed_text(text: str, model_id: str | None = None) -> list[float]:
    mid = active_model_id(model_id)
    if mid == LOCAL_VISUAL_HASH:
        return _fallback_embed_text(text, DEFAULT_FALLBACK_DIM)
    remote = _resolve_remote_cfg(mid)
    if remote:
        s = str(text or "")
        return _post_remote_embedding(remote, [{"text": s}], text_fallback=s)
    raise RuntimeError(f"未找到可用的多模态向量模型配置：{mid}")


def embed_image(image: bytes | str | Path, hint_text: str = "", model_id: str | None = None) -> list[float]:
    raw = image if isinstance(image, bytes) else Path(image).read_bytes()
    mid = active_model_id(model_id)
    if mid == LOCAL_VISUAL_HASH:
        return _fallback_embed_image(raw, hint_text=hint_text, dim=DEFAULT_FALLBACK_DIM)
    remote = _resolve_remote_cfg(mid)
    if remote:
        mime = _detect_image_mime(raw)
        b64 = base64.b64encode(raw).decode("ascii")
        data_uri = f"data:{mime};base64,{b64}"
        return _post_remote_embedding(remote, [{"image": data_uri}])
    raise RuntimeError(f"未找到可用的多模态向量模型配置：{mid}")


def status() -> dict[str, Any]:
    remote_list: list[dict[str, Any]] = []
    try:
        from .. import llm_config
        remote_list = [
            {
                "model_id": m["model_id"],
                "label": m["label"],
                "dimension": m.get("dimension") or 0,
                "provider": m.get("provider_name", ""),
            }
            for m in llm_config.list_models(kind="mm_embedding")
        ]
    except Exception:
        pass
    remote = _resolve_remote_cfg(None)
    if remote:
        return {
            "available": True,
            "degraded": False,
            "kind": "openai-compatible-multimodal",
            "model_id": remote["model_id"],
            "model": remote["model"],
            "label": remote.get("label") or remote["model"],
            "dimension": remote["dimension"] or DEFAULT_FALLBACK_DIM,
            "base_url": remote["base_url"],
            "source": remote.get("source", "remote"),
            "remote": remote_list,
            "note": "已接入多模态向量模型（共享图文向量空间）",
        }
    return {
        "available": True,
        "degraded": True,
        "kind": "visual-hash-fallback",
        "model_id": LOCAL_VISUAL_HASH,
        "model": LOCAL_VISUAL_HASH,
        "label": "离线视觉特征兜底（local-visual-hash）",
        "dimension": DEFAULT_FALLBACK_DIM,
        "base_url": "",
        "source": "fallback",
        "remote": remote_list,
        "note": "未配置远程多模态向量模型（可在「工具与服务 → 大模型配置」新增 mm_embedding 模型，或配置 CFD_MM_EMBED_* 环境变量），当前使用离线视觉特征+领域槽位兜底。",
    }
