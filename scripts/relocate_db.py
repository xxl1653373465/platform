# -*- coding: utf-8 -*-
"""交付库路径重定位（落地后补救工具，v3.57 配套）。

用途：打包时没指定 --target-root，拿到内网解压后发现目录和打包机不一样，
历史产物下载 / 版本列表 / 知识库原件定位失效 —— 用本工具把库内路径列
从旧根改写为新根，**不用回打包机重打**。

安全设计：
  * 改前自动整库备份（platform.db.bak-<时间戳>），失败可回滚；
  * 只改与打包脚本同一份**显式列白名单**（值本身是路径的列），
    聊天记录 / 知识库正文里的路径一律不碰；
  * 默认 dry-run 只报告，加 --apply 才真改；
  * 改完自动 integrity_check + 行数守恒核对。

用法（在解压后的平台根目录下，用随包运行时跑）：
  环境\\03-Python运行时\\runtime\\python.exe platform\\scripts\\relocate_db.py ^
      --old-root E:\\气动\\智能平台 --new-root D:\\智能平台            ← 先看报告
  环境\\03-Python运行时\\runtime\\python.exe platform\\scripts\\relocate_db.py ^
      --old-root E:\\气动\\智能平台 --new-root D:\\智能平台 --apply    ← 确认后真改

  GridStar 路径同理（可单独跑一次）：
      --old-root E:\\气动\\GS_Full-20261118174101 --new-root D:\\GS_Full --apply
  改完记得在 platform\\.env 里设 GS_ROOT=D:\\GS_Full。
"""
from __future__ import annotations

import argparse
import datetime
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]        # 单目录自包含架构下的项目根目录（platform/）
DB = ROOT / "data" / "platform.db"

# 与 core/relocate.py 及 pack_for_intranet.py 共享的显式路径列白名单
PATH_COLS = [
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
]


def variants_of(root: str):
    """(匹配前缀, 是否正斜杠风格)：盘符大小写 × 斜杠方向。"""
    out = []
    for r in {root, root[0].lower() + root[1:], root[0].upper() + root[1:]}:
        out.append((r, False))
        out.append((r.replace("\\", "/"), True))
    return out


def main():
    ap = argparse.ArgumentParser(description="交付库路径重定位（默认 dry-run）")
    ap.add_argument("--old-root", required=True, help="旧根，如 E:\\气动\\智能平台")
    ap.add_argument("--new-root", required=True, help="新根，如 D:\\智能平台")
    ap.add_argument("--apply", action="store_true", help="真改（默认只报告）")
    a = ap.parse_args()

    old = a.old_root.rstrip("\\/")
    new = a.new_root.rstrip("\\/")
    if old == new:
        print("[提示] 新旧根相同，无需处理")
        return 0
    if not DB.exists():
        print("[错误] 找不到数据库：", DB)
        return 1

    print("=" * 64)
    print("交付库路径重定位", "（APPLY 真改）" if a.apply else "（DRY-RUN 只报告）")
    print("库    ：", DB)
    print("旧根  ：", old)
    print("新根  ：", new)
    print("=" * 64)

    if a.apply:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = DB.with_name(f"platform.db.bak-{stamp}")
        # 整库热备份（backup API，WAL 安全），失败可回滚
        s = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        d = sqlite3.connect(str(bak))
        s.backup(d)
        d.close()
        s.close()
        print("[备份] 已整库备份 →", bak.name)

    con = sqlite3.connect(str(DB))
    cur = con.cursor()
    variants = variants_of(old)
    total = 0
    plans = []
    for tab, col in PATH_COLS:
        try:
            pk = [r[1] for r in cur.execute(f'PRAGMA table_info("{tab}")') if r[5]]
            rid = pk[0] if pk else "rowid"
            rows = cur.execute(
                f'SELECT "{rid}", "{col}" FROM "{tab}" WHERE "{col}" IS NOT NULL'
            ).fetchall()
        except sqlite3.OperationalError:
            continue
        for rid_val, val in rows:
            if not isinstance(val, str):
                continue
            for v, fwd in variants:
                if val.startswith(v):
                    nv = (new.replace("\\", "/") if fwd else new) + val[len(v):]
                    plans.append((tab, col, rid, rid_val, nv))
                    break
    # 按表汇总报告
    by_tab = {}
    for tab, col, *_ in plans:
        by_tab[f"{tab}.{col}"] = by_tab.get(f"{tab}.{col}", 0) + 1
    for k, n in sorted(by_tab.items()):
        print(f"  {k:<44} {n:>6} 行")
    total = len(plans)
    print(f"合计 {total} 行待改写")

    if not a.apply:
        con.close()
        print("\n这是预览。确认无误后加 --apply 真改。")
        return 0
    if not total:
        con.close()
        print("[完成] 没有需要改写的行")
        return 0

    before = {t: cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
              for t, _ in PATH_COLS if _table_exists(cur, t)}
    for tab, col, rid, rid_val, nv in plans:
        cur.execute(f'UPDATE "{tab}" SET "{col}"=? WHERE "{rid}"=?', (nv, rid_val))
    con.commit()

    ok = cur.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    after = {t: cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
             for t in before}
    conserved = before == after
    # 残留复核
    residue = 0
    for tab, col in PATH_COLS:
        if not _table_exists(cur, tab):
            continue
        residue += cur.execute(
            f'SELECT COUNT(*) FROM "{tab}" WHERE "{col}" LIKE ?', (old + "%",)
        ).fetchone()[0]
    con.close()

    print(f"\n[改写] {total} 行完成")
    print(f"[核验] integrity={'ok' if ok else 'FAIL'}，行数守恒={'是' if conserved else '否'}，旧根残留={residue}")
    if ok and conserved and residue == 0:
        print("[结论] 重定位成功。重启平台后历史产物即可正常下载。")
        return 0
    print("[警告] 核验未全过，可用备份文件回滚（改名覆盖 platform.db）")
    return 1


def _table_exists(cur, t):
    return bool(cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone())


if __name__ == "__main__":
    sys.exit(main())
