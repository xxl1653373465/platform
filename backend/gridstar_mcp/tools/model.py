"""GridStar 训练模型业务域工具（自 GridStarAgent 合并适配）。

把「点云数据集与训练台里启用过的模型」变成可被 LLM 调用的部件识别入口：
  GetActiveModels          查询当前已启用（active）的点云部件识别模型清单
  RecognizePartsWithModel  按模型名解析出推理服务地址，调 C++ 入口（ProcessWithServer /
                           ClassifyMissile）对当前已导入的数模做 AI 部件分割

优先从训练服务（PART_TRAINING_URL / GRIDSTAR_TRAINING_URL / inference_server.ini）读取
/training/models，若未配置独立训练服务，自动回退查询平台本机后端
http://127.0.0.1:8010/api/v1/parts-studio/training/models。
"""
from __future__ import annotations

import configparser
import logging
import os
from pathlib import Path

import requests

from client import send_post_request

logger = logging.getLogger(__name__)

_INI_CANDIDATES = (
    Path(__file__).resolve().parents[3] / "res" / "inference_server.ini",
    Path(__file__).resolve().parents[2] / "res" / "inference_server.ini",
)
_TRAINING_TIMEOUT = 8
_DEFAULT_HOST = "127.0.0.1"
_PLATFORM_FALLBACK_URL = os.environ.get(
    "PLATFORM_API_URL", "http://127.0.0.1:8010/api/v1/parts-studio"
).rstrip("/")

_FUNCTION_BY_DOMAIN = {
    "aircraft": ("ProcessWithServer", {"serverHost": "", "serverPort": 9008, "outputDir": ""}),
    "plane": ("ProcessWithServer", {"serverHost": "", "serverPort": 9008, "outputDir": ""}),
    "missile": ("ClassifyMissile", {"serverHost": "", "serverPort": 9009, "outputDir": ""}),
}


def _load_ini() -> configparser.ConfigParser:
    cp = configparser.ConfigParser()
    for path in _INI_CANDIDATES:
        if path.is_file():
            try:
                cp.read(str(path), encoding="utf-8")
                break
            except Exception:
                logger.warning("读取 %s 失败，忽略", path)
    return cp


def _ini_host() -> str:
    env_host = os.environ.get("PART_INFERENCE_HOST", "").strip()
    if env_host:
        return env_host
    cp = _load_ini()
    host = cp.get("Server", "InferenceHost", fallback="").strip()
    return host or _DEFAULT_HOST


def _normalize_host(host: str) -> str:
    value = (host or "").strip()
    if value in ("", "127.0.0.1", "localhost", "::1"):
        return _ini_host()
    return value


def _candidate_model_urls() -> list[str]:
    urls: list[str] = []
    for env_key in ("PART_TRAINING_URL", "GRIDSTAR_TRAINING_URL"):
        val = os.environ.get(env_key, "").strip().rstrip("/")
        if val:
            urls.append(f"{val}/training/models")
    cp = _load_ini()
    ini_url = cp.get("Server", "TrainingUrl", fallback="").strip().rstrip("/")
    if ini_url:
        urls.append(f"{ini_url}/training/models")
    urls.append(f"{_PLATFORM_FALLBACK_URL}/training/models")
    seen = set()
    uniq = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def _fetch_active_models(timeout: float = _TRAINING_TIMEOUT) -> dict:
    last_err = "未配置训练服务"
    data = None
    for url in _candidate_model_urls():
        try:
            resp = requests.get(
                url,
                timeout=timeout,
                proxies={"http": None, "https": None},
            )
            resp.raise_for_status()
            body = resp.json()
            if isinstance(body, dict) and body.get("ok"):
                data = body
                break
            last_err = f"{url} 返回异常: {body}"
        except Exception as exc:  # noqa: BLE001
            last_err = f"{url} 不可达: {exc}"
    if data is None:
        return {"ok": False, "error": f"训练模型登记查询失败（{last_err}）"}

    models = []
    for m in data.get("models", []):
        if m.get("active"):
            models.append({
                "name": m.get("name"),
                "dataset_type": m.get("dataset_type"),
                "num_classes": m.get("num_classes"),
                "labels": m.get("label_names") or m.get("labels"),
                "host": _normalize_host((m.get("inference") or {}).get("host")),
                "port": (m.get("inference") or {}).get("port"),
                "metrics": m.get("metrics"),
            })
    return {"ok": True, "models": models, "active_by_domain": data.get("active", {})}


def _resolve_model(model_name: str) -> dict:
    info = _fetch_active_models()
    if not info.get("ok"):
        return {"error": info.get("error", "unknown")}
    for m in info["models"]:
        if m["name"] == model_name:
            if not m.get("host") or not m.get("port"):
                return {"error": f"模型 {model_name} 已激活但缺少推理 host/port"}
            if m.get("dataset_type") not in _FUNCTION_BY_DOMAIN:
                return {
                    "error": f"模型 {model_name} 的领域 {m.get('dataset_type')!r} 暂不支持"
                             f"（支持: {'/'.join(sorted(_FUNCTION_BY_DOMAIN))}）"
                }
            return {k: m[k] for k in ("name", "host", "port", "dataset_type", "num_classes")}
    names = [m["name"] for m in info["models"] if m.get("name")]
    return {
        "error": f"模型 {model_name!r} 未启用。当前启用的模型：{'、'.join(names) if names else '（无）'}"
    }


def GetActiveModels():
    """查询当前已启用（active）的点云 AI 部件识别模型清单。

    返回每个启用模型的名称、领域（aircraft/missile）、类别数、类别名与推理服务地址。
    只读查询，不连接 GridStar 本体，不改动任何工程数据。
    """
    info = _fetch_active_models()
    if not info.get("ok"):
        return {"status": "error", "result": info.get("error", "unknown error")}
    return {"status": "success", "result": info["models"]}


def RecognizePartsWithModel(modelName: str, outputDir: str = "D:/A_GridStarCode/output"):
    """使用指定的已启用点云 AI 模型，对当前已导入的数模执行自动部件分割。

    按模型登记的领域自动选择飞机（ProcessWithServer）或导弹（ClassifyMissile）推理入口，
    并自动填入该模型实例对应的推理 host 与 port，无需手工记忆端口。

    Args:
        modelName: 已启用模型的名称（先调用 GetActiveModels 查看）。
        outputDir: 点云文件和分割结果 JSON 的输出目录。
    """
    model = _resolve_model(modelName)
    if "error" in model:
        return {"status": "error", "result": model["error"]}

    function_name, template = _FUNCTION_BY_DOMAIN[model["dataset_type"]]
    params = dict(template)
    params["serverHost"] = model["host"]
    params["serverPort"] = int(model["port"])
    params["outputDir"] = outputDir
    logger.info("[RecognizePartsWithModel] %s -> %s(%s:%s)",
                model["name"], function_name, model["host"], model["port"])
    return send_post_request(function_name, params, timeout=360)
