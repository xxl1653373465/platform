from __future__ import annotations
import asyncio, re, time
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from ..core.config import (
    APP_NAME, APP_VERSION, LLM_BASE_URL, LLM_MODEL, DATA_DIR, GRIDSTAR_AGENT_ROOT,
)
from ..core.db import one
from ..core import events
from ..core.security import current_user, require
from ..services import llm, llm_config
from ..services.knowledge import embed as embed_mod
from ..services.knowledge import vector_store
from ..services import graph

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health")
def health():
    return {"status": "ok", "app": APP_NAME, "version": APP_VERSION, "time": events.now()}


def _default_chat_cfg() -> dict:
    """当前默认对话模型配置（多服务商注册表优先，.env 兜底）。
    llm.py 重写后常量移到 core.config / llm_config，这里统一走 resolve。"""
    try:
        return llm_config.resolve(None, kind="chat")
    except Exception:
        return {"base_url": LLM_BASE_URL, "model": LLM_MODEL, "api_key": "", "label": LLM_MODEL}


@router.get("/meta")
def meta():
    cfg = _default_chat_cfg()
    return {"app": APP_NAME, "version": APP_VERSION, "pages": 9,
            "llm": {"base_url": cfg.get("base_url") or LLM_BASE_URL,
                    "model": cfg.get("model") or LLM_MODEL,
                    "configured": bool(cfg.get("api_key"))},
            "paths": {
                "data_dir": str(DATA_DIR),
                "exports_dir": str(DATA_DIR / "geometry" / "exports"),
                "annotations_dir": str(DATA_DIR / "annotations" / "defect"),
                "reports_dir": str(DATA_DIR / "geometry" / "reports"),
                "knowledge_dir": str(DATA_DIR / "knowledge"),
                "datasets_dir": str(DATA_DIR / "datasets" / "missile"),
                "demo_dir": str(GRIDSTAR_AGENT_ROOT / "res" / "demo"),
                "skills_dir": str(
                    (GRIDSTAR_AGENT_ROOT / "res" / "skills")
                    if (GRIDSTAR_AGENT_ROOT / "res" / "skills").exists()
                    else (GRIDSTAR_AGENT_ROOT / "skills")
                ),
            },
            "embedding": embed_mod.status(), "vector": vector_store.status(), "graph": graph.status()}


@router.get("/llm/status")
def llm_status(test: bool = False):
    models = llm.models()
    cfg = _default_chat_cfg()
    out = {"base_url": cfg.get("base_url") or LLM_BASE_URL,
           "configured": bool(cfg.get("api_key")),
           "model": cfg.get("model") or LLM_MODEL, "models": models}
    if test:
        try:
            r = llm.chat([{"role": "user", "content": "只回复四个字：连通成功"}], max_tokens=30, temperature=0)
            out.update({"ok": True, "reply": r["content"], "latency_ms": r["latency_ms"], "model": r["model"], "usage": r["usage"]})
        except Exception as exc:
            out.update({"ok": False, "error": str(exc)})
    return out


@router.get("/events")
async def sse(request: Request, stream: str = "all", last_event_id: int | None = None):
    header_id = request.headers.get("Last-Event-ID")
    try:
        start = int(last_event_id if last_event_id is not None else (header_id or request.query_params.get("seq") or 0))
    except Exception:
        start = 0
    if start <= 0:
        start = int((one("SELECT COALESCE(MAX(seq),0) m FROM domain_event") or {"m": 0})["m"])

    async def gen():
        seq = start
        last_ping = time.time()
        while True:
            if await request.is_disconnected():
                break
            corr = None
            if stream.startswith("task:"):
                corr = stream.split(":", 1)[1]
            evs = await asyncio.to_thread(events.events_since, seq, 200, corr, None)
            if evs:
                for ev in evs:
                    seq = ev["seq"]
                    yield events.sse_frame(ev)
                last_ping = time.time()
            else:
                if time.time() - last_ping > 15:
                    yield ": ping\n\n"
                    last_ping = time.time()
                await events.async_wait_for_change(seq, 5.0)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/logs/download")
def download_log(request: Request, name: str = "app"):
    require(current_user(request), "config")
    # name 只允许日志基名（字母数字_-）：原来直接拼路径，
    # ?name=../../xxx 可跳出 logs 目录读取任意 .log 后缀文件。
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", name or ""):
        return JSONResponse({"error": {"code": "BAD_REQUEST", "message": "非法日志名"}}, status_code=400)
    p = DATA_DIR / "logs" / f"{name}.log"
    if not p.exists():
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "日志不存在"}}, status_code=404)
    return FileResponse(str(p), filename=p.name)
