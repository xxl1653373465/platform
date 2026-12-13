"""存量知识条目回填多维分类。

新分面体系上线时，库里已有条目没有任何标签，界面会是空的。
本脚本按「标题 + 摘要 + 原 tags + 原 domain/model/part」跑规则打标，
把存量知识一次性归入 领域/学科/性质/对象/数模 五个维度。

用法（在项目根目录）：
    环境\\03-Python运行时\\runtime\\python.exe platform\\tools\\backfill_kb_facets.py

幂等：重复运行只会补齐缺失标签，不会重复插入（kb_entry_tag 有联合主键）。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 让脚本能 import 到 backend/app（脚本在 platform/tools 下）
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import init_db, query, one  # noqa: E402
from app.services.knowledge import facets  # noqa: E402


def main() -> None:
    init_db()
    facets.ensure_seed()
    entries = query("SELECT * FROM knowledge_entry")
    total_tagged = 0
    for e in entries:
        # 把原有的自由文本字段一起喂给规则引擎，最大化命中
        blob = " ".join(str(e.get(k) or "") for k in ("title", "summary", "tags", "domain", "model", "part", "source"))
        sug = facets.suggest_tags(blob, e.get("title", ""))
        ids = [s["tag_id"] for s in sug]

        # 原 domain 字段是「导弹 Ma6」这类写法，用归一函数补领域标签
        if e.get("domain"):
            code = facets._norm_domain(e["domain"])
            tid = f"domain:{code}"
            if one("SELECT tag_id FROM kb_tag WHERE tag_id=?", (tid,)) and tid not in ids:
                ids.append(tid)
        # 原 model 字段里若含 P-0x，补数模标签
        m = str(e.get("model") or "")
        for i in range(1, 6):
            code = f"P-0{i}"
            if code in m:
                tid = f"model:{code}"
                if one("SELECT tag_id FROM kb_tag WHERE tag_id=?", (tid,)) and tid not in ids:
                    ids.append(tid)

        # 性质兜底：规则没命中任何 nature 时，按语义关键词粗分，
        # 保证「成功经验库/失败教训库」不会因为漏标而空着。
        if not any(t.startswith("nature:") for t in ids):
            low = blob.lower()
            if any(w in low for w in ("失败", "报错", "故障", "排查", "重试", "教训")):
                ids.append("nature:failure")
            elif any(w in low for w in ("必须", "禁止", "默认", "口径", "规范")):
                ids.append("nature:reference")
            elif any(w in low for w in ("参数", "y+", "层数", "增长率", "尺寸")):
                ids.append("nature:param")
            else:
                ids.append("nature:success")

        if ids:
            facets.add_entry_tags(e["entry_id"], ids, origin="auto")
            total_tagged += 1
        print(f"  {e['entry_id']:<14} {str(e.get('title'))[:26]:<28} -> {len(ids)} 标签")

    print(f"\n回填完成：{total_tagged}/{len(entries)} 条目已归类")
    print("\n各视图库条目数：")
    for v in facets.list_views():
        print(f"  {v['name']:<12} {v['count']:>4}")
    print("\n各维度覆盖：")
    for f in facets.list_facets():
        print(f"  {f['name']:<10} 章节 {f['tag_count']:>3} · 已标注条目 {f['entry_count']:>4}")


if __name__ == "__main__":
    main()
