"""智能体核心包（移植自 E:\\气动\\DeepAgent\\deep_agent，已适配本平台）。

与平台既有模块的关系
--------------------
- 本包**只新增能力，不改既有确定性引擎**：mesh_engine.py 的 8 阶段顺序执行
  完全保留，两条路线并存，由 API 层的 mode 参数决定走哪条。
- 工具来源不再是 DeepAgent 的 GetToolGroups 分组机制，而是平台的
  capability.discover()（实时查库，新增/删除立即生效）。
- 知识来源接平台的 knowledge.facets.resolve_for()（DeepAgent 侧该通道原本是空的）。
- 持久化从 JSON 文件改为 SQLite，与平台其余数据同库同事务。

模块依赖（单向，无循环）
------------------------
    llm_stream  ─┐
    planner     ─┼─→ context ─→ agent_loop
    reflection  ─┤
    tool_exec   ─┘
    checkpoint  ─→ planner

底层 llm_stream / planner / reflection 零包内依赖，可单独测试。
"""
