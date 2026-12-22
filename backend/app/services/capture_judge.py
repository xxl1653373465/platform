from __future__ import annotations
import json, re
from ..core.db import uid
from ..core import events
from ..repo import approval_repo
from . import llm, memory_sanitize

RULES = [
    ("knowledge", r"自由边|水密|分部件|流程|规范|手册|工具参数|默认参数|ImportCADFile|DealWatertight|CGNS", "可泛化的流程 / 工具参数 / 领域知识 → 知识库"),
    ("memory", r"本项目|这个项目|我们的|约定|偏好|习惯|各向异性顺序|型号|弹身|弹翼|y\+", "绑定本项目 / 型号 / 会话的结论 → 记忆"),
    ("ambiguous", r"是否|能不能|通用|范围|档位|估算|可能|大概|待确认", "模糊难判 → 默认进入待审批，由人裁决"),
]
PROGRESS_ONLY = re.compile(r"多久|剩余|还要|完成了吗|进度|到哪一步|cgns.*(好了|完成)|导出好了")


def judge_rule(content: str) -> dict:
    text = content or ""
    hit = []
    for typ, pattern, rule in RULES:
        if re.search(pattern, text, re.I):
            hit.append((typ, rule))
    if not hit:
        return {"type": "ambiguous", "rule": "未命中明确特征，按保守策略进入待审批", "confidence": 0.4}
    # ambiguous dominates when present
    for typ, rule in hit:
        if typ == "ambiguous":
            return {"type": "ambiguous", "rule": rule, "confidence": 0.55}
    if len(hit) > 1 and hit[0][0] != hit[1][0]:
        return {"type": "ambiguous", "rule": "同时具备知识/记忆特征，默认进入待审批", "confidence": 0.5}
    return {"type": hit[0][0], "rule": hit[0][1], "confidence": 0.78}


def judge(session_id: str, content: str, agent: str = "OrchestratorAgent", reply: str = "",
          submitter: str = "", source: str = "智能问答对话沉淀") -> dict:
    """判定一轮对话是否值得沉淀、沉淀到哪。

    2026-12-01 优化（用户反馈：不是每次对话都要沉淀）：
    1. 新增 skip 通道 —— 普通提问/闲聊/检索复述不产生沉淀卡，只有出现
       **新的可复用结论**（新参数、新教训、新约定、踩坑修复）才值得沉淀。
    2. 判定对象从「用户提问」改为「问答对」：提问多是疑问句，本身没有
       可沉淀内容；回答里若只是复述知识库既有内容，也不该重复入库。
    3. LLM 不可用时保守跳过（宁可漏沉淀，不制造待审垃圾卡），
       规则明确命中高置信特征时仍走待审兜底。
    """
    if not content or len(content.strip()) < 8 or PROGRESS_ONLY.search(content):
        return {"skip": True, "reason": "纯进度类或过短内容不触发沉淀判定"}
    safe_content = memory_sanitize.sanitize_text(content)
    safe_reply = memory_sanitize.sanitize_text(reply or "")
    base = judge_rule(safe_content)
    pair = f"用户：{safe_content.strip()[:1200]}\n\n助手：{safe_reply.strip()[:2000]}"
    out = {"type": base["type"], "rule": base["rule"], "confidence": base["confidence"],
           "title": (safe_content.strip().splitlines()[0])[:40],
           "summary": (safe_reply or safe_content).strip()[:400], "tags": [], "scope": "全平台", "judged_by": "rule"}
    llm_ok = False
    try:
        prompt = ("你是 CFD 平台的知识沉淀判定器。先判断这轮对话**是否值得沉淀**："
                  "只有出现新的可复用结论（新参数基线、新经验教训、新团队约定、踩坑与修复方法）才值得；"
                  "普通提问、进度询问、闲聊、以及仅复述知识库/手册既有内容的回答，一律不值得。\n"
                  "不值得 → 只输出 {\"worth\":false,\"reason\":\"简短原因\"}。\n"
                  "值得 → 输出 {\"worth\":true,\"type\":\"knowledge|memory|ambiguous\","
                  "\"rule\":\"判定理由\",\"title\":\"标题\",\"summary\":\"要沉淀的结论本身（不是问题）\","
                  "\"tags\":[],\"scope\":\"全平台|团队|项目|个人\",\"confidence\":0~1}。\n"
                  "knowledge=可泛化客观领域知识；memory=绑定用户/项目/会话的偏好与结论；ambiguous=模糊难判。\n\n"
                  "对话：\n" + pair[:3000])
        r = llm.chat([{"role": "system", "content": "从严判定：宁可漏沉淀，不制造待审垃圾。只输出 JSON。"},
                      {"role": "user", "content": prompt}], temperature=0, max_tokens=500, timeout=40, json_mode=True)
        data = json.loads(r["content"])
        llm_ok = True
        if data.get("worth") is False:
            return {"skip": True, "reason": data.get("reason") or "LLM 判定本轮无新增可沉淀结论",
                    "judged_by": "agent:llm"}
        typ = data.get("type") if data.get("type") in ("knowledge", "memory", "ambiguous") else base["type"]
        out.update({"type": typ, "rule": data.get("rule") or base["rule"],
                    "title": (data.get("title") or out["title"])[:60],
                    "summary": (data.get("summary") or out["summary"])[:800],
                    "tags": data.get("tags") if isinstance(data.get("tags"), list) else [],
                    "scope": data.get("scope") if data.get("scope") in ("全平台", "团队", "项目", "个人") else "全平台",
                    "confidence": float(data.get("confidence") or base["confidence"]),
                    "judged_by": "agent:llm", "llm_model": r.get("model")})
    except Exception as exc:
        out["judged_by"] = "rule:llm-failed"
        out["llm_error"] = f"{type(exc).__name__}: {exc}"
    if not llm_ok:
        # LLM 不可用：只有规则高置信明确命中（非 ambiguous）才走待审兜底，其余跳过。
        if base["type"] == "ambiguous" or base["confidence"] < 0.7:
            return {"skip": True, "reason": "LLM 不可用且规则特征不明确，保守跳过沉淀",
                    "judged_by": "rule:llm-failed"}
    if out["confidence"] < 0.7:
        out["type"] = "ambiguous"
    out["title"] = memory_sanitize.sanitize_text(out["title"])[:60]
    out["summary"] = memory_sanitize.sanitize_text(out["summary"])[:800]
    card_id = uid("cc-")
    approval_repo.insert_capture_card(card_id, session_id, out["type"], out["summary"], out["title"],
                                      json.dumps(out["tags"], ensure_ascii=False), source,
                                      "pending", out["rule"], out["judged_by"])
    out["card_id"] = card_id
    out["session_id"] = session_id
    # v3.49 问题4：审批落库服务端化 —— 判定成立即转待审，不依赖前端是否停留在该会话。
    # 旧实现由前端弹卡 5s 后 POST /approvals：切走页面会丢审批，SSE 跨会话广播又会弹「假卡」。
    # 现在落库与展示解耦——落库永远在这里发生；前端只给当前会话做提示（core.js 按 session_id 过滤）。
    try:
        from . import approvals as _appr
        from ..repo import approval_repo as _repo
        _module = "memory" if out["type"] == "memory" else "knowledge"
        _appr.create_pending(_module, title=out["title"], summary=out["summary"],
                             tags=out["tags"], source=source, scope=out["scope"],
                             submitter=submitter or "system", rule=out["rule"],
                             target="memory" if _module == "memory" else "lib-mesh",
                             type_="experience" if _module == "memory" else "knowledge")
        _repo.mark_card_pending(card_id)
        out["approval"] = "pending"
    except Exception:
        pass
    events.publish("capture.judged", {"session_id": session_id, "card_id": card_id, **out}, producer="CaptureJudge")
    return out
