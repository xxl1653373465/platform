"""平台统一路径与运行时配置中心（单目录自包含架构）。

所有运行时（Python / 离线 wheel / 本地 ONNX 模型 / 可选 Neo4j）与业务数据
（SQLite / Milvus Lite / 知识库原件 / 多模态图片 / Skill / 演示 CAD 数模 / 工程产物）
均收敛在唯一项目根目录 `BASE_DIR`（即 `platform/`）之下：
  - `BASE_DIR / "runtime"` : Python 运行时、离线依赖包、本地模型权重、Neo4j
  - `BASE_DIR / "data"`    : SQLite、Milvus Lite、知识库、Skill、演示数模、产物与日志

跨机器/跨盘符零配置保障：
1. 先加载 `.env` 再解析全部路径与环境变量，任何路径均可通过 `.env` 覆盖；
2. 若项目解压在含中文路径下（如 `E:\\气动\\...`），自动在可写纯 ASCII 目录建立按路径哈希隔离的
   NTFS 目录联接（无需管理员权限，文件夹移动后自动重指），彻底规避 Milvus Lite / ONNX C++ 中文路径限制；
3. 若项目解压在纯英文路径下（如 `D:\\cfd_platform`），直接读写项目内目录，零外部联接。
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]          # 唯一项目根目录（platform/）
PLATFORM_ROOT = BASE_DIR                                # 兼容旧引用别名


def _load_env_file() -> None:
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    # utf-8-sig：兼容带 BOM 的 .env（Windows 编辑器常见）
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


# 必须在解析任何 os.environ 之前先加载 .env
_load_env_file()


def ensure_ascii_dir(target: Path, tag: str) -> Path:
    """确保供 C++ 扩展（Milvus Lite / ONNX Runtime）访问的目录拥有纯 ASCII 路径。

    物理数据始终存储在项目目录 `target` 内；仅在 Windows 且路径含非 ASCII 字符时，
    自动在用户可写纯英文目录下维护 `<tag>_<hash8>` 目录联接（mklink /J，免管理员权限）。
    """
    real = target.resolve()
    real.mkdir(parents=True, exist_ok=True)
    if os.name != "nt" or str(real).isascii():
        return real

    digest = hashlib.md5(str(real).lower().encode("utf-8")).hexdigest()[:8]
    leaf = f"{tag}_{digest}"
    candidates: list[Path] = []
    env_link_root = os.environ.get("CFD_ASCII_LINK_ROOT", "").strip()
    if env_link_root:
        candidates.append(Path(env_link_root))
    for base_str in (
        os.environ.get("PUBLIC", r"C:\Users\Public"),
        os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
        real.anchor or "C:\\",
        "C:\\",
    ):
        if base_str:
            candidates.append(Path(base_str) / "CfdPlatformLinks")

    for root in candidates:
        if not str(root).isascii():
            continue
        try:
            root.mkdir(parents=True, exist_ok=True)
            link = root / leaf
            if link.exists():
                try:
                    if link.resolve() == real:
                        return link
                    os.rmdir(link)
                except OSError:
                    continue
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(real)],
                capture_output=True,
                timeout=5,
                creationflags=0x08000000,
                check=False,
            )
            if link.exists() and link.resolve() == real:
                return link
        except OSError:
            continue
    return real


RUNTIME_DIR = Path(os.environ.get("CFD_RUNTIME_DIR") or (BASE_DIR / "runtime")).resolve()
ENV_DIR = RUNTIME_DIR                                   # 兼容旧引用别名

_BUNDLED_PY = RUNTIME_DIR / "python" / "python.exe"
_LEGACY_PY = BASE_DIR.parent / "环境" / "03-Python运行时" / "runtime" / "python.exe"
PYTHON_EXE = (
    Path(os.environ["CFD_PYTHON_EXE"])
    if os.environ.get("CFD_PYTHON_EXE")
    else (_BUNDLED_PY if _BUNDLED_PY.exists() else (_LEGACY_PY if _LEGACY_PY.exists() else Path(sys.executable)))
)

DATA_DIR = Path(os.environ.get("CFD_DATA_DIR") or (BASE_DIR / "data")).resolve()
FRONTEND_DIR = BASE_DIR / "frontend"
BUILTIN_SKILLS_DIR = BASE_DIR / "builtin_skills"
DOCS_DIR = DATA_DIR / "docs"

# Milvus Lite 向量库（物理位于 data/milvus）与本地 ONNX 模型（物理位于 runtime/models）
REAL_MILVUS_DIR = DATA_DIR / "milvus"
REAL_MODELS_DIR = RUNTIME_DIR / "models"
MILVUS_ENV = (
    Path(os.environ["CFD_MILVUS_ENV"])
    if os.environ.get("CFD_MILVUS_ENV")
    else ensure_ascii_dir(REAL_MILVUS_DIR, "milvus")
)
MILVUS_DB = MILVUS_ENV / "milvus_lite.db"
MODELS_ENV = (
    Path(os.environ["CFD_MODELS_ENV"])
    if os.environ.get("CFD_MODELS_ENV")
    else ensure_ascii_dir(REAL_MODELS_DIR, "models")
)
EMBED_MODEL_DIR = (
    MODELS_ENV / "bge-small-zh-v1.5"
    if (REAL_MODELS_DIR / "bge-small-zh-v1.5").exists() or not os.environ.get("CFD_MILVUS_ENV")
    else (MILVUS_ENV / "models" / "bge-small-zh-v1.5")
)
COLLECTION = "gridstar_kb_chunk"
EMBED_DIM = 512

DB_PATH = DATA_DIR / "platform.db"
LOG_DIR = DATA_DIR / "logs"


def _discover_gs_root() -> Path:
    """自动探测可选外部 GridStar 桌面引擎目录（优先环境变量 -> 项目内 runtime/gridstar -> 同级目录）。"""
    env_gs = os.environ.get("GS_ROOT", "").strip()
    if env_gs:
        return Path(env_gs)
    in_proj = RUNTIME_DIR / "gridstar"
    if in_proj.is_dir():
        return in_proj
    for anc in (BASE_DIR.parent, BASE_DIR.parent.parent):
        if anc and anc.is_dir():
            try:
                for cand in sorted(anc.glob("GS_Full*"), reverse=True):
                    if cand.is_dir():
                        return cand
            except OSError:
                continue
    return in_proj


GS_ROOT = _discover_gs_root()
GRIDSTAR_AGENT_ROOT = GS_ROOT / "GridStarAgent"
GRIDSTAR_EXE = (
    Path(os.environ["GRIDSTAR_EXE"])
    if os.environ.get("GRIDSTAR_EXE")
    else (GS_ROOT / "GridStar" / "GridStar.exe" if (GS_ROOT / "GridStar" / "GridStar.exe").exists() else GS_ROOT / "GridStar.exe")
)
# 演示 CAD 数模：优先使用项目内自包含的 data/demo，确保脱离外部 GridStar 安装包也可开箱演示
DEMO_DIR = (
    DATA_DIR / "demo"
    if (DATA_DIR / "demo").is_dir() or not (GRIDSTAR_AGENT_ROOT / "res" / "demo").is_dir()
    else (GRIDSTAR_AGENT_ROOT / "res" / "demo")
)

GRIDSTAR_MCP = os.environ.get("GRIDSTAR_MCP_ENDPOINT", "http://127.0.0.1:5656")
GRIDSTAR_MCP_SSE = GRIDSTAR_MCP + "/sse"
GRIDSTAR_MCP_DIR = BASE_DIR / "backend" / "gridstar_mcp"

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3.7-plus")

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")

for _d in (
    DATA_DIR,
    LOG_DIR,
    REAL_MILVUS_DIR,
    DATA_DIR / "annotations",
    DATA_DIR / "knowledge",
    DATA_DIR / "projects",
    DATA_DIR / "models",
    DATA_DIR / "jobs",
    DATA_DIR / "skills",
    DATA_DIR / "demo",
    DATA_DIR / "docs",
    DATA_DIR / "datasets" / "missile",
):
    _d.mkdir(parents=True, exist_ok=True)

APP_NAME = "CFD 网格生成智能平台"
APP_VERSION = "1.0.0"
