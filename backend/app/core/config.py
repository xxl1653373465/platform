from __future__ import annotations
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]          # platform/
PLATFORM_ROOT = BASE_DIR.parent                          # E:\气动\智能平台
ENV_DIR = PLATFORM_ROOT / "环境"
DATA_DIR = PLATFORM_ROOT / "data"
FRONTEND_DIR = BASE_DIR / "frontend"

# ASCII junctions for milvus/onnx on Chinese paths (created by scripts/setup_env.ps1)
MILVUS_ENV = Path(os.environ.get("CFD_MILVUS_ENV", r"C:\CfdMilvusEnv"))
MILVUS_DB = MILVUS_ENV / "milvus_lite.db"
EMBED_MODEL_DIR = MILVUS_ENV / "models" / "bge-small-zh-v1.5"
COLLECTION = "gridstar_kb_chunk"
EMBED_DIM = 512

DB_PATH = DATA_DIR / "platform.db"
LOG_DIR = DATA_DIR / "logs"
GS_ROOT = Path(os.environ.get("GS_ROOT", r"E:\气动\GS_Full-20261118174101"))
GRIDSTAR_AGENT_ROOT = GS_ROOT / "GridStarAgent"
GRIDSTAR_EXE = GS_ROOT / "GridStar" / "GridStar.exe"
GRIDSTAR_MCP = os.environ.get("GRIDSTAR_MCP_ENDPOINT", "http://127.0.0.1:5656")
GRIDSTAR_MCP_SSE = GRIDSTAR_MCP + "/sse"
# 平台自有 MCP 薄封装（自 GridStarAgent/agent 移植）：由 services_mgr 拉起，
# 不再依赖外部 GridStarAgent 工程。GridStarAgent 的 res/skills、res/demo 仍被引用，
# 故 GRIDSTAR_AGENT_ROOT 保留。
GRIDSTAR_MCP_DIR = BASE_DIR / "backend" / "gridstar_mcp"

def _load_env_file() -> None:
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    # utf-8-sig：兼容带 BOM 的 .env（Windows 编辑器常见）。
    # 原 utf-8 读法会把首行键读成 "﻿LLM_BASE_URL"，导致首行配置静默失效。
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env_file()

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3.7-plus")

# Neo4j 可选（未启动时图谱降级 SQLite 投影层）。
# 必须在 _load_env_file() 之后读取，否则 .env 里的 NEO4J_* 会被忽略（v3.30 修复）。
# 密码不再在源码中留明文默认值：部署时写入 platform/.env（已 gitignore）。
NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")

for d in (DATA_DIR, LOG_DIR, DATA_DIR / "annotations", DATA_DIR / "knowledge",
          DATA_DIR / "projects", DATA_DIR / "models", DATA_DIR / "jobs",
          DATA_DIR / "datasets" / "missile"):
    d.mkdir(parents=True, exist_ok=True)

APP_NAME = "CFD 网格生成智能平台"
APP_VERSION = "1.0.0"

