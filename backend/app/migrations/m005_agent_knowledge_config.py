"""m005：智能体的知识与记忆配置通道（v3.50）。

背景
----
智能体此前只有 rag_mode（smart/always/off）一个知识开关，**没有**「查哪些库」
和「要不要用长期记忆」的配置：
- 知识检索只能按场景领域猜库，猜不中就查不到（通用工具参数库常年命中 0）；
- memory_param / memory_experience / memory_ledger 三张长期记忆表智能体从未读过，
  用户说「用上次记忆里的参数」时模型无路可走。

本迁移补三列，都是**真实生效**的：
- knowledge_libs_json：指定检索库（空=按库目录自动路由）。_knowledge_for 里
  优先级为「显式 library 参数 > 本配置 > 库目录路由 > 场景领域 > 全库」。
- memory_enabled：0 时主循环不注入长期记忆、recall_memory 工具回执说明已关闭。
- domain：业务领域，用于记忆/知识的领域过滤（与 knowledge_library.domain 同口径）。
"""
from __future__ import annotations

from . import add_columns

VERSION = 5
NAME = "agent_knowledge_config"


def upgrade(c) -> None:
    add_columns(c, "agent_def", (
        ("knowledge_libs_json", "TEXT"),
        ("memory_enabled", "INT DEFAULT 1"),
        ("domain", "TEXT")))
