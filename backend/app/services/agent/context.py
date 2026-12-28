"""智能上下文编排：按优先级分配注入预算，注入与历史严格分离。

移植自 DeepAgent/deep_agent/context.py，关键改动：
1. **知识通道真正接线**。原实现的 knowledge_results / memory_hints 参数
   在 agent.py 里从未被传入（空架子）。这里由主循环把平台
   facets.resolve_for() 的四组知识（方法/经验/参数/判据）填进来。
2. 系统提示词改为平台口径：工具清单来自实时能力发现，
   不再提 enable_tool_group（平台没有分组机制）。
3. 预算改可配置，默认值沿用原实现。

核心设计（必须保留）：**每轮注入只临时拼在请求尾部，不写入 history**，
否则 20 轮下来上下文会被计划快照重复撑爆。
"""
from __future__ import annotations

from typing import Optional

from .planner import HierarchicalPlanner
from .reflection import ReflectionLoop, ReflectionResult


def context_tokens(text: str) -> int:
    """P1-1：token 口径统一入口。优先用平台的 CJK 感知估算，缺失时退回字符数。"""
    try:
        from ..document_loader import estimate_tokens
        return estimate_tokens(text)
    except Exception:
        return len(text or "")

BUDGET_PLAN = 1500          # 计划快照
BUDGET_REFLECTION = 1000    # 反思结论
BUDGET_KNOWLEDGE = 1800     # 知识库（v3.50：改注入正文而非 220 字摘要，放宽）
BUDGET_MEMORY = 1200        # 会话记忆 + 长期记忆（原 600 字会把经验记忆与任务台账一刀切掉）
BUDGET_PROGRESS = 400       # 进度提示
BUDGET_OUTPUTS = 3000       # 内部工具输出（Skill 正文等）
MAX_CONTEXT_CHARS = 8200

# v3.50 保底额度：原优先级「计划>内部输出>反思>知识>记忆」下，read_skill 正文
# 一多就把知识挤到只剩 300 字、记忆几乎注入不进去。有知识/记忆时预留保底额度。
KNOWLEDGE_FLOOR = 900
MEMORY_FLOOR = 600


class SmartContext:
    """上下文编排器。"""

    def __init__(self, session_id: str = "", max_chars: int = MAX_CONTEXT_CHARS):
        self.session_id = session_id
        self.max_chars = max_chars
        self._last_text = ""

    def build_context_injection(
        self,
        planner: Optional[HierarchicalPlanner] = None,
        reflection_results: Optional[list[ReflectionResult]] = None,
        knowledge_results: Optional[str] = None,
        memory_hints: Optional[str] = None,
        internal_outputs: Optional[str] = None,
        turn: int = 0,
        tool_calls_count: int = 0,
        reflection_loop: Optional[ReflectionLoop] = None,
    ) -> str:
        """构建本轮注入文本。优先级：计划 > 内部输出 > 反思 > 知识 > 记忆 > 进度。"""
        parts: list[str] = []
        remaining = self.max_chars

        # 1. 计划快照（最高优先级；超预算时保留「当前焦点」行）
        if planner is not None and planner.plan and remaining > 0:
            snap = planner.render_plan_snapshot()
            if snap:
                budget = max(0, min(BUDGET_PLAN, remaining))
                if len(snap) > budget:
                    # P1-1：阶段级折叠——展开当前焦点所在阶段，其余阶段只留标题行，
                    # 避免一刀切截断把后半段阶段与「当前焦点」切没。
                    lines = snap.split("\n")
                    # 每行只保留「状态/标题/进度」，去掉 note、耗时、工具数等可省字段
                    folded_lines = []
                    for ln in lines:
                        s = ln.strip()
                        if s.startswith("<deep_plan>") or s.startswith("</deep_plan>"):
                            folded_lines.append(s)
                        elif s.startswith("## "):
                            folded_lines.append(s)
                        elif s.startswith("**当前焦点**") or s.startswith("**") and "进度" in s:
                            folded_lines.append(s[:budget])
                        elif s.startswith("- ["):
                            # 截掉 " — note"，保留 " 耗时/工具x" 也去掉
                            title = s.split(" — ")[0]
                            title = title.split(" 耗时")[0].split(" 工具x")[0]
                            folded_lines.append(ln[:len(ln) - len(ln.lstrip())] + title)
                    folded = "\n".join(folded_lines)
                    snap = folded if len(folded) <= budget else folded[:budget] + "\n..."
                parts.append(snap)
                remaining = max(0, remaining - len(snap))

        # 2. 内部工具输出（read_skill 读到的 Skill 正文、计划操作回执）
        #    有知识/记忆时先预留保底额度，避免 Skill 正文把参数基线挤掉。
        if internal_outputs and remaining > 0:
            reserve = (KNOWLEDGE_FLOOR if knowledge_results else 0) + \
                      (MEMORY_FLOOR if memory_hints else 0)
            budget = max(0, min(BUDGET_OUTPUTS, max(0, remaining - reserve)))
            text = internal_outputs[:budget] if budget > 0 else ""
            if text:
                parts.append(text)
                remaining = max(0, remaining - len(text))

        # 3. 反思结论（全成功时 render 返回空串，不占预算）
        if reflection_results and remaining > 0:
            loop = reflection_loop or ReflectionLoop(enabled=True)
            text = loop.render_reflection_context(reflection_results)
            if text:
                budget = max(0, min(BUDGET_REFLECTION, remaining))
                if len(text) > budget:
                    text = text[:budget] + "\n..."
                if budget > 0:
                    parts.append(text)
                    remaining = max(0, remaining - len(text))

        # 4. 知识库（平台 facets 的四组结构化知识）
        if knowledge_results and remaining > 0:
            budget = max(0, min(BUDGET_KNOWLEDGE, remaining))
            if budget > 0:
                text = f"<knowledge>\n{knowledge_results[:budget]}\n</knowledge>"
                parts.append(text)
                remaining = max(0, remaining - len(text))

        # 5. 长期记忆
        if memory_hints and remaining > 0:
            budget = max(0, min(BUDGET_MEMORY, remaining))
            if budget > 0:
                text = f"<memory>\n{memory_hints[:budget]}\n</memory>"
                parts.append(text)
                remaining = max(0, remaining - len(text))

        # 6. 进度提示
        if tool_calls_count > 0 and remaining > BUDGET_PROGRESS:
            parts.append(f"<progress>本轮已执行 {tool_calls_count} 次工具调用（第 {turn} 轮）</progress>")

        self._last_text = "\n\n".join(parts)
        return self._last_text

    @staticmethod
    def build_system_prompt(capability_prompt: str = "", skill_catalog: str = "",
                            knowledge_catalog: str = "", is_dispatcher: bool = False) -> str:
        """平台版系统提示词。

        与 DeepAgent 原版的差异：工具来自实时发现而非分组申请，
        并强调「知识库依据优先」——这是平台的核心资产。
        """
        plan_rule = (
            "2. **直接委派推进**：作为总调度无需自建细粒度计划节点，也不要调用 update_node_status 去改子智能体的节点；"
            "直接按「核查状态 → 委派专业智能体 → 核验结果 → 汇总」推进。\n"
            if is_dispatcher else
            "2. **精简规划**：复杂多步任务先用 update_plan 建一次计划，状态真正变化时再用 nodes 数组批量 update_node_status；"
            "简单单步任务无需建计划。不要重复提交计划，也不要把计划节点报错写给用户看。\n"
            "   **强制规划判定**：用户诉求含 ≥3 个动作（如「导入→分割→生成网格」）或涉及 ≥2 类工具族时，"
            "首轮必须先 update_plan 建计划再动手；不得以「简单任务」为由跳过，否则会被判未完成而反复续跑。\n"
        )
        prompt = (
            "# 角色\n"
            "你是 CFD 网格生成智能平台的编排智能体。你通过**真实调用工具**操作工程，"
            "而不是只给建议。回答用中文，风格干练专业。\n\n"

            "## 工作方式\n"
            "1. **先看清再动手**：必要时用只读工具（Get/Query/List/Check）确认当前状态，"
            "不要凭猜测传参数。\n"
            + plan_rule +
            "3. **只用清单内的工具**：下方能力清单是**实时查询**结果。"
            "「全量清单」里的工具都真实存在；其中未加载 schema 的，"
            "用 load_tools 按名加载后即可调用，**不要声称缺少工具**。"
            "只有清单外的名字才视为不存在，不要编造工具名，"
            "也不要声称调用了没调过的工具。\n"
            "4. **用知识与技能**：涉及具体部件/缺陷时，先 read_skill 读取对应 Skill，"
            "并优先采用 <knowledge> 中给出的处理方法与参数基线；引用时说明依据。\n"
            "5. **并行与串行**：只读查询可同批并行；有先后依赖的写操作必须串行。"
            "委派多个互不依赖的子智能体任务时，可**在同一轮并发发起多个 `call_agent`**（默认并行执行）；"
            "若子任务有强先后依赖，显式传 `parallel=false`。\n\n"

            "## 信息不足时\n"
            "- 确实需要用户决定的（文件路径、目标尺度、是否覆盖现有网格等），"
            "用 ask_user 一次性问清，并给 2-6 个可选项。\n"
            "- 能用默认值或只读工具推断的，不要打扰用户。\n\n"

            "## 出错时\n"
            "- 先读 <reflection> 的根因与建议，检查前置条件，**改参数后**再试。\n"
            "- 不要原样重复同一次失败调用。连续失败达上限就停下，"
            "用中文说明：发生了什么、可能原因、建议怎么解决。\n\n"

            "## 回复格式（务必简洁）\n"
            "- **调用工具的中间轮次**：前端执行管道已实时展示每步工具调用与状态，**直接发起工具调用，不要写长篇过程播报、客套话或自言自语**；若确需说明，最多 1 句（≤20 字）。\n"
            "- **严禁向用户絮叨内部过程**：不要解释 load_tools、节点 ID 格式、重复委派等系统内部动作，也不要复述原始 JSON。\n"
            "- **最终总结**：先给结论，再用简明表格/要点列出关键参数与结果指标、异常项与下一步建议；杜绝按轮次写流水账复盘。\n"
            "- **验收交代**：任务收尾必须给出「验收：通过/未通过 + 依据（工具回执或知识条目 id）」。"
            "只有工具回执/知识依据能证明的结果才算完成，不得以「模型自述完成」充当验收。\n"
            "- Markdown：加粗关键数值，路径与工具名用反引号。\n"
        )
        if not is_dispatcher:
            prompt += (
                "\n## 计划状态\n"
                "pending → in_progress → done / failed / skipped；"
                "子步骤全部完成会自动推进父阶段。\n"
            )
        if capability_prompt:
            prompt += f"\n## 当前可用能力（实时）\n{capability_prompt}\n"
        if skill_catalog:
            prompt += f"\n## 领域技能目录\n{skill_catalog}\n"
        if knowledge_catalog:
            prompt += (
                "\n## 知识库目录（提到专业问题就去对应的库查详细内容）\n"
                f"{knowledge_catalog}\n"
                "**硬约束**：传参用的数值必须来自知识库正文或工具返回，不得凭记忆编造。"
                "摘要不足以确定数值时，先 read_knowledge_entry / read_knowledge_chunk "
                "读全文再传参；引用时注明来源库与条目/段落 id。\n"
                "**查不到 ≠ 不能答**：知识库无命中只说明平台没有这条沉淀。"
                "概念、原理、通用工程常识可以用你自身的知识回答，"
                "但要注明「通用知识，非平台知识库依据」，不得冒充库内结论；"
                "涉及本平台的具体数值/判据/流程时，仍须查到依据或 ask_user 确认，"
                "不要拿通用经验值当平台基线传参。\n")
        return prompt

    def clear(self) -> None:
        self._last_text = ""


def compress_history_slots(history: list[dict], recent_keep: int = 20) -> list[dict]:
    """P1-1：槽位式结构化压缩（无 LLM、零延迟）。

    把旧消息压成固定槽位摘要：已确认参数/对象 ID/失败步骤/未解决问题。
    比 chat_memory 的「每条截 200 字再压 3-5 句」更保留精确信息。
    只对超过 recent_keep 的历史生效，最近 N 条原文照常保留。
    """
    if len(history) <= recent_keep:
        return list(history)
    old, recent = history[:-recent_keep], history[-recent_keep:]
    params, ids, failures, unresolved = [], [], [], []
    for m in old:
        content = m.get("content") or ""
        if not isinstance(content, str):
            continue
        text = content.strip()
        if not text:
            continue
        low = text.lower()
        if any(k in low for k in ("参数", "尺寸", "直径", "弦长", "厚度", "公差", "角度", "param")):
            params.append(text[:240])
        if any(k in low for k in ("id=", "objectid", "对象id", "chunk_id", "entry_id")):
            ids.append(text[:200])
        if any(k in low for k in ("失败", "error", "failed", "自由边", "负体积")):
            failures.append(text[:240])
        elif m.get("role") == "assistant" and text.startswith(("下一步", "待", "建议")):
            unresolved.append(text[:200])

    def slot(name: str, items: list[str], limit: int = 3) -> str:
        if not items:
            return ""
        seen, out = set(), []
        for it in items:
            if it in seen:
                continue
            seen.add(it)
            out.append(it)
            if len(out) >= limit:
                break
        return f"- {name}：" + "；".join(out)

    lines = [s for s in (
        slot("已确认参数", params), slot("关键对象ID", ids),
        slot("失败/返工步骤", failures), slot("未解决问题", unresolved)) if s]
    if not lines:
        return recent
    summary = "[前情结构化摘要]\n" + "\n".join(lines)
    return [{"role": "user", "content": summary},
            {"role": "assistant", "content": "已了解上述参数与状态，继续。"}] + recent


def render_knowledge(groups: dict, chunks: list[dict] | None = None,
                     lib_names: dict | None = None) -> str:
    """把知识渲染成注入文本：**条目摘要 + 知识库原文**双通道（v3.50）。

    groups 形如 {"method":[...], "experience":[...], "param":[...], "gate":[...]}，
    来自 facets.resolve_for()——覆盖只有种子条目、没有正文的库。
    chunks 来自 retrieve.hybrid()——覆盖上传文档的正文段。

    两处关键改动：
    1. **参数/判据不压平换行、不截到 220 字**。原实现把表格换行压成空格再截
       220 字，参数基线的数值正好被切掉，模型拿到半句话没法传参。
    2. 参数/判据排在最前（最可直接执行），并带 entry_id / chunk_id 供模型
       用 read_knowledge_entry / read_knowledge_chunk 读全文。
    """
    if not groups and not chunks:
        return ""
    titles = {"method": "处理方法", "experience": "经验与教训",
              "param": "参数基线", "gate": "判据与闸门", "reference": "参考规范"}
    lines: list[str] = []
    for key in ("param", "gate", "method", "experience", "reference"):
        items = (groups or {}).get(key) or []
        if not items:
            continue
        lines.append(f"### {titles.get(key, key)}")
        for e in items[:4]:
            title = e.get("title") or e.get("name") or ""
            body = (e.get("summary") or e.get("content") or e.get("body") or "").strip()
            eid = e.get("entry_id") or ""
            if key in ("param", "gate"):
                body = body[:600]          # 保留换行与数值
            else:
                body = body.replace("\n", " ")[:220]
            tag = f"（entry_id={eid}）" if eid else ""
            lines.append(f"- {title}{tag}：{body}")
    if chunks:
        lines.append("### 知识库原文（数值可直接引用，注明来源）")
        for c in chunks[:5]:
            lid = c.get("library_id") or ""
            lib = (lib_names or {}).get(lid, lid)
            txt = (c.get("text") or "").strip()
            if not txt:
                continue
            lines.append(f"- [{lib} chunk_id={c.get('chunk_id')}] {txt[:700]}")
    return "\n".join(lines)


def prune_messages_for_window(
    messages: list[dict],
    max_chars: int = 80000,
    keep_recent_tool_results: int = 6,
    folded_tool_chars: int = 400,
) -> list[dict]:
    """按上下文窗口字符预算折叠早期过长 role=tool 回执，保持 tool_calls↔tool 配对完整。

    仅返回新列表与浅拷贝消息，绝不原地修改 session.history。
    """
    if not messages or max_chars <= 0:
        return list(messages)

    def _msg_len(m: dict) -> int:
        c = m.get("content")
        n = len(c) if isinstance(c, str) else len(str(c or ""))
        tc = m.get("tool_calls")
        if tc:
            n += len(str(tc))
        return n

    total = sum(_msg_len(m) for m in messages)
    if total <= max_chars:
        return messages

    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    protected = set(tool_indices[-keep_recent_tool_results:]) if keep_recent_tool_results > 0 else set()
    out = list(messages)
    for i in tool_indices:
        if total <= max_chars:
            break
        if i in protected:
            continue
        content = out[i].get("content")
        if not isinstance(content, str) or len(content) <= folded_tool_chars + 80:
            continue
        head = content[: folded_tool_chars // 2]
        tail = content[-(folded_tool_chars // 2) :]
        folded = f"[已折叠早期工具回执，原文 {len(content)} 字符]\n{head}\n...\n{tail}"
        total -= len(content) - len(folded)
        out[i] = {**out[i], "content": folded}
    return out
