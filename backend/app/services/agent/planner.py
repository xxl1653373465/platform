"""分层任务规划器（计划 → 阶段 → 步骤，每层带状态机）。

移植自 DeepAgent/deep_agent/planner.py，改动点：
1. **持久化改 SQLite**：原实现写 data/sessions/<sid>/deep_plan.json，
   现改为 agent_plan 表，与平台其余数据同库，换页/重启不丢。
2. **max_plan_depth 真正生效**：原实现读配置却不用、深度硬编码 3 层，
   这里改为递归建树并按配置裁剪超深节点。
3. 去掉 emoji 图标，改用中文状态标签（平台前端用自己的 pf-pill 渲染状态）。

状态流转：pending → in_progress → done / failed / skipped
子节点全部完成会自动把父节点推进为 done，并聚合耗时。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Optional

from ...repo import agent_repo

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"

STATUSES = (STATUS_PENDING, STATUS_IN_PROGRESS, STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED)

STATUS_LABELS = {
    STATUS_PENDING: "待开始",
    STATUS_IN_PROGRESS: "进行中",
    STATUS_DONE: "完成",
    STATUS_FAILED: "失败",
    STATUS_SKIPPED: "已跳过",
}

# 前端 pf-pill 只认 ok/warn/bad/info，这里给出映射，界面直接用
STATUS_TONE = {
    STATUS_PENDING: "info",
    STATUS_IN_PROGRESS: "warn",
    STATUS_DONE: "ok",
    STATUS_FAILED: "bad",
    STATUS_SKIPPED: "info",
}

TRANSITIONS = {
    STATUS_PENDING: {STATUS_IN_PROGRESS, STATUS_SKIPPED},
    STATUS_IN_PROGRESS: {STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED},
    STATUS_DONE: set(),                                   # 终态
    STATUS_FAILED: {STATUS_PENDING, STATUS_IN_PROGRESS},  # 允许重试
    STATUS_SKIPPED: set(),                                # 终态
}

# 合并计划时的「只进不退」偏序：终态 > 进行中/失败 > 待开始。
# 模型重提计划时带的 status 只在不低于当前状态时才采纳，已完成不会被抹回待开始。
_STATUS_RANK = {
    STATUS_PENDING: 0,
    STATUS_IN_PROGRESS: 1,
    STATUS_FAILED: 1,
    STATUS_DONE: 2,
    STATUS_SKIPPED: 2,
}


def _count_nodes(node: "PlanNode") -> int:
    """子树节点总数（不含自身）。"""
    return sum(1 + _count_nodes(c) for c in node.children)


def _recompute(node: "PlanNode") -> None:
    """合并后自底向上重算父节点状态与聚合耗时（与 _propagate_up 同口径）。"""
    for c in node.children:
        _recompute(c)
    if not node.children:
        return
    kids = node.children
    if all(c.status in (STATUS_DONE, STATUS_SKIPPED) for c in kids):
        node.status = STATUS_DONE
    elif any(c.status == STATUS_IN_PROGRESS for c in kids):
        node.status = STATUS_IN_PROGRESS
    elif any(c.status == STATUS_FAILED for c in kids):
        node.status = STATUS_FAILED
    else:
        node.status = STATUS_IN_PROGRESS   # 有子节点即视为已启动，与首次建树一致
    stamp = datetime.now().isoformat()
    if node.status == STATUS_IN_PROGRESS and not node.started_at:
        node.started_at = stamp
    if node.status in (STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED) and not node.completed_at:
        node.completed_at = stamp
    total = sum(c.duration_ms for c in kids)
    if total > node.duration_ms:
        node.duration_ms = total


def _fmt_dur(ms: int) -> str:
    """毫秒转可读时长。"""
    if ms < 1000:
        return f"{ms}ms"
    if ms < 60000:
        return f"{ms / 1000:.1f}s"
    return f"{ms // 60000}m{(ms % 60000) // 1000}s"


class PlanNode:
    """任务树节点。"""

    def __init__(self, node_id: str, title: str, status: str = STATUS_PENDING,
                 depth: int = 0, note: str = "", acceptance: str = ""):
        self.id = node_id
        self.title = title
        self.status = status
        self.depth = depth
        self.note = note
        # P1-2：可选验收标准，供终局评审核对（"面网格最小角>10°"等）
        self.acceptance = acceptance
        self.children: list["PlanNode"] = []
        self.parent: Optional["PlanNode"] = None
        self.created_at = datetime.now().isoformat()
        self.updated_at = self.created_at
        self.started_at: Optional[str] = None
        self.completed_at: Optional[str] = None
        self.duration_ms: int = 0
        self.tool_durations: list[int] = []

    def add_child(self, child: "PlanNode") -> None:
        child.parent = self
        child.depth = self.depth + 1
        self.children.append(child)

    def transition(self, new_status: str) -> bool:
        """按状态机流转；非法流转返回 False（不抛异常，交由上层给模型可读提示）。"""
        if new_status not in STATUSES:
            return False
        if new_status not in TRANSITIONS.get(self.status, set()):
            return False
        self.status = new_status
        self.updated_at = datetime.now().isoformat()
        if new_status == STATUS_IN_PROGRESS and not self.started_at:
            self.started_at = self.updated_at
        if new_status in (STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED):
            self.completed_at = self.updated_at
            if self.started_at:
                try:
                    start = datetime.fromisoformat(self.started_at)
                    self.duration_ms = int((datetime.now() - start).total_seconds() * 1000)
                except Exception:
                    pass
        if self.parent:
            self._propagate_up()
        return True

    def _propagate_up(self) -> None:
        """子节点变化时自动推进父节点并聚合耗时。"""
        if not self.parent:
            return
        siblings = self.parent.children
        all_done = all(c.status in (STATUS_DONE, STATUS_SKIPPED) for c in siblings)
        any_failed = any(c.status == STATUS_FAILED for c in siblings)
        any_running = any(c.status == STATUS_IN_PROGRESS for c in siblings)

        if all_done:
            new_status = STATUS_DONE
        elif any_running:
            new_status = STATUS_IN_PROGRESS
        elif any_failed:
            new_status = STATUS_FAILED if self.parent.status != STATUS_IN_PROGRESS else STATUS_IN_PROGRESS
        else:
            new_status = STATUS_PENDING

        if self.parent.status != new_status:
            self.parent.status = new_status
            self.parent.updated_at = datetime.now().isoformat()
            total = sum(c.duration_ms for c in siblings)
            if total > self.parent.duration_ms:
                self.parent.duration_ms = total
            self.parent._propagate_up()

    def progress(self) -> tuple[int, int]:
        """子树进度 (已完成, 总数)。叶子节点自身算 1。"""
        if not self.children:
            return (1, 1) if self.status in (STATUS_DONE, STATUS_SKIPPED) else (0, 1)
        done = total = 0
        for c in self.children:
            d, t = c.progress()
            done += d
            total += t
        return done, total

    def active_leaf(self) -> Optional["PlanNode"]:
        """当前焦点：按深度优先取第一个未完成的叶子。

        修复原 DeepAgent 实现的缺陷：原版只递归 in_progress 的子节点，
        而 update_node 不会把兄弟 pending 节点提为 in_progress，
        导致「阶段内第 1 步做完后，焦点直接跳到下一阶段」，
        同阶段剩余步骤被跳过。这里改为显式深度优先找未完成叶子。
        """
        if self.status in (STATUS_DONE, STATUS_SKIPPED):
            return None
        if not self.children:
            return self if self.status in (STATUS_PENDING, STATUS_IN_PROGRESS, STATUS_FAILED) else None
        for c in self.children:
            leaf = c.active_leaf()
            if leaf:
                return leaf
        return None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "title": self.title, "status": self.status,
            "depth": self.depth, "note": self.note,
            "acceptance": self.acceptance,
            "tone": STATUS_TONE.get(self.status, "info"),
            "label": STATUS_LABELS.get(self.status, self.status),
            "children": [c.to_dict() for c in self.children],
            "started_at": self.started_at, "completed_at": self.completed_at,
            "duration_ms": self.duration_ms, "tool_durations": self.tool_durations,
        }


class HierarchicalPlanner:
    """分层规划器。计划由 LLM 通过 update_plan 工具提交，本类只负责维护与渲染。

    用法：
        planner = HierarchicalPlanner(session_id, max_depth=3)
        planner.create_plan("p1", "导弹网格生成", [
            {"id": "1", "title": "几何导入", "children": [
                {"id": "1.1", "title": "打开工程"},
                {"id": "1.2", "title": "导入 IGES"}]},
            {"id": "2", "title": "面网格", "children": [...]},
        ])
    """

    def __init__(self, session_id: str, max_depth: int = 3):
        self.session_id = session_id
        self.max_depth = max(2, int(max_depth or 3))   # 至少计划+阶段两层
        self.plan: Optional[PlanNode] = None
        # P1-3：计划绑定创建它的 run 与用户诉求，跨任务时重建而非沿用
        self.run_id: str = ""
        self.user_text: str = ""
        self._load()

    # ---------------------------------------------------------- 持久化（SQLite）
    def _load(self) -> None:
        try:
            row = agent_repo.get_plan_row(self.session_id)
            if row and row.get("plan_json"):
                data = json.loads(row["plan_json"])
                if data:
                    self.plan = self._from_dict(data)
                    self.run_id = row.get("run_id") or ""
                    self.user_text = row.get("user_text") or ""
        except Exception as exc:
            logger.warning("计划加载失败：%s", exc)

    def _save(self) -> None:
        try:
            payload = json.dumps(self.plan.to_dict(), ensure_ascii=False) if self.plan else None
            title = self.plan.title if self.plan else ""
            done, total = self.plan.progress() if self.plan else (0, 0)
            agent_repo.upsert_plan(self.session_id, payload, title, done, total,
                                   self.run_id, self.user_text)
        except Exception as exc:
            logger.warning("计划保存失败：%s", exc)

    @staticmethod
    def _from_dict(data: dict, parent: Optional[PlanNode] = None) -> PlanNode:
        node = PlanNode(node_id=data.get("id", ""), title=data.get("title", ""),
                        status=data.get("status", STATUS_PENDING),
                        depth=data.get("depth", 0), note=data.get("note", ""),
                        acceptance=data.get("acceptance", "") or "")
        node.parent = parent
        node.started_at = data.get("started_at")
        node.completed_at = data.get("completed_at")
        node.duration_ms = data.get("duration_ms", 0)
        node.tool_durations = data.get("tool_durations", []) or []
        for cd in data.get("children", []) or []:
            node.children.append(HierarchicalPlanner._from_dict(cd, node))
        return node

    # ---------------------------------------------------------- 建树
    def _build(self, items: list, parent: PlanNode, respect_status: bool = False) -> int:
        """递归建子树，返回被深度限制裁掉的节点数。

        respect_status=True 时采纳入参里的 status（模型可直接提交已完成的步骤）；
        非法或缺省一律落 pending。首次建树与合并用的候选树都走这里。
        """
        dropped = 0
        for item in items or []:
            if parent.depth + 1 >= self.max_depth:
                # 超深：把标题并入父节点备注，不静默丢弃信息
                extra = item.get("title", "")
                if extra:
                    parent.note = (parent.note + "；" + extra).strip("；")
                dropped += 1
                continue
            want = item.get("status") if respect_status else None
            st = want if want in STATUSES else STATUS_PENDING
            node = PlanNode(node_id=item.get("id") or str(uuid.uuid4())[:8],
                            title=item.get("title", ""),
                            status=st, note=item.get("note", ""),
                            acceptance=str(item.get("acceptance") or "")[:500])
            if st == STATUS_IN_PROGRESS:
                node.started_at = node.created_at
            elif st in (STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED):
                node.started_at = node.started_at or node.created_at
                node.completed_at = node.created_at
            parent.add_child(node)
            dropped += self._build(item.get("children", []), node, respect_status)
        return dropped

    def create_plan(self, plan_id: str, title: str, phases: list) -> str:
        """创建计划；**已存在时改为幂等合并**，绝不把已有进度清零。

        原实现是全量重建（_build 一律落 pending）：模型每重提一次计划就把已完成
        的步骤抹回待开始 → 每轮注入的快照显示「进度 0/N」→ 模型以为计划没建对
        又换个 id 重建一次，形成死循环（实测某轮 29 次调用里 18 次是 update_plan，
        跑完 10 分钟计划仍是 0/8）。现在：结构未变直接 no-op；结构有变按 id/标题
        匹配，保留已有状态、起止时间与耗时。
        """
        if not plan_id or not title:
            return "Error: 计划必须有非空的 id 与 title"

        cand = PlanNode(node_id=plan_id, title=title, status=STATUS_IN_PROGRESS, depth=0)
        dropped = self._build(phases, cand, respect_status=True)

        if self.plan is None:
            for phase in cand.children:
                if phase.children:
                    phase.status = STATUS_IN_PROGRESS
            self.plan = cand
            self._save()
            done, total = cand.progress()
            msg = (f"计划已创建：{title}，共 {len(cand.children)} 个阶段 / {total} 个步骤，"
                   f"当前 {done}/{total} 完成")
            if dropped:
                msg += f"（{dropped} 个超出 {self.max_depth} 层深度的节点已并入上级备注）"
            return msg + "。后续推进只用 update_node_status，不要重复调用 update_plan。"

        return self._merge_plan(cand, dropped)

    def reset_for_new_task(self, run_id: str, user_text: str) -> None:
        """P1-3：归档旧计划并清空内存，供新一轮任务重建。

        由主循环在新用户消息被判定为「与当前计划无关的新任务」时调用。
        """
        try:
            agent_repo.archive_plan(self.session_id)
        except Exception as exc:
            logger.warning("归档旧计划失败：%s", exc)
        self.plan = None
        self.run_id = run_id or ""
        self.user_text = (user_text or "")[:500]

    def bind_run(self, run_id: str, user_text: str) -> None:
        """把当前任务绑定到本次 run（首次建计划前调用）。"""
        if not self.run_id:
            self.run_id = run_id or ""
            self.user_text = (user_text or "")[:500]

    def reopen_completed_for_acceptance(self) -> bool:
        """P1-审查 M1：终局验收未通过时，把最近完成的叶子退回 in_progress，
        使 is_complete() 变 False、驱动 auto_continue 真正继续而非直接收尾。
        这是验收层的显式回滚，绕过 done 终态（模型自身仍不得 done→in_progress）。
        """
        if self.plan is None:
            return False

        def last_done(n):
            if n.status == STATUS_DONE and not n.children:
                return n
            for c in n.children:
                got = last_done(c)
                if got is not None:
                    return got
            return None

        target = last_done(self.plan)
        if target is None:
            return False
        target.status = STATUS_IN_PROGRESS
        self._save()
        return True

    # ---------------------------------------------------------- 幂等合并
    @staticmethod
    def _norm(s) -> str:
        """匹配用归一化键：去空白、转小写、统一 -/_（模型常改 id 写法）。"""
        return "".join(str(s or "").split()).lower().replace("-", "").replace("_", "")

    @classmethod
    def _sig(cls, node: PlanNode) -> tuple:
        """结构指纹：只看 id/标题/层级，不看状态与计时。"""
        return (cls._norm(node.id), cls._norm(node.title),
                tuple(cls._sig(c) for c in node.children))

    def signature(self) -> str:
        """状态指纹：供主循环判断「计划是否真的变了」，避免每轮空发 plan_update。"""
        if not self.plan:
            return ""

        def walk(n: PlanNode) -> tuple:
            return (n.id, n.title, n.status, tuple(walk(c) for c in n.children))

        return json.dumps(walk(self.plan), ensure_ascii=False)

    @staticmethod
    def _coerce_status(node: PlanNode, want: str) -> bool:
        """采纳入参状态，但**只允许前进**：已完成的节点不会被改回待开始。"""
        if want not in STATUSES or want == node.status:
            return False
        if _STATUS_RANK.get(want, 0) < _STATUS_RANK.get(node.status, 0):
            return False
        # 状态机不允许 pending/failed 直达终态，先补一次 in_progress
        if node.status in (STATUS_PENDING, STATUS_FAILED) and want in (
                STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED):
            node.transition(STATUS_IN_PROGRESS)
        return node.transition(want)

    def _match(self, nk: PlanNode, olds: list, used: set) -> Optional[PlanNode]:
        """先按 id 匹配，再按标题匹配（模型换 id 写法时仍能认出同一步）。"""
        nid = self._norm(nk.id)
        for ok in olds:
            if id(ok) not in used and nid and self._norm(ok.id) == nid:
                return ok
        nt = self._norm(nk.title)
        for ok in olds:
            if id(ok) not in used and nt and self._norm(ok.title) == nt:
                return ok
        return None

    def _merge_children(self, old_parent: PlanNode, new_parent: PlanNode) -> tuple:
        """逐层合并子节点，返回 (保留, 新增, 移除) 计数。"""
        kept = added = removed = 0
        olds = list(old_parent.children)
        used: set = set()
        merged: list[PlanNode] = []
        for nk in new_parent.children:
            ok = self._match(nk, olds, used)
            if ok is None:
                merged.append(nk)
                added += 1 + _count_nodes(nk)
                continue
            used.add(id(ok))
            ok.title = nk.title or ok.title
            ok.id = nk.id or ok.id        # 采纳新 id，模型后续 update_node_status 才对得上
            if nk.note:
                ok.note = nk.note
            if nk.acceptance:
                ok.acceptance = nk.acceptance
            self._coerce_status(ok, nk.status)
            k, a, r = self._merge_children(ok, nk)
            kept += 1 + k
            added += a
            removed += r
            merged.append(ok)
        for ok in olds:
            if id(ok) in used:
                continue
            # 已完成的旧节点即使没出现在新提交里也保留，不抹掉已做的工作；
            # 未完成的视为模型主动删除，避免残留节点把计划永久卡在「未完成」。
            if ok.status in (STATUS_DONE, STATUS_SKIPPED):
                merged.append(ok)
                kept += 1
            else:
                removed += 1
        old_parent.children = merged
        for c in merged:
            c.parent = old_parent
            c.depth = old_parent.depth + 1
        return kept, added, removed

    @classmethod
    def _collect_titles(cls, node: PlanNode) -> set[str]:
        out: set[str] = set()
        for c in node.children:
            nt = cls._norm(c.title)
            if nt:
                out.add(nt)
            out.update(cls._collect_titles(c))
        return out

    @classmethod
    def _is_same_task(cls, old: PlanNode, cand: PlanNode) -> bool:
        """区分「同一任务内模型抖动 plan_id」与「跨任务全新计划」。

        模型在同一轮任务里重提计划时经常把 plan_id 换写法（如 missile_mesh_flow
        → missile_mesh_v2 → missile_cfd_meshing），但计划标题相同或阶段/步骤标题有交集。
        只有当 plan_id、计划标题均变化且子孙节点标题零交集时，才视为全新任务重建。
        """
        if cls._norm(old.id) == cls._norm(cand.id):
            return True
        if cls._norm(old.title) and cls._norm(old.title) == cls._norm(cand.title):
            return True
        old_titles = cls._collect_titles(old)
        cand_titles = cls._collect_titles(cand)
        return bool(old_titles and cand_titles and (old_titles & cand_titles))

    def _merge_plan(self, cand: PlanNode, dropped: int) -> str:
        old = self.plan
        assert old is not None      # 调用方已保证存在旧计划
        # P1-3：全新任务（plan_id/标题/步骤均无交集）按新计划重建，不继承旧任务的已完成节点；
        # 同一任务内模型抖动 plan_id 则走下方幂等合并并采纳新 plan_id，防止进度清零死循环。
        if not self._is_same_task(old, cand):
            for phase in cand.children:
                if phase.children:
                    phase.status = STATUS_IN_PROGRESS
            self.plan = cand
            self._save()
            done, total = cand.progress()
            return (f"检测到新计划 id（{cand.title}），已按新任务重建，"
                    f"进度 {done}/{total}。旧任务计划已归档。")
        old.id = cand.id or old.id
        same_struct = (self._sig(old) == self._sig(cand))
        state_before = self.signature()
        old.title = cand.title or old.title
        if cand.note:
            old.note = cand.note
        kept, added, removed = self._merge_children(old, cand)
        _recompute(old)
        self.plan = old
        self._save()
        done, total = old.progress()
        if same_struct and self.signature() == state_before:
            return (f"计划已存在且结构未变：{old.title}，进度 {done}/{total}。"
                    "无需重建；推进节点状态请调用 update_node_status。")
        msg = (f"计划已合并更新：{old.title}，进度 {done}/{total}"
               f"（保留 {kept} 个已有节点的状态与耗时，新增 {added} 步，移除 {removed} 步）")
        if dropped:
            msg += f"（{dropped} 个超出 {self.max_depth} 层深度的节点已并入上级备注）"
        return msg + "。后续推进只用 update_node_status，不要重复调用 update_plan。"

    # ---------------------------------------------------------- 状态操作
    def _find_node(self, node_id: str, root: Optional[PlanNode] = None) -> Optional[PlanNode]:
        root = root if root is not None else self.plan
        if root is None:
            return None
        if root.id == node_id:
            return root
        for c in root.children:
            found = self._find_node(node_id, c)
            if found:
                return found
        return None

    def update_node(self, node_id: str, new_status: str, note: str = "") -> str:
        node = self._find_node(node_id)
        if not node:
            return f"Error: 找不到节点 {node_id}"
        if note:
            node.note = note
        if node.status == new_status:
            return f"节点「{node.title}」已经是{STATUS_LABELS.get(new_status, new_status)}状态"
        # P1-3：父子一致性——父节点不得越过未完成子节点直接标完成/跳过。
        if (node.children and new_status in (STATUS_DONE, STATUS_SKIPPED)):
            unfinished = [c.title for c in node.children
                          if c.status not in (STATUS_DONE, STATUS_SKIPPED)]
            if unfinished:
                return (f"Error: 节点「{node.title}」仍有 {len(unfinished)} 个未完成子节点"
                        f"（{('、'.join(unfinished[:5]))}），不能标记为"
                        f"{STATUS_LABELS.get(new_status, new_status)}。"
                        "请先完成或跳过全部子节点；父节点会自动推进。")
        # 宽容处理：pending 直接跳终态时自动补一次 in_progress，
        # 免得模型因状态机过严白白多一轮往返。
        if node.status == STATUS_PENDING and new_status in (STATUS_DONE, STATUS_FAILED):
            node.transition(STATUS_IN_PROGRESS)
        if not node.transition(new_status):
            return (f"Error: 不能将「{node.title}」从{STATUS_LABELS.get(node.status, node.status)}"
                    f"变为{STATUS_LABELS.get(new_status, new_status)}")
        self._save()
        done, total = self.plan.progress() if self.plan else (0, 0)
        active = self.active_leaf()
        return (f"节点「{node.title}」已更新为{STATUS_LABELS[new_status]}，计划进度 {done}/{total}"
                + (f"，当前焦点：{active.title}" if active else ""))

    def record_tool_duration(self, duration_ms: int) -> None:
        leaf = self.active_leaf()
        if leaf:
            leaf.tool_durations.append(int(duration_ms))
            self._save()

    def active_leaf(self) -> Optional[PlanNode]:
        return self.plan.active_leaf() if self.plan else None

    def is_complete(self) -> bool:
        """计划是否全部完成——主循环据此判断能否收尾，防止早停。"""
        if not self.plan:
            return True
        done, total = self.plan.progress()
        return total > 0 and done >= total

    def current_focus(self) -> str:
        leaf = self.active_leaf()
        if leaf:
            return f"当前阶段：{leaf.title}（{STATUS_LABELS.get(leaf.status, leaf.status)}）"
        if self.plan:
            done, total = self.plan.progress()
            if done >= total:
                return "所有任务已完成"
            for phase in self.plan.children:
                if phase.status == STATUS_PENDING:
                    phase.transition(STATUS_IN_PROGRESS)
                    self._save()
                    return f"开始阶段：{phase.title}"
        return "暂无计划"

    # ---------------------------------------------------------- 渲染
    def render_plan_snapshot(self) -> str:
        """渲染计划快照，每轮注入 LLM（不写入 history，避免累积膨胀）。"""
        if not self.plan:
            return ""
        lines = ["<deep_plan>", "## 任务计划"]
        done, total = self.plan.progress()
        dur = f" | 总耗时 {_fmt_dur(self.plan.duration_ms)}" if self.plan.duration_ms else ""
        lines.append(f"**{self.plan.title}** — 进度 {done}/{total}{dur}")

        def walk(node: PlanNode, indent: int) -> None:
            for c in node.children:
                label = STATUS_LABELS.get(c.status, c.status)
                d, t = c.progress()
                sub = f"[{d}/{t}]" if c.children else ""
                dt = f" 耗时{_fmt_dur(c.duration_ms)}" if c.duration_ms else ""
                tools = f" 工具x{len(c.tool_durations)}" if c.tool_durations else ""
                note = f" — {c.note}" if c.note else ""
                lines.append(f"{'  ' * indent}- [{label}] {c.title}{sub}{dt}{tools}{note}")
                walk(c, indent + 1)

        walk(self.plan, 0)
        active = self.active_leaf()
        if active:
            lines.append(f"\n**当前焦点**：{active.title}")
            if active.note:
                lines.append(f"  备注：{active.note}")
        lines.append("</deep_plan>")
        return "\n".join(lines)

    def clear(self) -> None:
        self.plan = None
        try:
            agent_repo.delete_plan(self.session_id)
        except Exception:
            pass
