from __future__ import annotations
import json
from fastapi import APIRouter, Request
from ..core import events
from ..core.security import current_user
from ..repo import flow_repo
from .schemas import FlowContextPatch, FlowHandoverRequest

router = APIRouter(prefix="/api/v1", tags=["flow"])


def _ctx() -> dict:
    r = flow_repo.get_context_row()
    raw_clean = r.get("clean_files") or "[]"
    try:
        parsed_clean = json.loads(raw_clean)
        # 兼容历史双重 json.dumps 残留的字符串值
        if isinstance(parsed_clean, str):
            parsed_clean = json.loads(parsed_clean)
    except Exception:
        parsed_clean = []
    r["cleanFiles"] = parsed_clean if isinstance(parsed_clean, list) else []
    r["cleanDir"] = r.get("clean_dir") or ""
    r["partsConfirmed"] = bool(r.get("parts_confirmed"))
    r["planExecuted"] = bool(r.get("plan_executed"))
    r["taskId"] = r.get("task_id") or ""
    r["lastError"] = r.get("last_error") or ""
    r["loopback"] = bool(r.get("loopback"))
    r["loopReason"] = r.get("loop_reason") or ""
    r["review"] = r.get("review") or "none"
    stage = "index"
    if r.get("taskId"):
        stage = "task"
    elif r.get("partsConfirmed"):
        stage = "parts"
    elif r.get("planExecuted"):
        stage = "plan"
    elif r.get("plan"):
        stage = "defects"
    elif r.get("dir"):
        stage = "ident"
    r["stage"] = stage
    return r


@router.get("/flow/context")
def get_context():
    return _ctx()


@router.patch("/flow/context")
def patch_context(body: FlowContextPatch, request: Request):
    current_user(request)  # 流程上下文是工作流共享态：先解析身份，不再匿名可写
    data = body.model_dump(exclude_unset=True, by_alias=True)
    map_fields = {"dir": "dir", "defects": "defects", "plan": "plan", "planExecuted": "plan_executed",
                  "cleanFiles": "clean_files", "cleanDir": "clean_dir", "partsConfirmed": "parts_confirmed",
                  "taskId": "task_id", "lastError": "last_error", "wrongParts": "wrong_parts",
                  "loopback": "loopback", "loopReason": "loop_reason", "review": "review"}
    fields = {}
    for k, col in map_fields.items():
        if k in data:
            v = data[k]
            if k == "cleanFiles":
                v = json.dumps(v or [], ensure_ascii=False)
            if isinstance(v, bool):
                v = 1 if v else 0
            fields[col] = v
    flow_repo.patch_context(fields)
    ctx = _ctx()
    events.publish("flow.stage.changed", {"stage": ctx["stage"], "context": {k: ctx[k] for k in ("dir", "defects", "plan", "planExecuted", "cleanFiles", "partsConfirmed", "taskId")}},
                   producer="FlowService")
    return ctx


@router.get("/flow/next-step")
def next_step(page: str = "workbench"):
    c = _ctx()
    table = {
        "defect": [("ident", "选择数模目录并识别缺陷"), ("defects", "勾选缺陷处理方法"), ("plan", "执行修复方案"),
                   ("clean", "生成干净数模并流转到网格生成")],
        "task": [("parts", "确认分部件识别结果"), ("params", "设置网格参数并提交"), ("progress", "查看 8 阶段进度"),
                 ("quality", "检查质量闸门与产物")],
        "collab": [("chat", "向编排 Agent 描述目标"), ("task", "确认生成的任务"), ("capture", "处理对话沉淀")],
        "workbench": [("service", "确认 GridStar 服务状态"), ("task", "确认待审批任务"), ("watch", "跟踪运行中任务")],
    }.get(page, [])
    stage = c["stage"]
    key = table[0][0] if table else ""
    label = table[0][1] if table else ""
    if page == "defect":
        key, label = {"index": ("ident", "选择数模目录并识别缺陷"), "ident": ("defects", "勾选缺陷处理方法"),
                      "defects": ("plan", "执行修复方案"), "plan": ("clean", "生成干净数模并流转到网格生成")}.get(stage, ("clean", "流转到网格生成"))
    if page == "task":
        key, label = ("parts", "确认分部件识别结果") if stage != "task" else ("progress", "查看 8 阶段进度")
    return {"key": key, "label": label, "href": "#/" + {"defect": "defect", "task": "mesh", "collab": "chat", "workbench": "workbench"}.get(page, "index")}


@router.post("/flow/context/handover")
def handover(body: FlowHandoverRequest, request: Request):
    current_user(request)  # 交接写共享上下文并发事件：先解析身份
    data = body.model_dump(exclude_unset=True, by_alias=True)
    files = data.get("cleanFiles") or []
    flow_repo.handover(json.dumps(files, ensure_ascii=False), data.get("cleanDir") or "")
    events.publish("flow.handover", {"from": data.get("from", "defect"), "cleanFiles": files,
                                     "cleanDir": data.get("cleanDir"), "skip_stages": data.get("skip_stages") or ["watertight"]},
                   producer="FlowService")
    return {"ok": True, "context_id": 1, "cleanFiles": files, "skip_stages": data.get("skip_stages") or ["watertight"]}
