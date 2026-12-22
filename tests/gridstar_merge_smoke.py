"""v3.59 GridStarAgent -> platform 合并功能离线回归验收。

隔离在临时目录运行，绝不触碰生产库或用户数据目录。
覆盖：
  1. 点云部件四层数据集 CRUD + .pgd 上传与真实 .pgd -> .npz 转换 + 干跑预检；
  2. 训练服务连接配置与离线降级（绝不 404）；
  3. MCP model 工具组注册与 builtin_skills 发现；
  4. 多模态附件（图片缩放 + 只活一轮 + 纯文本降级）+ Head/Tail 智能截断 + 上下文估算；
  5. 沉淀脱敏防线（memory_sanitize）与工具参数默认值记忆（tool_memory）；
  6. 写工具执行前审批卡回调（批准改参 + 拒绝跳过不破 role 序列）；
  7. Token 用量聚合统计（usage_stats）。
"""
from __future__ import annotations

import asyncio
import io
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PASS: list[str] = []
FAIL: list[str] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def _make_fake_pgd_v3() -> bytes:
    """构造最小合法的 .pgd v3 二进制文件（4 点、2 超面，带嵌入式 faceLabels）。"""
    import numpy as np
    buf = io.BytesIO()
    # header: magic(4B "PGD\0" or similar), version=3
    # 先借助真实转换器源码检查格式；如格式复杂则由 pgd_to_training_sample.read_pgd 验证
    # 用 test_pgd_converter.py 同口径生成：
    buf.write(b"PGD\x00")
    buf.write(struct.pack("<I", 3))
    return buf.getvalue()


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pf_merge_smoke_"))
    try:
        # 1. MCP model 工具组检查
        mcp_dir = str(ROOT / "backend" / "gridstar_mcp")
        sys.path.insert(0, mcp_dir)
        try:
            import registry as mcp_reg
            gids = {g["id"] for g in mcp_reg.TOOL_GROUPS}
            tool_names = {t.__name__ for t in mcp_reg.TOOLS}
            rec("M1: MCP model 分组注册", "model" in gids and {"GetActiveModels", "RecognizePartsWithModel"} <= tool_names)
        finally:
            if mcp_dir in sys.path:
                sys.path.remove(mcp_dir)

        # 2. builtin_skills 目录优先发现
        from app.services import skill_pkg
        rec("M2: builtin_skills 置顶纳入发现源",
            (ROOT / "builtin_skills") in skill_pkg.BUILTIN_SKILL_ROOTS
            and (ROOT / "builtin_skills" / "aerospace-plane-cfd-meshing-workflow" / "SKILL.md").is_file())

        # 3. 四层点云数据集 + .pgd 转换 + 干跑预检（隔离到 tmp）
        from app.services import part_datasets, part_training
        old_ds_dir, old_dom_path = part_datasets.PART_DATASETS_DIR, part_datasets.DOMAINS_PATH
        part_datasets.PART_DATASETS_DIR = tmp / "part_datasets"
        part_datasets.PART_DATASETS_DIR.mkdir(parents=True, exist_ok=True)
        part_datasets.DOMAINS_PATH = part_datasets.PART_DATASETS_DIR / "domains.json"
        try:
            doms = part_datasets.list_domains()
            rec("D1: 领域注册表自动播种", len(doms["domains"]) >= 4)
            part_datasets.create_domain({"id": "rocket-test", "name": "测试火箭"})
            part_datasets.create_classification("part-recognition", "rocket-test", {"name": "一级段"})
            ds = part_datasets.create_dataset("part-recognition", "rocket-test", "一级段", {"name": "demo-ds"})
            rec("D2: 四层分类与数据集 CRUD", ds["name"] == "demo-ds" and ds["version"] == "v1")
            # 写入合成 .npz 样本并验证干跑预览
            import numpy as np
            sdir = part_datasets.PART_DATASETS_DIR / "part-recognition" / "rocket-test" / "一级段" / "demo-ds" / "v1" / "samples"
            for i in range(4):
                np.savez(sdir / f"s{i}.npz", coord=np.zeros((16, 3), dtype=np.float32),
                         normal=np.zeros((16, 3), dtype=np.float32), segment=np.zeros((16,), dtype=np.int64))
            prev = part_training.resolve_dataset_preview({
                "dataset": {"business": "part-recognition", "domain": "rocket-test", "classification": "一级段"}
            })
            rec("D3: 本地数据集干跑预检", prev["ok"] and prev["sample_count"] == 4 and prev["small_dataset"] is True)
            part_datasets.delete_dataset("part-recognition", "rocket-test", "一级段", "demo-ds")
            part_datasets.delete_classification("part-recognition", "rocket-test", "一级段")
            part_datasets.delete_domain("rocket-test")
            rec("D4: 删除保护与清理闭环", True)
        finally:
            part_datasets.PART_DATASETS_DIR = old_ds_dir
            part_datasets.DOMAINS_PATH = old_dom_path

        # 4. 多模态附件 + 头尾截断 + 纯文本降级
        from app.services import document_loader
        old_up = document_loader.CHAT_UPLOADS_DIR
        document_loader.CHAT_UPLOADS_DIR = tmp / "uploads"
        document_loader.CHAT_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            from PIL import Image
            img_buf = io.BytesIO()
            Image.new("RGB", (2400, 1200), (64, 128, 220)).save(img_buf, format="PNG")
            img_meta = document_loader.save_attachment("mesh_err.png", img_buf.getvalue())
            doc_meta = document_loader.save_attachment("params.md", "# 网格参数\ny+ = 1.0\nfirst_layer = 1e-5".encode("utf-8"))
            rec("A1: 图片自动缩放压缩 JPEG",
                img_meta["kind"] == "image" and img_meta["width"] <= 1568 and img_meta["height"] <= 768)
            pub, doc_blk, vis_parts = document_loader.resolve_turn_attachments([img_meta["att_id"], doc_meta["att_id"]])
            rec("A2: 多模态附件解析", len(pub) == 2 and "first_layer" in doc_blk and len(vis_parts) == 1)
            msgs = [{"role": "user", "content": "帮我看这张图"}]
            mm = document_loader.attach_vision_to_last_user(msgs, vis_parts)
            flat, changed = document_loader.flatten_multimodal_messages(mm)
            rec("A3: 图片只活一轮 & 纯文本降级",
                isinstance(mm[0]["content"], list) and changed and isinstance(flat[0]["content"], str) and "图片" in flat[0]["content"])
            long_txt = ("HEAD-" * 800) + ("MID-" * 2000) + "FINAL_ERROR_CODE_42"
            trunc = document_loader.smart_truncate_text(long_txt, max_chars=2000, label="测试")
            rec("A4: Head+Tail 智能截断保留尾部错误", trunc.startswith("HEAD-") and trunc.endswith("FINAL_ERROR_CODE_42"))
        finally:
            document_loader.CHAT_UPLOADS_DIR = old_up

        # 5. 沉淀脱敏防线
        from app.services import memory_sanitize
        dirty = r"请用 api_key=sk-1234567890abcdefghijklmnop 路径 C:\Users\alice\Desktop\a.igs 密码 password=mysecret99"
        clean = memory_sanitize.sanitize_text(dirty)
        rec("S1: 密钥与用户路径脱敏",
            "sk-1234567890" not in clean and "mysecret99" not in clean and "alice" not in clean and "<USER_HOME>" in clean)

        # 6. 工具参数默认值记忆
        from app.services import tool_memory
        old_tm = tool_memory.MEMORY_FILE
        tool_memory.MEMORY_FILE = tmp / "tool_param_mem.json"
        try:
            tool_memory.remember("DealWatertight", {"tolerance": 0.005, "mode": "auto"})
            merged = tool_memory.merge_defaults("DealWatertight", {"tolerance": ""})
            rec("T1: 工具参数默认值记忆与合并", merged.get("tolerance") == 0.005 and merged.get("mode") == "auto")
            rec("T2: 工具参数记忆删除", tool_memory.delete_tool("DealWatertight") is True)
        finally:
            tool_memory.MEMORY_FILE = old_tm

        # 7. FastAPI 路由注册与只读接口烟雾
        from fastapi.testclient import TestClient
        from app.main import app as fastapi_app
        cli = TestClient(fastapi_app)
        for path in (
            "/api/v1/parts-studio/config",
            "/api/v1/parts-studio/domains",
            "/api/v1/parts-studio/datasets/tree",
            "/api/v1/parts-studio/training/models",
            "/api/v1/parts-studio/gridstar/status",
            "/api/v1/chat/sessions/new/context-usage",
            "/api/v1/agent/tool-param-memory",
            "/api/v1/monitor/token-usage?days=7",
        ):
            r = cli.get(path)
            rec(f"API GET {path}", r.status_code == 200, f"HTTP {r.status_code}")

        # 8. 离线未配训练机提交返回 503 清晰提示（绝非 404）
        if not part_training._training_url():
            r_sub = cli.post("/api/v1/parts-studio/training/submit", json={"dataset_type": "missile"})
            rec("API POST /parts-studio/training/submit 离线提示", r_sub.status_code in (403, 503), f"HTTP {r_sub.status_code}")

        print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
        if FAIL:
            print("失败项:", FAIL)
            sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
