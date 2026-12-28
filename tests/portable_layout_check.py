"""单目录全自包含架构与跨机零配置迁移完整性回归检查。

验证目标：
  P1 目录自包含完整性：runtime（python/models/wheels/neo4j）、data（platform.db/milvus/demo/docs/knowledge/skills）、
     一键启停脚本（启动平台.bat / 停止平台.bat）全部位于同一项目根目录下
  P2 运行时与离线依赖自给自足：requirements.txt 全部核心依赖均可由项目内 runtime/python 导入，且离线 wheel 齐全
  P3 零硬编码外部路径：backend/app、frontend/assets、scripts、pyrightconfig.json 中无开发机盘符或旧外部环境路径残留
  P4 中文路径 ASCII 自动联接与本地 ONNX 模型可用：MILVUS_DB / EMBED_MODEL_DIR 均为纯 ASCII 且物理落点在项目内，ONNX 512 维推理正常
  P5 跨盘符/跨目录解压自动路径重定位：模拟从旧机器路径解压至全新目录后，auto_relocate_if_needed 自动修正全部路径列且不改动对话正文
  P6 打包工具 dry-run 自检：pack_for_intranet.py 清单零缺失
"""
from __future__ import annotations

import importlib
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PASS: list[str] = []
FAIL: list[str] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    tag = "PASS" if ok else "FAIL"
    extra = f"  [{detail}]" if detail and not ok else ""
    print(f"{tag}  {name}{extra}")


def main() -> None:
    from app.core import config as cfg
    from app.core import relocate
    from app.services.knowledge import embed

    # ---- P1: 单目录结构完整性 ----
    required_paths = [
        "启动平台.bat",
        "停止平台.bat",
        ".env.example",
        "requirements.txt",
        "backend/app/main.py",
        "backend/app/core/config.py",
        "backend/app/core/relocate.py",
        "backend/gridstar_mcp/server.py",
        "frontend/index.html",
        "builtin_skills/missile-cfd-meshing-workflow/SKILL.md",
        "runtime/python/python.exe",
        "runtime/models/bge-small-zh-v1.5/model.onnx",
        "runtime/models/bge-small-zh-v1.5/tokenizer.json",
        "runtime/wheels",
        "runtime/neo4j/gridstar_neo4j.ps1",
        "runtime/neo4j/启动Neo4j.bat",
        "data/platform.db",
        "data/milvus/milvus_lite.db",
        "data/demo/missile.iges",
        "data/docs",
        "data/knowledge",
        "data/skills",
        "scripts/start_all.bat",
        "scripts/stop_all.bat",
        "scripts/pack_for_intranet.py",
    ]
    missing = [rel for rel in required_paths if not (ROOT / rel).exists()]
    rec("P1.1: 单一项目目录下代码/运行时/模型/向量库/业务库/演示数模/启停脚本全部齐备",
        not missing, f"missing={missing}")
    rec("P1.2: config.BASE_DIR / RUNTIME_DIR / DATA_DIR / DEMO_DIR 全部指向同一项目根目录内",
        cfg.BASE_DIR.resolve() == ROOT.resolve()
        and cfg.RUNTIME_DIR.resolve().is_relative_to(ROOT.resolve())
        and cfg.DATA_DIR.resolve().is_relative_to(ROOT.resolve())
        and cfg.DEMO_DIR.resolve().is_relative_to(ROOT.resolve()),
        f"BASE={cfg.BASE_DIR}, RUNTIME={cfg.RUNTIME_DIR}, DATA={cfg.DATA_DIR}, DEMO={cfg.DEMO_DIR}")

    # ---- P2: Python 运行时与离线 wheel 自给自足 ----
    rec("P2.1: 当前解释器即项目内 runtime/python/python.exe",
        Path(sys.executable).resolve() == (ROOT / "runtime/python/python.exe").resolve(),
        f"exe={sys.executable}")

    import_map = {
        "fastapi": "fastapi",
        "uvicorn": "uvicorn",
        "pymilvus": "pymilvus",
        "milvus-lite": "milvus_lite",
        "onnxruntime": "onnxruntime",
        "tokenizers": "tokenizers",
        "numpy": "numpy",
        "pypdf": "pypdf",
        "httpx": "httpx",
        "fastmcp": "fastmcp",
        "neo4j": "neo4j",
        "psutil": "psutil",
        "Pillow": "PIL",
        "python-multipart": "multipart",
    }
    bad_imports = []
    for pkg_name, mod_name in import_map.items():
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            bad_imports.append(f"{pkg_name}:{exc}")
    rec("P2.2: requirements.txt 全部 14 个锁定运行时依赖均可直接导入",
        not bad_imports, f"bad={bad_imports}")

    wheel_count = len(list((ROOT / "runtime/wheels").glob("*.whl")))
    rec("P2.3: runtime/wheels 离线依赖包完整（>=100 个 .whl）",
        wheel_count >= 100, f"wheels={wheel_count}")

    # ---- P3: 核心生产代码与配置零硬编码旧外部路径 ----
    forbidden_tokens = ("E:\\气动", "E:/气动", "C:\\CfdMilvusEnv", "C:/CfdMilvusEnv", "02-Milvus向量库")
    leaks = []
    scan_targets = [
        *(ROOT / "backend/app").rglob("*.py"),
        *(ROOT / "frontend/assets").rglob("*.js"),
        ROOT / "pyrightconfig.json",
        ROOT / "启动平台.bat",
        ROOT / "停止平台.bat",
        ROOT / "scripts/start_all.bat",
        ROOT / "scripts/stop_all.bat",
        ROOT / "scripts/run_backend.bat",
        ROOT / "scripts/start_backend.bat",
    ]
    for f in scan_targets:
        if not f.is_file():
            continue
        # config.py 保留一条向后兼容的 _LEGACY_PY 相对父目录探测，不含任何盘符字面量
        txt = f.read_text(encoding="utf-8", errors="replace")
        for tok in forbidden_tokens:
            if tok in txt:
                leaks.append(f"{f.relative_to(ROOT)} -> {tok}")
    rec("P3.1: 后端/前端/启停脚本/pyright 配置无硬编码盘符或外部 CfdMilvusEnv 依赖",
        not leaks, f"leaks={leaks[:10]}")

    bat_files = [
        ROOT / "启动平台.bat",
        ROOT / "停止平台.bat",
        *(ROOT / "scripts").glob("*.bat"),
        *(ROOT / "runtime/neo4j").glob("*.bat"),
    ]
    bad_bats = []
    for bf in bat_files:
        if not bf.is_file():
            continue
        raw = bf.read_bytes()
        bare_lf = b"\n" in raw.replace(b"\r\n", b"")
        non_ascii = not raw.isascii()
        has_chcp = b"chcp 65001" in raw.lower()
        if bare_lf or non_ascii or has_chcp:
            bad_bats.append(f"{bf.relative_to(ROOT)}(lf={bare_lf},non_ascii={non_ascii},chcp={has_chcp})")
    rec("P3.2: 全部 .bat 批处理严格采用纯 ASCII + Windows CRLF 换行（杜绝 cmd 偏移截断与 ShellExecute 弹窗）",
        not bad_bats, f"bad_bats={bad_bats}")

    # ---- P4: 中文路径 ASCII 联接与本地 ONNX BGE 模型可用 ----
    rec("P4.1: MILVUS_DB 与 EMBED_MODEL_DIR 均为纯 ASCII 路径且物理目标指回项目目录内",
        str(cfg.MILVUS_DB).isascii()
        and str(cfg.EMBED_MODEL_DIR).isascii()
        and cfg.MILVUS_DB.parent.resolve() == (ROOT / "data/milvus").resolve()
        and cfg.EMBED_MODEL_DIR.resolve() == (ROOT / "runtime/models/bge-small-zh-v1.5").resolve(),
        f"MILVUS_DB={cfg.MILVUS_DB}, EMBED_MODEL_DIR={cfg.EMBED_MODEL_DIR}")

    est = embed.status()
    vec = embed.embed("高超声速导弹边界层首层网格高度")
    rec("P4.2: 项目内本地 bge-small-zh-v1.5 ONNX 模型正常加载并产出 512 维向量",
        est.get("available") is True and len(vec) == 512,
        f"status={est}")

    # ---- P5: 跨机/换盘符自动路径重定位（隔离临时库验证） ----
    with tempfile.TemporaryDirectory(prefix="cfd_reloc_test_", ignore_cleanup_errors=True) as td:
        tp = Path(td)
        fake_root = tp / "NewMachine" / "cfd_platform"
        fake_data = fake_root / "data"
        fake_demo = fake_data / "demo"
        fake_skills = fake_root / "builtin_skills"
        (fake_data / "knowledge" / "lib-1").mkdir(parents=True)
        (fake_data / "knowledge" / "lib-1" / "doc.txt").write_text("ok", encoding="utf-8")
        fake_demo.mkdir(parents=True)
        (fake_demo / "missile.iges").write_text("iges", encoding="utf-8")
        (fake_skills / "cfd-meshing-workflow").mkdir(parents=True)
        (fake_skills / "cfd-meshing-workflow" / "SKILL.md").write_text("# skill", encoding="utf-8")

        tdb = fake_data / "test_reloc.db"
        con = sqlite3.connect(str(tdb))
        con.executescript(
            """
            CREATE TABLE app_setting(k TEXT PRIMARY KEY, v TEXT, updated_at TEXT);
            CREATE TABLE ingest_file(file_id TEXT PRIMARY KEY, raw_path TEXT);
            CREATE TABLE mesh_task(task_id TEXT PRIMARY KEY, mesh_file TEXT, model_path TEXT);
            CREATE TABLE skill(skill_id TEXT PRIMARY KEY, source_path TEXT);
            CREATE TABLE kb_multimodal_item(item_id INTEGER PRIMARY KEY, image_path TEXT);
            CREATE TABLE chat_message(message_id TEXT PRIMARY KEY, content TEXT);
            INSERT INTO app_setting VALUES('last_project_root', 'F:\\OldPC\\platform', '2026-01-01');
            INSERT INTO app_setting VALUES('last_data_dir', 'F:\\OldPC\\platform\\data', '2026-01-01');
            INSERT INTO ingest_file VALUES('f1', 'F:\\OldPC\\platform\\data\\knowledge\\lib-1\\doc.txt');
            INSERT INTO mesh_task VALUES('t1', 'F:\\OldPC\\platform\\data\\projects\\p1\\m.cgns', 'D:\\ExtGS\\GridStarAgent\\res\\demo\\missile.iges');
            INSERT INTO skill VALUES('s1', 'D:\\ExtGS\\GridStarAgent\\res\\skills\\cfd-meshing-workflow\\SKILL.md');
            INSERT INTO kb_multimodal_item VALUES(1, 'F:/OldPC/platform/data/knowledge/multimodal/a.png');
            INSERT INTO chat_message VALUES('m1', '聊天正文提及旧路径 F:\\OldPC\\platform\\data 不应被篡改');
            """
        )
        orig_base, orig_data, orig_demo, orig_skills = cfg.BASE_DIR, cfg.DATA_DIR, cfg.DEMO_DIR, cfg.BUILTIN_SKILLS_DIR
        try:
            cfg.BASE_DIR = fake_root
            cfg.DATA_DIR = fake_data
            cfg.DEMO_DIR = fake_demo
            cfg.BUILTIN_SKILLS_DIR = fake_skills
            changed = relocate.auto_relocate_if_needed(con)
            r_ing = con.execute("SELECT raw_path FROM ingest_file WHERE file_id='f1'").fetchone()[0]
            r_task = con.execute("SELECT mesh_file, model_path FROM mesh_task WHERE task_id='t1'").fetchone()
            r_sk = con.execute("SELECT source_path FROM skill WHERE skill_id='s1'").fetchone()[0]
            r_mm = con.execute("SELECT image_path FROM kb_multimodal_item WHERE item_id=1").fetchone()[0]
            r_msg = con.execute("SELECT content FROM chat_message WHERE message_id='m1'").fetchone()[0]
            changed_second = relocate.auto_relocate_if_needed(con)
        finally:
            cfg.BASE_DIR, cfg.DATA_DIR, cfg.DEMO_DIR, cfg.BUILTIN_SKILLS_DIR = orig_base, orig_data, orig_demo, orig_skills
            con.close()

        rec("P5.1: 模拟跨机解压后首次启动自动重定位全部路径列（含正反斜杠与外部数模/Skill 归并）",
            changed == 5
            and r_ing == str(fake_data / "knowledge" / "lib-1" / "doc.txt")
            and r_task[0] == str(fake_data / "projects" / "p1" / "m.cgns")
            and r_task[1] == str(fake_demo / "missile.iges")
            and r_sk == str(fake_skills / "cfd-meshing-workflow" / "SKILL.md")
            and r_mm == (fake_data / "knowledge" / "multimodal" / "a.png").as_posix(),
            f"changed={changed}, ing={r_ing}, task={r_task}, sk={r_sk}, mm={r_mm}")
        rec("P5.2: 对话正文列不受重定位影响，且二次启动快速通道 0 改写",
            "F:\\OldPC\\platform\\data" in r_msg and changed_second == 0,
            f"msg={r_msg}, second={changed_second}")

    # ---- P6: 打包脚本 dry-run 零缺失校验 ----
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/pack_for_intranet.py"), "--out", str(ROOT.parent / "_dry_run_pkg"), "--dry-run"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    rec("P6.1: pack_for_intranet.py --dry-run 校验全部打包白名单项 0 缺失",
        proc.returncode == 0 and "[缺失]" not in proc.stdout,
        proc.stdout[-400:] + proc.stderr[-200:])

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("单目录全自包含与跨机零配置迁移检查全部通过！")


if __name__ == "__main__":
    main()
