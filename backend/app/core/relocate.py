"""数据库路径自愈与跨机自动重定位（随启动幂等执行）。

当整个项目目录被打包、压缩并解压到任意新机器、新盘符或新文件夹后，
`init_db()` 自动检测当前 `BASE_DIR` / `DATA_DIR` 与上次运行记录是否变化
（同时自动识别历史遗留的外部 `data/`、`GridStarAgent/res/demo`、`GridStarAgent/res/skills` 路径），
在单个事务中将显式路径列白名单批量改写为当前真实目录，彻底免去手工执行 `relocate_db.py`。

安全边界：
- 严格仅改写「值本身是文件系统路径」的白名单列，绝不触碰聊天消息正文、知识分块文本等业务内容列；
- 目录未发生移动且无历史外部路径残留时，仅做 1 次 `app_setting` 读取即返回（<0.5ms）。
"""
from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path

from . import config as cfg

logger = logging.getLogger(__name__)

# 显式路径列白名单（与 scripts/relocate_db.py 及 tests/pack_verify.py 保持一致，并纳入多模态样本表）
PATH_COLS: tuple[tuple[str, str], ...] = (
    ("mesh_artifact_version", "dir"),
    ("mesh_artifact_version", "mesh_file"),
    ("mesh_task", "mesh_file"),
    ("mesh_task", "model_path"),
    ("ingest_file", "raw_path"),
    ("inference_result", "sample_uri"),
    ("inference_job", "dataset_id"),
    ("inference_job", "model_dir"),
    ("training_run", "dataset_dir"),
    ("annotation_sample", "source_uri"),
    ("geometry_export", "out_path"),
    ("geometry_export", "source_path"),
    ("skill", "source_path"),
    ("knowledge_library", "folder"),
    ("memory_ledger", "artifacts"),
    ("flow_context", "dir"),
    ("defect_session", "dir"),
    ("kb_multimodal_item", "image_path"),
)


def _variants_of(prefix: str) -> list[tuple[str, bool]]:
    """生成某根路径的盘符大小写 × 正反斜杠匹配变体：(匹配前缀, 是否使用正斜杠)。"""
    clean = (prefix or "").rstrip("\\/")
    if len(clean) < 3:
        return []
    bases = {clean}
    if len(clean) >= 2 and clean[1] == ":":
        bases.add(clean[0].lower() + clean[1:])
        bases.add(clean[0].upper() + clean[1:])
    out: list[tuple[str, bool]] = []
    for b in sorted(bases):
        bs = b.replace("/", "\\")
        fs = b.replace("\\", "/")
        out.append((bs, False))
        if fs != bs:
            out.append((fs, True))
    return out


def _table_exists(cur: sqlite3.Cursor, table: str) -> bool:
    return (
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        is not None
    )


def _discover_legacy_mappings(
    cur: sqlite3.Cursor,
    cur_base: Path,
    cur_data: Path,
    cur_demo: Path,
    cur_skills: Path,
) -> list[tuple[str, str]]:
    """从库内代表性路径列自动识别未登记的历史旧根（零硬编码机器盘符）。"""
    mappings: dict[str, str] = {}
    probes = (
        ("ingest_file", "raw_path"),
        ("mesh_artifact_version", "dir"),
        ("inference_job", "dataset_id"),
        ("skill", "source_path"),
        ("mesh_task", "model_path"),
        ("kb_multimodal_item", "image_path"),
        ("defect_session", "dir"),
    )
    samples: list[str] = []
    for tab, col in probes:
        if not _table_exists(cur, tab):
            continue
        try:
            rows = cur.execute(
                f'SELECT DISTINCT "{col}" FROM "{tab}" WHERE "{col}" IS NOT NULL AND "{col}" <> "" LIMIT 20'
            ).fetchall()
            samples.extend(r[0] for r in rows if isinstance(r[0], str))
        except sqlite3.OperationalError:
            continue

    cur_data_s = str(cur_data).rstrip("\\/")
    cur_demo_s = str(cur_demo).rstrip("\\/")
    cur_skills_s = str(cur_skills).rstrip("\\/")
    cur_base_s = str(cur_base).rstrip("\\/")

    for raw in samples:
        norm = raw.replace("/", "\\")
        # 1) 识别 <old_prefix>\GridStarAgent\res\demo\<file> → 当前 data\demo
        m_demo = re.match(r"^([A-Za-z]:\\.+?\\GridStarAgent\\res\\demo)(?:\\(.+))?$", norm, flags=re.IGNORECASE)
        if m_demo:
            old_p, tail = m_demo.group(1), m_demo.group(2) or ""
            if old_p.lower() != cur_demo_s.lower() and (not tail or (cur_demo / tail).exists()):
                mappings[old_p] = cur_demo_s
            continue
        # 2) 识别 <old_prefix>\GridStarAgent\res\skills\<subpath> → 当前 builtin_skills
        m_sk = re.match(r"^([A-Za-z]:\\.+?\\GridStarAgent\\res\\skills)(?:\\(.+))?$", norm, flags=re.IGNORECASE)
        if m_sk:
            old_p, tail = m_sk.group(1), m_sk.group(2) or ""
            if old_p.lower() != cur_skills_s.lower() and (not tail or (cur_skills / tail).exists()):
                mappings[old_p] = cur_skills_s
            continue
        # 3) 识别 <old_prefix>\builtin_skills\<subpath> → 当前 builtin_skills
        m_bsk = re.match(r"^([A-Za-z]:\\.+?)\\builtin_skills(?:\\(.+))?$", norm, flags=re.IGNORECASE)
        if m_bsk:
            old_root, tail = m_bsk.group(1), m_bsk.group(2) or ""
            if old_root.lower() != cur_base_s.lower() and (not tail or (cur_skills / tail).exists()):
                mappings[old_root] = cur_base_s
            continue
        # 4) 识别 <old_prefix>\data\<subpath> → 当前 data 目录
        m_data = re.match(
            r"^([A-Za-z]:\\.+?\\data)\\((?:projects|knowledge|skills|datasets|annotations|geometry|models|jobs|demo|docs)\\.+)$",
            norm,
            flags=re.IGNORECASE,
        )
        if m_data:
            old_d, rel_sub = m_data.group(1), m_data.group(2)
            if old_d.lower() != cur_data_s.lower() and (cur_data / rel_sub).exists():
                mappings[old_d] = cur_data_s

    # 长前缀优先替换，防止父目录前缀先截断子目录规则
    return sorted(mappings.items(), key=lambda kv: len(kv[0]), reverse=True)


def auto_relocate_if_needed(con: sqlite3.Connection) -> int:
    """检查并自动将数据库内旧路径前缀重定位至当前项目目录，返回改写总行数。"""
    cur = con.cursor()
    if not _table_exists(cur, "app_setting"):
        return 0

    cur_base = cfg.BASE_DIR.resolve()
    cur_data = cfg.DATA_DIR.resolve()
    cur_demo = cfg.DEMO_DIR.resolve()
    cur_skills = cfg.BUILTIN_SKILLS_DIR.resolve()

    saved: dict[str, str] = {}
    for row in cur.execute(
        "SELECT k, v FROM app_setting WHERE k IN ('last_project_root', 'last_data_dir', 'relocate_gen')"
    ).fetchall():
        saved[str(row[0])] = str(row[1] or "")

    last_root = saved.get("last_project_root", "").strip()
    last_data = saved.get("last_data_dir", "").strip()
    relocate_gen = saved.get("relocate_gen", "")

    # 快速通道：目录未变且已完成过 v2 单目录归一重定位 → 直接返回
    if (
        relocate_gen == "single-root-v1"
        and last_root.lower() == str(cur_base).lower()
        and last_data.lower() == str(cur_data).lower()
    ):
        return 0

    rule_map: dict[str, str] = {}
    if last_data and last_data.lower() != str(cur_data).lower():
        rule_map[last_data.rstrip("\\/")] = str(cur_data).rstrip("\\/")
    if last_root and last_root.lower() != str(cur_base).lower():
        rule_map[last_root.rstrip("\\/")] = str(cur_base).rstrip("\\/")

    for old_p, new_p in _discover_legacy_mappings(cur, cur_base, cur_data, cur_demo, cur_skills):
        rule_map.setdefault(old_p, new_p)

    # 按旧前缀长度降序展开变体，保证更具体的子目录映射优先命中
    compiled_rules: list[tuple[str, bool, str]] = []
    for old_p, new_p in sorted(rule_map.items(), key=lambda kv: len(kv[0]), reverse=True):
        if old_p.lower() == new_p.lower():
            continue
        for var_prefix, use_fwd in _variants_of(old_p):
            target_prefix = new_p.replace("\\", "/") if use_fwd else new_p.replace("/", "\\")
            compiled_rules.append((var_prefix, use_fwd, target_prefix))

    updated_rows = 0
    if compiled_rules:
        for tab, col in PATH_COLS:
            if not _table_exists(cur, tab):
                continue
            try:
                pks = [r[1] for r in cur.execute(f'PRAGMA table_info("{tab}")').fetchall() if r[5]]
                pk_cols = pks if pks else ["rowid"]
                sel_pk = ", ".join(f'"{c}"' for c in pk_cols)
                where_pk = " AND ".join(f'"{c}"=?' for c in pk_cols)
                rows = cur.execute(
                    f'SELECT {sel_pk}, "{col}" FROM "{tab}" WHERE "{col}" IS NOT NULL AND "{col}" <> ""'
                ).fetchall()
            except sqlite3.OperationalError:
                continue

            updates: list[tuple] = []
            for r in rows:
                val = r[-1]
                if not isinstance(val, str):
                    continue
                pk_vals = tuple(r[:-1])
                for var_prefix, use_fwd, target_prefix in compiled_rules:
                    if val.startswith(var_prefix):
                        tail = val[len(var_prefix):]
                        if not tail or tail[0] in ("\\", "/"):
                            sep_tail = tail.replace("\\", "/") if use_fwd else tail.replace("/", "\\")
                            new_val = target_prefix + sep_tail
                            if new_val != val:
                                updates.append((new_val, *pk_vals))
                            break
            if updates:
                cur.executemany(f'UPDATE "{tab}" SET "{col}"=? WHERE {where_pk}', updates)
                updated_rows += len(updates)

    from .db import now as _now
    ts = _now()
    for k, v in (
        ("last_project_root", str(cur_base)),
        ("last_data_dir", str(cur_data)),
        ("relocate_gen", "single-root-v1"),
    ):
        cur.execute(
            "INSERT INTO app_setting(k,v,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at",
            (k, v, ts),
        )
    con.commit()
    if updated_rows:
        logger.info("数据库路径自愈完成：已自动重定位 %d 处路径至 %s", updated_rows, cur_base)
    return updated_rows
