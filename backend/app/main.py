from __future__ import annotations
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ExceptionHandler
from typing import cast

from .core.config import APP_NAME, APP_VERSION, FRONTEND_DIR
from .core.db import init_db, log
from .core.errors import ApiError, api_error_handler, generic_error_handler
from .api import system, users, services, tasks, chat, knowledge, approvals, memory, models, tools, monitor, flow, graph, defect_ops, parts_ops, part_studio, geometry, kb_facets, agent_mode, llm_admin, agent_registry, taxonomy, mcp_gateway, multimodal_kb

@asynccontextmanager
async def lifespan(app: FastAPI):
    """v3.30：替换已废弃的 @app.on_event("startup")，启动逻辑原样调用 startup()；停机时回收子进程。"""
    startup()
    try:
        yield
    finally:
        try:
            from .core import http_pool
            await http_pool.aclose_all()
        except Exception:
            pass
        try:
            from .services.knowledge import vector_store
            cli = getattr(vector_store, "_client", None)
            if cli is not None and hasattr(cli, "close"):
                cli.close()
        except Exception:
            pass


_cors_raw = os.environ.get("CORS_ORIGINS", "*").strip()
_cors_origins = ["*"] if _cors_raw == "*" else [o.strip() for o in _cors_raw.split(",") if o.strip()]
app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)
# allow_origins=["*"] 与 allow_credentials=True 是 Fetch 规范的无效组合
# （浏览器会拒绝 wildcard 携带凭证）。本平台前后端同源、身份走 X-User-Id 头；
# 生产部署可通过 CORS_ORIGINS=https://a.local,https://b.local 收缩白名单。
app.add_middleware(CORSMiddleware, allow_origins=_cors_origins, allow_methods=["*"], allow_headers=["*"],
                   allow_credentials=False)
app.add_exception_handler(ApiError, cast(ExceptionHandler, api_error_handler))
app.add_exception_handler(Exception, generic_error_handler)

# monitor / agent_registry 必须先于 chat 注册：
# chat 的 /agents/{agent_id} 会遮蔽 /agents/activity、/agents/registry、/agents/mountable。
for r in (system.router, users.router, services.router, tasks.router, monitor.router, agent_registry.router,
          chat.router, knowledge.router, multimodal_kb.router,
          approvals.router, memory.router, models.router, tools.router, mcp_gateway.router, flow.router, graph.router, defect_ops.router, parts_ops.router, part_studio.router, geometry.router,
          kb_facets.router, agent_mode.router, llm_admin.router, taxonomy.router):
    app.include_router(r)


def startup():
    init_db()
    # 知识库多维分面：幂等 seed 内置维度/章节/视图库。
    # 单独 try 包裹，即使分面初始化异常也不影响其余模块启动（解耦）。
    try:
        from .services.knowledge import facets
        facets.ensure_seed()
    except Exception as exc:
        log("warn", "app", f"知识分面初始化失败：{exc}")
    # 统一分类体系：把历史单值分类（库/记忆的 domain、条目的分面标签）
    # 迁进跨模块关联表，幂等只补空。独立 try，失败不影响其余模块（解耦）。
    try:
        from .services import taxonomy
        taxonomy.migrate_legacy()
    except Exception as exc:
        log("warn", "app", f"统一分类迁移失败：{exc}")
    # 知识库库列表与分类对齐交互原型（幂等补空，不覆盖用户改动）。
    # 放在分类迁移之后：先把历史 domain 迁进关联表，再补齐原型库。
    try:
        from .services.knowledge import lib_seed
        st = lib_seed.ensure_proto_libraries()
        log("info", "app", f"知识库原型对齐：库 {st['total_libraries']} 个（新增 {st['added_libraries']}）")
    except Exception as exc:
        log("warn", "app", f"知识库原型对齐失败：{exc}")
    # 大模型配置中心：把 .env 的 LLM_* 种成默认 provider/model（幂等，已有则不动）
    try:
        from .services import llm_config
        llm_config.ensure_seed()
    except Exception as exc:
        log("warn", "app", f"模型配置种子失败：{exc}")
    # 智能体注册表：内置总调度 + 业务智能体种子（幂等）
    try:
        from .services import agent_registry
        agent_registry.ensure_seed()
    except Exception as exc:
        log("warn", "app", f"智能体注册表初始化失败：{exc}")
    # 统一分类默认归类：内置工具/MCP/Skill/智能体补默认章节（幂等只补空）。
    # 必须放在 agent_registry.ensure_seed 之后，否则内置智能体还没建出来。
    try:
        from .services import skill_pkg
        nb = skill_pkg.sync_builtin_skill_packages()
        if nb:
            log("info", "app", f"内置 Skill 包自动关联：补挂 {nb} 个目录包")
    except Exception as exc:
        log("warn", "app", f"内置 Skill 包自动关联失败：{exc}")
    try:
        from .services import taxonomy
        st = taxonomy.seed_default_tags()
        if st["seeded"]:
            log("info", "app", f"统一分类默认归类：补挂 {st['seeded']} 个对象")
    except Exception as exc:
        log("warn", "app", f"统一分类默认归类失败：{exc}")
    log("info", "app", f"{APP_NAME} {APP_VERSION} 启动")
    try:
        from .core.db import prune_old_records
        pr = prune_old_records()
        if pr["events_pruned"] or pr["logs_pruned"]:
            log("info", "app", f"历史滚动归档清理：事件 {pr['events_pruned']} 条，日志 {pr['logs_pruned']} 条")
    except Exception as exc:
        log("warn", "app", f"历史事件/日志清理失败：{exc}")
    try:
        from .services import services_mgr
        services_mgr.sync_status()
    except Exception as exc:
        log("warn", "app", f"服务状态同步失败：{exc}")


class NoCacheStatic(StaticFiles):
    """开发态静态资源：禁用强缓存。

    前端是无构建的原生 ES Module，浏览器会按 URL 缓存整个模块图。
    默认 StaticFiles 只发 ETag/Last-Modified，Chrome 对 module 脚本仍可能
    直接命中内存缓存 —— 改完 JS 刷新页面却仍跑旧代码，极易误判「改动没生效」。
    这里统一加 no-cache（允许协商缓存但每次必须回源校验），改文件即刻可见。
    """

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


app.mount("/assets", NoCacheStatic(directory=str(FRONTEND_DIR / "assets")), name="assets")


@app.get("/")
def index():
    return FileResponse(str(FRONTEND_DIR / "index.html"),
                        headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/favicon.ico")
def favicon():
    return JSONResponse({}, status_code=204)
