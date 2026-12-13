"""m002：历史数据修复（原 init_db 内的一次性清理块，原样搬移，幂等）。

1. 早期人工修复曾误写进 defect_round（随机主键 MF-*），先搬到 defect_manual_fix
   保留历史，再清理遗留轮次行，避免重启丢失人工修复记录。
2. 旧版本轮次记录用随机主键（dr-<随机>），与按轮次确定性主键（dr-r<轮次>）冲突，
   导致同一轮重复累积，清掉非 dr-r% 的遗留行。
3. base_model.version 归一为短版本号（v1.4）：历史 enable 曾把含模型前缀的
   全局键（DF-hole:v1.4）写进来，导致版本 bump 口径错乱。
"""
from __future__ import annotations

import json

VERSION = 2
NAME = "legacy_repair"


def upgrade(c) -> None:
    # 旧行只有 note 文本（格式「人工修复 <文件> · <缺陷名> · <方法1>/<方法2>；<备注>」），
    # 按该格式反解出 file/type/methods，解不出的留空由前端兜底显示。
    migrated_mf = False
    try:
        from app.services import defect_catalog as _dc
        for r in c.execute("SELECT * FROM defect_round WHERE round_id LIKE 'MF-%'").fetchall():
            d = dict(r)
            note = d.get("note") or ""
            fname, tkey, methods = "", "", []
            if note.startswith("人工修复 "):
                seg = note[len("人工修复 "):].split("；")[0].split(" · ")
                if len(seg) >= 1:
                    fname = seg[0].strip()
                if len(seg) >= 2:
                    tkey = _dc.type_of(seg[1].strip())["key"]
                if len(seg) >= 3:
                    methods = [x.strip() for x in seg[2].split("/") if x.strip()]
            c.execute("""INSERT OR IGNORE INTO defect_manual_fix
                (fix_id,round,file,type,methods_json,method_count,before_count,after_count,
                 simulated,matched,note,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (d.get("round_id"), d.get("round"), fname, tkey,
                 json.dumps(methods, ensure_ascii=False),
                 d.get("method_count") or len(methods),
                 d.get("before_count") or 0, d.get("after_count") or 0, 1, 0,
                 note, d.get("created_at")))
        # 已迁移但字段为空的早期行，再补一次（幂等）
        for r in c.execute("SELECT fix_id,note FROM defect_manual_fix "
                           "WHERE (file='' OR type='') AND note LIKE '人工修复 %'").fetchall():
            d = dict(r)
            seg = (d.get("note") or "")[len("人工修复 "):].split("；")[0].split(" · ")
            fname = seg[0].strip() if seg else ""
            tkey = _dc.type_of(seg[1].strip())["key"] if len(seg) >= 2 else ""
            methods = [x.strip() for x in seg[2].split("/") if x.strip()] if len(seg) >= 3 else []
            c.execute("UPDATE defect_manual_fix SET file=?,type=?,methods_json=? WHERE fix_id=?",
                      (fname, tkey, json.dumps(methods, ensure_ascii=False), d["fix_id"]))
        migrated_mf = True
    except Exception:
        # 搬迁失败绝不删 MF-* 原始行，防止历史人工修复记录永久丢失
        migrated_mf = False
    if migrated_mf:
        c.execute("DELETE FROM defect_round WHERE round_id NOT LIKE 'dr-r%'")
    else:
        c.execute("DELETE FROM defect_round WHERE round_id NOT LIKE 'dr-r%' AND round_id NOT LIKE 'MF-%'")
    c.execute("UPDATE base_model SET version=substr(version, instr(version, ':') + 1) "
              "WHERE instr(version, ':') > 0")
