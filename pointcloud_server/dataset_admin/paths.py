"""数据集管理服务的路径。

数据集根由环境变量 GRIDSTAR_DATASETS_ROOT 指定（默认 /mnt/51T/tangwenzong/datasets），
**必须与 TCP 数据集服务 dataset_manager_server.py 的 --root 指向同一个目录**——
两边同根，账才只有一本，GridStar 上传的与 WebUI 看到的才会是同一批文件。
"""
import os
from pathlib import Path

DEFAULT_ROOT = "/mnt/51T/tangwenzong/datasets"

DATASETS_DIR = Path(os.environ.get("GRIDSTAR_DATASETS_ROOT", DEFAULT_ROOT)).expanduser()
DOMAINS_PATH = DATASETS_DIR / "domains.json"
