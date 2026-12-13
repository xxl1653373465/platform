"""m004：分类维度删除墓碑（内置维度也允许用户删除）。

背景
----
用户口径：「有新增就应该有删除」——应用领域 / 学科方向这类内置维度也要能删。
但 ``facets.ensure_seed()`` 每次启动都用 INSERT OR IGNORE 补内置维度，
直接 DELETE 掉的话下次重启又会长回来，表现为「删了又出现」。

因此删除内置维度时写一行墓碑，ensure_seed 见到墓碑就跳过该维度（及其标签），
删除动作才是持久的。用户若重新建同名维度，走的是 create_facet 的新 id，不受影响。
"""
from __future__ import annotations

VERSION = 4
NAME = "facet_tombstone"


def upgrade(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS kb_facet_removed(
        facet_id TEXT PRIMARY KEY,
        name TEXT,
        removed_at TEXT)""")
