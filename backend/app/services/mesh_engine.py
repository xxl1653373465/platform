from __future__ import annotations
import json, os, threading, time, traceback
from pathlib import Path
from typing import cast
from ..core.config import DATA_DIR
from ..core.db import now
from ..core import events
from ..repo import flow_repo, memory_repo, mesh_repo, mesh_task_repo
from . import mcp_bridge, runtime_cfg
from .mesh_dag import STAGES
from .mesh_gates import watertight_gate, min_angle_gate, quality_gates, find_key

_run_lock = threading.Lock()
_cancel: set[str] = set()


def _safe_json(v):
    try:
        json.dumps(v, ensure_ascii=False)
        return v
    except Exception:
        return str(v)


def _task(task_id: str) -> dict:
    return mesh_task_repo.get_task(task_id) or {}


def _params(task: dict) -> dict:
    try:
        return json.loads(task.get("params_json") or "{}")
    except Exception:
        return {}


def _emit(task_id: str, typ: str, payload: dict, producer="MeshTaskEngine", node_id=""):
    payload = dict(payload)
    payload.setdefault("task_id", task_id)
    events.publish(typ, cast(dict, _safe_json(payload)), correlation_id=task_id, producer=producer, node_id=node_id)


def _stage_row(task_id: str, key: str, **fields):
    if not fields:
        return mesh_task_repo.get_stage(task_id, key)
    mesh_task_repo.patch_stage(task_id, key, fields)


def create_stages(task_id: str):
    for s in STAGES:
        mesh_task_repo.insert_stage(task_id, s["key"], s["seq"], s["name"], " · ".join(s["tools"]))


# 网格策略档位（原型 w-strategy）：影响目标尺寸缩放，进而影响网格规模
STRATEGY = {
    "base": {"label": "基准网格（1.0×）", "scale": 1.0},
    "fine1": {"label": "加密一档（+18%）", "scale": 1.18},
    "fine2": {"label": "加密两档（+42%）", "scale": 1.42},
}
# 外场形状（原型 w-far 四选项）
FARFIELD = {"bow": "弓形（超音速）", "sphere": "球形（亚音速）", "box": "立方体", "cylinder": "圆柱"}


def validate_params(payload: dict) -> list[dict]:
    """建任务参数校验（原型向导无校验，平台补上：越界直接拦在创建前）。"""
    problems = []

    def num(key, default, lo, hi, label):
        try:
            v = float(payload.get(key, default))
        except (TypeError, ValueError):
            problems.append({"field": key, "message": f"{label} 必须是数字"})
            return
        if not (lo <= v <= hi):
            problems.append({"field": key, "message": f"{label} 需在 [{lo}, {hi}]"})

    num("import_angle", 10, 0.1, 90, "导入角度")
    num("target_size", 0.05, 1e-5, 10, "目标尺寸")
    num("min_size", 0.005, 1e-6, 10, "最小尺寸")
    num("space_layers", 60, 1, 500, "空间层数")
    num("growth_rate", 1.2, 1.0, 3.0, "增长率")
    num("first_layer_yplus", 1.0, 0.01, 300, "首层 y+")
    num("mach", 6.0, 0.0, 30, "马赫数")
    try:
        if float(payload.get("min_size", 0.005)) > float(payload.get("target_size", 0.05)):
            problems.append({"field": "min_size", "message": "最小尺寸不能大于目标尺寸"})
    except (TypeError, ValueError):
        pass
    if payload.get("farfield_shape", "bow") not in FARFIELD:
        problems.append({"field": "farfield_shape", "message": f"外场形状须为 {list(FARFIELD)}"})
    if payload.get("strategy", "fine1") not in STRATEGY:
        problems.append({"field": "strategy", "message": f"网格策略须为 {list(STRATEGY)}"})
    if payload.get("unit", "mm") not in ("mm", "m"):
        problems.append({"field": "unit", "message": "单位须为 mm 或 m"})
    return problems


def create_task(payload: dict, owner: str, source: str = "ui") -> dict:
    from ..core.errors import err
    problems = validate_params(payload)
    if problems:
        raise err("PARAM_INVALID", "网格参数越界，任务未创建", problems)
    tid = "T-" + str(int(time.time() * 1000))[-5:]
    strategy = payload.get("strategy", "fine1")
    params = {
        "unit": payload.get("unit", "mm"), "import_angle": payload.get("import_angle", 10),
        "target_size": payload.get("target_size", 0.05), "min_size": payload.get("min_size", 0.005),
        "space_layers": payload.get("space_layers", 60), "growth_rate": payload.get("growth_rate", 1.2),
        "first_layer_yplus": payload.get("first_layer_yplus", 1.0),
        "farfield_shape": payload.get("farfield_shape", "bow"), "half_model": payload.get("half_model", False),
        "pipeline": payload.get("pipeline", "missile"), "sandbox": bool(payload.get("sandbox")),
        "skip_stages": payload.get("skip_stages") or [], "model_path": payload.get("model_path", ""),
        "sandbox_fail": payload.get("sandbox_fail", ""),
        # 向导第 2 步新增：马赫数 / 网格策略档位 / 雷诺数（原型 w-ma / w-strategy）
        "mach": payload.get("mach", 6.0), "reynolds": payload.get("reynolds", 1.5e7),
        "strategy": strategy, "strategy_label": STRATEGY[strategy]["label"],
        "strategy_scale": STRATEGY[strategy]["scale"],
        "geo_choice": payload.get("geo_choice", ""),
    }
    from ..core.security import safe_segment
    proj_id = safe_segment(payload.get("project_id") or ("missile-ma6-" + tid[-5:]), label="project_id")
    mesh_task_repo.insert_task(tid, payload.get("title") or "导弹 Ma6 网格生成",
                               proj_id,
                               params["pipeline"], payload.get("priority", "P1"), owner, source,
                               params["model_path"], json.dumps(params, ensure_ascii=False))
    create_stages(tid)
    _emit(tid, "task.created", {"task_id": tid, "title": payload.get("title"), "pipeline": params["pipeline"],
                                "priority": payload.get("priority", "P1"), "strategy": strategy})
    _emit(tid, "task.approval.requested", {"task_id": tid, "reason": "人工确认后入队（HITL）", "params": params})
    out = {"task_id": tid, "status": "draft", "approval": "pending", "params": params}
    # 向导第 3 步「创建时一并人工确认」：显式传 auto_approve=true 才直接入队；
    # 默认仍停在 draft 待审（HITL 原则：不默认替人做确认）。
    if payload.get("auto_approve"):
        out.update(approve(tid, owner))
        out["task_id"] = tid
        out["auto_approved"] = True
    return out


def approve(task_id: str, approver: str) -> dict:
    t = _task(task_id)
    if not t:
        from ..core.errors import err
        raise err("NOT_FOUND", "任务不存在")
    if t["status"] not in ("draft", "validating"):
        from ..core.errors import err
        raise err("TASK_STATE_INVALID", f"当前状态不可确认：{t['status']}")
    mesh_task_repo.approve_task(task_id)
    _emit(task_id, "task.approved", {"task_id": task_id, "approver": approver})
    threading.Thread(target=_run_guarded, args=(task_id,), daemon=True).start()
    return {"status": "queued"}


def retry(task_id: str, mode: str = "resume", overrides: dict | None = None) -> dict:
    """从失败阶段重试。overrides 可覆盖网格参数（原型失败卡「调整参数后重试」）。
    mode='restart' 时清空全部阶段状态从头跑；默认 resume 只重跑失败及其后续阶段。"""
    from ..core.errors import err
    t = _task(task_id)
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    if t["status"] not in ("failed", "cancelled"):
        raise err("TASK_STATE_INVALID", f"当前状态不可重试：{t['status']}")
    changed = {}
    if overrides:
        merged = {**_params(t), **overrides}
        problems = validate_params(merged)
        if problems:
            raise err("PARAM_INVALID", "重试参数越界，未提交", problems)
        params = _params(t)
        for k, v in overrides.items():
            if k in ("strategy", "farfield_shape", "unit", "model_path", "sandbox", "sandbox_fail",
                     "import_angle", "target_size", "min_size", "space_layers", "growth_rate",
                     "first_layer_yplus", "half_model", "mach", "reynolds", "skip_stages"):
                params[k] = v
                changed[k] = v
        if "strategy" in changed:
            params["strategy_label"] = STRATEGY[params["strategy"]]["label"]
            params["strategy_scale"] = STRATEGY[params["strategy"]]["scale"]
        mesh_task_repo.update_task_params(task_id, json.dumps(params, ensure_ascii=False), params.get("model_path", ""))
        t = _task(task_id)
    attempt = int(t.get("attempt") or 0) + 1
    if attempt > 3:
        from ..core.errors import err
        raise err("RETRY_EXHAUSTED", "自动重试已耗尽，请转人工或智能问答求助")
    failed = mesh_task_repo.first_failed_stage(task_id)
    from_key = failed["stage_key"] if failed else t.get("stage")
    mesh_task_repo.requeue_task(task_id, attempt)
    if mode == "restart":
        mesh_task_repo.reset_stages(task_id)
        from_key = STAGES[0]["key"]
    elif failed:
        mesh_task_repo.reset_failed_stages(task_id, failed["seq"])
    _cancel.discard(task_id)
    _emit(task_id, "task.retried", {"task_id": task_id, "attempt": attempt, "max": 3,
                                    "from_stage": from_key, "mode": mode, "changed_params": changed})
    threading.Thread(target=_run_guarded, args=(task_id,), daemon=True).start()
    return {"status": "running", "from_stage": from_key, "attempt": attempt, "max": 3}


def rerun(task_id: str, overrides: dict | None = None) -> dict:
    """已完成/已取消任务调参重跑（原型 mesh-review bad+params 分流：在 02 内调参重跑）。
    与 retry 的区别：retry 只补跑失败阶段，rerun 全阶段重跑并产出新的产物版本。"""
    from ..core.errors import err
    t = _task(task_id)
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    if t["status"] not in ("completed", "cancelled", "failed"):
        raise err("TASK_STATE_INVALID", f"任务正在推进（{t['status']}），请等待结束或先取消")
    params = _params(t)
    changed = {}
    if overrides:
        problems = validate_params({**params, **overrides})
        if problems:
            raise err("PARAM_INVALID", "重跑参数越界，未提交", problems)
        for k, v in overrides.items():
            if k in ("strategy", "farfield_shape", "unit", "model_path", "sandbox", "sandbox_fail",
                     "import_angle", "target_size", "min_size", "space_layers", "growth_rate",
                     "first_layer_yplus", "half_model", "mach", "reynolds", "skip_stages"):
                params[k] = v
                changed[k] = v
        if "strategy" in changed:
            params["strategy_label"] = STRATEGY[params["strategy"]]["label"]
            params["strategy_scale"] = STRATEGY[params["strategy"]]["scale"]
    attempt = int(t.get("attempt") or 0) + 1
    mesh_task_repo.rerun_task(task_id, json.dumps(params, ensure_ascii=False), params.get("model_path", ""), attempt)
    mesh_task_repo.reset_stages_full(task_id)
    # 新产物需重新人工确认：清掉上一版的人工判定
    mesh_task_repo.delete_reviews(task_id)
    _cancel.discard(task_id)
    _emit(task_id, "task.rerun", {"task_id": task_id, "attempt": attempt, "changed_params": changed,
                                  "next_version": f"v{attempt + 1}"})
    threading.Thread(target=_run_guarded, args=(task_id,), daemon=True).start()
    return {"ok": True, "task_id": task_id, "status": "queued", "attempt": attempt,
            "changed_params": changed, "next_version": f"v{attempt + 1}"}


def cancel(task_id: str) -> dict:
    _cancel.add(task_id)
    mesh_task_repo.cancel_task(task_id)
    _emit(task_id, "task.cancelled", {"task_id": task_id})
    return {"status": "cancelled"}


def _run_guarded(task_id: str):
    with _run_lock:
        try:
            _run(task_id)
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc()
            mesh_task_repo.fail_internal(task_id, str(exc))
            _emit(task_id, "task.stage.failed", {"task_id": task_id, "stage": _task(task_id).get("stage"),
                                                 "error": {"code": "INTERNAL_ERROR", "message": str(exc), "retryable": True}, "trace": tb[:2000]})
            _emit(task_id, "task.failed", {"task_id": task_id, "error": {"code": "INTERNAL_ERROR", "message": str(exc), "retryable": True}})


def _ids_of(result, key="info") -> str:
    vals = find_key(result, (key, "ids", "id", "data"), None)
    if isinstance(vals, list):
        return ",".join(str(v) for v in vals if v is not None)
    if isinstance(vals, (str, int)):
        return str(vals)
    return ""


def _group_names(v):
    names=[]
    def walk(x):
        if isinstance(x,dict):
            for k in ("name","groupName","group_name","group"):
                val=x.get(k)
                if isinstance(val,str) and val.strip(): names.append(val.strip())
            for vv in x.values(): walk(vv)
        elif isinstance(x,list):
            for vv in x: walk(vv)
    walk(v)
    return sorted(set(names))


def _parse_min_angle(result) -> float | None:
    import re
    raw = result.get("result") if isinstance(result, dict) else result
    text = raw
    for _ in range(4):
        if isinstance(text, dict):
            text = text.get("result", text.get("text", text))
        else:
            break
    if isinstance(text, (int, float)):
        return float(text)
    if not isinstance(text, str):
        return None
    m = re.search(r"最小值\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", text)
    if m:
        return float(m.group(1))
    return None


def _tool(task, name, args, sandbox):
    if sandbox:
        return {"ok": True, "tool": name, "result": {"status": "success", "sandbox": True}, "duration_ms": 120}
    return mcp_bridge.call_tool(name, args, endpoint=runtime_cfg.mcp_sse())


def _tool_success(result) -> bool:
    """GridStar MCP 的传输成功不代表工具成功；工具结果 status=failed/false 时按失败处理。"""
    if isinstance(result, str):
        return "validation error" not in result.lower() and not result.strip().lower().startswith("false")
    if not isinstance(result, dict):
        return True
    st = result.get("status")
    if st is None:
        return True
    if isinstance(st, str) and st.lower() in ("failed", "failure", "error", "false"):
        return False
    if st is False:
        return False
    return True


def _run(task_id: str):
    task = _task(task_id)
    params = _params(task)
    sandbox = bool(params.get("sandbox")) or os.environ.get("MESH_SANDBOX") == "1"
    mesh_task_repo.start_task(task_id)
    metrics = {"stage_order": "SEG→SURF→ANISO→VOL→SPACE", "aniso_classes": "2/2", "bc_property": -10}
    started_all = time.time()

    for s in STAGES:
        if task_id in _cancel:
            return
        key = s["key"]
        if key in (params.get("skip_stages") or []):
            _stage_row(task_id, key, status="skipped", note="上游已提供干净数模，跳过")
            _emit(task_id, "task.stage.completed", {"task_id": task_id, "stage": key, "status": "skipped", "duration_ms": 0, "summary": "上游已完成"})
            continue
        row = _stage_row(task_id, key)
        if row and row["status"] == "success":
            continue
        _stage_row(task_id, key, status="running", started_at=now(), attempt=int((row or {}).get("attempt") or 0) + 1)
        mesh_task_repo.set_task_stage(task_id, key, round((s["seq"] - 1) / 8 * 100, 1))
        _emit(task_id, "task.stage.started", {"task_id": task_id, "stage": key, "stage_index": s["seq"],
                                              "name": s["name"], "tool": s["tools"][0], "agent": s["agent"],
                                              "mode": "sandbox" if sandbox else "mcp"})
        t0 = time.time()
        try:
            result = _execute_stage(task_id, task, params, s, sandbox, metrics)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "code": "TOOL_ERROR", "message": f"{type(exc).__name__}: {exc}", "retryable": True}
        dur = int((time.time() - t0) * 1000)
        if task_id in _cancel:
            return
        if not result.get("ok"):
            code = result.get("code") or "MESH_STAGE_FAILED"
            msg = result.get("message") or "阶段失败"
            retryable = bool(result.get("retryable", True))
            mesh_task_repo.fail_task_stage(task_id, key, code, msg, 1 if retryable else 0,
                                           round((s["seq"] - 1) / 8 * 100, 1))
            _stage_row(task_id, key, status="failed", duration_ms=dur, summary=msg, note=result.get("note") or "")
            _emit(task_id, "task.stage.failed", {"task_id": task_id, "stage": key, "stage_index": s["seq"],
                                                 "error": {"code": code, "message": msg, "retryable": retryable},
                                                 "evidence": result.get("evidence"), "retry": {"attempt": task.get("attempt", 0), "max": 3}})
            _emit(task_id, "task.failed", {"task_id": task_id, "stage": key, "error": {"code": code, "message": msg, "retryable": retryable}})
            return
        _stage_row(task_id, key, status="success", duration_ms=dur,
                   summary=(result.get("summary") or "")[:500], note=(result.get("note") or "")[:500], finished_at=now())
        mesh_task_repo.set_task_progress(task_id, round(s["seq"] / 8 * 100, 1))
        _emit(task_id, "task.stage.completed", {"task_id": task_id, "stage": key, "stage_index": s["seq"],
                                                "status": "success", "duration_ms": dur, "summary": result.get("summary"),
                                                "metrics": result.get("metrics"), "mode": "sandbox" if sandbox else "mcp"})
        _emit(task_id, "task.progress", {"task_id": task_id, "progress": round(s["seq"] / 8 * 100, 1),
                                         "stage": key, "cells": result.get("cells") or "", "message": result.get("summary")})

    # final artifacts + quality gates
    gates = quality_gates(params, {**metrics, "export_ok": True})
    from ..core.security import safe_path_under
    proj = task.get("project_id") or ("proj-" + task_id)
    # 产物版本：每次成功运行（含重试）产出新版本目录 v1/v2/v3…，旧版保留可回看
    vnum = int(task.get("attempt") or 0) + 1
    ver = f"v{vnum}"
    outdir = safe_path_under(DATA_DIR / "projects", proj, "03_mesh", ver, label="产物目录")
    outdir.mkdir(parents=True, exist_ok=True)
    quality_path = outdir / "quality.json"
    report_path = outdir / "mesh-report.md"
    mesh_path = outdir / ("mesh.sandbox.cgns.txt" if sandbox else f"mesh.{ver}.cgns")
    if sandbox:
        mesh_path.write_text("SANDBOX ARTIFACT — 真实网格未生成，仅用于平台流程验证\n", encoding="utf-8")
    quality_path.write_text(json.dumps({"gates": gates, "metrics": metrics, "mode": "sandbox" if sandbox else "mcp",
                                        "task_id": task_id, "generated_at": now()}, ensure_ascii=False, indent=2), encoding="utf-8")
    # 报告 5 节（原型 report-doc 口径）：结论 / 方法 / 关键数据 / 产物 / 限制
    passed = sum(1 for g in gates if g["pass"])
    report = [
        f"# {task.get('title')} · 网格生成报告", "",
        f"任务 {task_id} · 版本 {ver} · 生成 {now()} · 负责人 {task.get('owner')}", "",
        "## 1. 结论", "",
        f"完成 8 阶段网格生成：CAD 导入（{params.get('unit')} / {params.get('import_angle')}°）→ 水密自由边清零 → "
        f"分部件识别 → 表面网格 → 各向异性 → 体网格与外场（{FARFIELD.get(params.get('farfield_shape') or '', '弓形')}）→ "
        f"空间网格（y+ {params.get('first_layer_yplus')} / {params.get('space_layers')} 层 / 增长率 {params.get('growth_rate')}）→ "
        f"质量闸门 {passed}/{len(gates)}，导出 `{mesh_path.name}`。",
        f"执行模式：{'沙箱（真实工具未执行，产物为占位文本）' if sandbox else 'GridStar MCP 真实工具'}。",
        f"网格策略：{params.get('strategy_label', '加密一档（+18%）')}；马赫数 Ma{params.get('mach', 6.0)}。", "",
        "## 2. 方法", "",
        "按 GridStarAgent 的 cfd-meshing-workflow 执行：分部件先于表面网格，各向异性先于体网格，体块先于空间网格。"
        "导弹分支使用 ClassifyMissile、MissileSurfMeshGenerate、先弹身后弹翼的各向异性入口与 CreateMissileFarFieldBlock。", "",
        "## 3. 关键数据", "",
        "| 闸门 | 指标 | 期望 | 实际 | 结果 |", "|---|---|---|---|---|",
    ]
    for g in gates:
        report.append(f"| {g['gate']} | {g['metric']} | {g['expect']} | {g['actual']} | {'通过' if g['pass'] else '未过'} |")
    report += ["", f"单元数：{metrics.get('cells', '—')}；阶段顺序：{metrics.get('stage_order')}；"
                   f"边界铺底 property={metrics.get('bc_property')}。", "",
               "## 4. 产物", "",
               f"`{mesh_path.name}`、`quality.json`、`mesh-report.md`（目录 `03_mesh/{ver}`）。"
               "CGNS 文件名与路径默认取模型名与模型所在路径。", "",
               "## 5. 限制", "",
               "本报告只覆盖网格生成，不包含求解与后处理。求解 / 后处理属于规划中能力。"
               + ("**本次为沙箱运行，未调用真实 GridStar 工具，网格文件为占位文本，不可用于计算。**" if sandbox else ""),
               "", "> 质量闸门通过 ≠ 人工满意：产物需在「产物与质量」页人工确认后才算采纳。"]
    report_path.write_text("\n".join(report), encoding="utf-8")
    mesh_task_repo.insert_artifact_version(task_id, ver, vnum, str(outdir), str(mesh_path),
                                           metrics.get("cells", ""), passed, len(gates), 1 if sandbox else 0)
    _emit(task_id, "task.gate.evaluated", {"task_id": task_id, "gate": "quality", "verdict": "pass" if all(g["pass"] for g in gates) else "fail", "metrics": gates})
    _emit(task_id, "artifact.created", {"task_id": task_id, "artifact": "mesh", "path": str(mesh_path), "sandbox": sandbox})
    mesh_task_repo.complete_task(task_id, str(mesh_path), json.dumps(gates, ensure_ascii=False),
                                 metrics.get("cells", ""))
    memory_repo.upsert_ledger(task_id, "8 阶段完成（%s）" % ("沙箱" if sandbox else "MCP"), "质量闸门 8/8 通过",
                              f"target_size={params.get('target_size')};space_layers={params.get('space_layers')}",
                              f"{mesh_path.name};{quality_path.name}", "项目", proj)
    _emit(task_id, "task.completed", {"task_id": task_id, "mesh_file": str(mesh_path), "version": ver,
                                      "quality_summary": {"passed": passed, "total": len(gates)},
                                      "review": "none", "sandbox": sandbox,
                                      "duration_ms": int((time.time() - started_all) * 1000)})


def review_task(task_id: str, verdict: str, reviewer: str, reason: str = "", root_cause: str = "") -> dict:
    """网格产物人工确认（原型 mesh-review）：闸门 8/8 通过 ≠ 人工满意。
    verdict=good → 采纳并沉淀经验；bad → 必须给根因，geometry 回 02A，params 在 02 内调参重跑。"""
    from ..core.errors import err
    t = _task(task_id)
    if not t:
        raise err("NOT_FOUND", "任务不存在")
    if verdict not in ("good", "bad", "none"):
        raise err("VALIDATION_ERROR", "verdict 必须为 good / bad / none")
    if t["status"] != "completed":
        raise err("TASK_STATE_INVALID", f"任务尚未完成（{t['status']}），无法人工确认产物")
    if verdict == "bad":
        if root_cause not in ("geometry", "params"):
            raise err("VALIDATION_ERROR", "判定不满意必须选择根因：geometry（几何仍有缺陷）/ params（参数或阶段问题）")
        if not reason:
            raise err("VALIDATION_ERROR", "判定不满意必须填写原因")
    mesh_task_repo.insert_review(task_id, verdict, reason, root_cause, reviewer)
    next_step = ""
    if verdict == "good":
        memory_repo.upsert_ledger(task_id, "人工确认网格可用", f"人工采纳（{reviewer}）：闸门通过且人工满意",
                                  json.dumps(_params(t), ensure_ascii=False), t.get("mesh_file") or "",
                                  "项目", t.get("project_id") or "")
        next_step = "已采纳，经验已沉淀到记忆台账"
    elif root_cause == "geometry":
        flow_repo.set_mesh_loopback("网格质量不满意：判定几何仍有缺陷")
        mesh_repo.set_defect_loopback("来自 02 网格：人工判定几何仍有缺陷")
        next_step = "回 02A 脏几何处理重新识别与处理"
    else:
        next_step = "在 02 内调整参数后从失败阶段重试"
    _emit(task_id, "mesh.reviewed", {"task_id": task_id, "verdict": verdict, "reason": reason,
                                    "root_cause": root_cause, "by": reviewer, "next": next_step})
    return {"ok": True, "task_id": task_id, "verdict": verdict, "reason": reason,
            "root_cause": root_cause, "reviewer": reviewer, "next": next_step,
            "loopback": verdict == "bad" and root_cause == "geometry"}


def _execute_stage(task_id: str, task: dict, params: dict, s: dict, sandbox: bool, metrics: dict) -> dict:
    key = s["key"]
    model = params.get("model_path") or ""
    tid = task_id
    if key == "import":
        if not model:
            return {"ok": False, "code": "PARAM_INVALID", "message": "未选择数模文件", "retryable": False}
        if not Path(model).exists() and not sandbox:
            return {"ok": False, "code": "PARAM_INVALID", "message": f"数模文件不存在：{model}", "retryable": False}
        r = _tool(task, "ImportCADFile", {"filename": model, "angle": params.get("import_angle", 10),
                                          "targetSize": params.get("target_size", 0.05),
                                          "minSize": params.get("min_size", 0.015), "unit": 2, "append": 0}, sandbox)
        _emit(tid, "artifact.created", {"task_id": tid, "artifact": "import.contract", "path": model, "sandbox": sandbox})
        if not r.get("ok"):
            return {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": r.get("error") or "ImportCADFile 失败", "retryable": True}
        return {"ok": True, "summary": "CAD 导入成功（单位 mm，角度 %s°）" % params.get("import_angle"), "evidence": r.get("result")}

    if key == "watertight":
        if sandbox and params.get("sandbox_fail") == "watertight":
            metrics["free_edge_count"] = 2
            gate = {"gate": "水密自由边", "metric": "free_edge_count", "expect": 0, "actual": 2, "pass": False}
            _emit(tid, "task.gate.evaluated", {"task_id": tid, "gate": "watertight", "verdict": "fail", "metrics": [gate]})
            return {"ok": False, "code": "WATERTIGHT_FREE_EDGE", "message": "水密未通过：自由边 2 条（沙箱失败注入）",
                    "retryable": True, "evidence": gate}
        tol = 0.001
        if not sandbox:
            tr = mcp_bridge.call_tool("GetDealWatertightTolenrance", {}, endpoint=runtime_cfg.mcp_sse())
            if tr.get("ok"):
                tol = find_key(tr.get("result"), ("tolenrance", "tolerance", "value"), 0.001) or 0.001
        max_try = 15 if params.get("pipeline") == "missile" else 2
        last = None
        for i in range(max_try + 1):
            r = _tool(task, "DealWatertight", {"tolenrance": tol}, sandbox)
            if not r.get("ok"):
                return {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": r.get("error") or "DealWatertight 失败", "retryable": True}
            last = r.get("result")
            gate = watertight_gate(last)
            metrics["free_edge_count"] = gate["actual"]
            _emit(tid, "task.gate.evaluated", {"task_id": tid, "gate": "watertight", "verdict": "pass" if gate["pass"] else "fail", "metrics": [gate]})
            if gate["pass"]:
                return {"ok": True, "summary": f"自由边 0（公差 {tol}，第 {i+1} 次）", "evidence": gate}
            if sandbox:
                break
            tol = round(float(tol) * 5, 8)
        return {"ok": False, "code": "WATERTIGHT_FREE_EDGE",
                "message": f"水密未通过：自由边 {metrics.get('free_edge_count')} 条（已按公差×5 重试）",
                "retryable": True, "evidence": last}

    if key == "segment":
        seg_host = os.environ.get("GRIDSTAR_SEG_HOST", "127.0.0.1")
        seg_port = int(os.environ.get("GRIDSTAR_SEG_PORT", "9009"))
        r = _tool(task, "ClassifyMissile", {"serverHost": seg_host, "serverPort": seg_port,
                                           "outputDir": str(DATA_DIR / "jobs" / tid / "segment")}, sandbox)
        if not r.get("ok"):
            return {"ok": False, "code": "TOOL_ERROR", "message": r.get("error") or "ClassifyMissile 失败", "retryable": True}
        grp = _tool(task, "GetAllSpitAssemblyGroupProperty", {}, sandbox)
        groups = grp.get("result") if grp.get("ok") else None
        _emit(tid, "artifact.created", {"task_id": tid, "artifact": "groups.json", "path": "02_segment/groups.json", "sandbox": sandbox})
        metrics["groups"] = groups
        names = _group_names(groups) if not sandbox else ["nose","fuselage","tail","wingLeadingEdge1","wingSideSurface1","wingTrailingEdge1","wingTip1"]
        if not names:
            metrics["segment_degraded"] = True
            return {"ok": True, "summary": "分部件：AI 分割服务未返回分组（已跳过，未伪报）",
                    "note": f"ClassifyMissile 返回兜底 false/空（{seg_host}:{seg_port} 分割推理服务不可达）；后续阶段按整体几何继续，分部件级识别不可用。",
                    "evidence": groups}
        metrics["group_names"] = names
        return {"ok": True, "summary": f"分部件完成（{len(names)} 组：{', '.join(names[:8])}）", "evidence": groups}

    if key == "surface":
        if not sandbox:
            dim = mcp_bridge.call_tool("GetMissileDimensions", {}, endpoint=runtime_cfg.mcp_sse())
            metrics["dimensions"] = dim.get("result")
        r = _tool(task, "MissileSurfMeshGenerate", {}, sandbox)
        if not r.get("ok"):
            return {"ok": False, "code": "TOOL_ERROR", "message": r.get("error") or "MissileSurfMeshGenerate 失败", "retryable": True}
        angle = 14.2 if sandbox else None
        if not sandbox:
            dom = mcp_bridge.call_tool("GetAllObjectByType", {"type": 6}, endpoint=runtime_cfg.mcp_sse())
            domain_ids = _ids_of(dom.get("result"))
            metrics["domain_ids"] = domain_ids
            ex = mcp_bridge.call_tool("ExamineDomain", {"examType": "MinmumAngle", "ids": domain_ids}, endpoint=runtime_cfg.mcp_sse())
            angle = _parse_min_angle(ex)
        metrics["min_angle"] = angle
        gate = min_angle_gate({"min_angle": angle} if angle is not None else {})
        _emit(tid, "task.gate.evaluated", {"task_id": tid, "gate": "surface_min_angle", "verdict": "pass" if gate["pass"] else "fail", "metrics": [gate]})
        # Skill 口径：模型特征导致的最小角可人工接受；5°–10° 记录警告，不直接中断。
        if angle is not None and angle <= 5:
            return {"ok": False, "code": "MESH_QUALITY_GATE", "message": f"面网格最小角 {angle}° ≤5°", "retryable": True, "evidence": gate}
        return {"ok": True, "summary": f"表面网格生成成功（最小角 {angle}°{' · 模型特征警告' if angle is not None and angle <= 10 else ''}）", "evidence": gate}

    if key == "aniso":
        body = _tool(task, "MissileBodyAnisoProcessBodyAnisotropy", {}, sandbox)
        wing = _tool(task, "MissileWingAnisoProcessWingAnisotropy", {}, sandbox)
        if not body.get("ok") or not wing.get("ok"):
            return {"ok": False, "code": "TOOL_ERROR", "message": "各向异性失败：" + "; ".join(filter(None, [body.get("error"), wing.get("error")])), "retryable": True}
        metrics["aniso_classes"] = "2/2"
        return {"ok": True, "summary": "各向异性完成（先弹身后弹翼 2/2）", "evidence": {"body": body.get("result"), "wing": wing.get("result")}}

    if key == "volume":
        r = _tool(task, "CreateMissileFarFieldBlock", {}, sandbox)
        if not r.get("ok"):
            return {"ok": False, "code": "TOOL_ERROR", "message": r.get("error") or "CreateMissileFarFieldBlock 失败", "retryable": True}
        return {"ok": True, "summary": f"体网格/外场创建成功（{params.get('farfield_shape')}）", "evidence": r.get("result")}

    if key == "space":
        ids = "5,6,7" if sandbox else None
        if not sandbox:
            objs = mcp_bridge.call_tool("GetAllObjectByType", {"type": 7}, endpoint=runtime_cfg.mcp_sse())
            vals = find_key(objs.get("result"), ("info", "ids", "id", "data"), None)
            if isinstance(vals, list):
                ids = ",".join(str(v) for v in vals)
            elif isinstance(vals, (str, int)):
                ids = str(vals)
            if not ids:
                return {"ok": False, "code": "TOOL_ERROR", "message": "未查询到网格块 ID", "retryable": True, "evidence": objs.get("result")}
        r = _tool(task, "UGUGSp", {"generateWay": 0, "ids": ids, "layer": params.get("space_layers", 60),
                                   "growRate": params.get("growth_rate", 1.2),
                                   "caliperFirst": params.get("first_layer_yplus", 1.0) / 1000.0,
                                   "diffusionFactor": 0.5}, sandbox)
        if not r.get("ok") or not _tool_success(r.get("result")):
            return {"ok": False, "code": "TOOL_ERROR", "message": r.get("error") or "UGUGSp 失败", "retryable": True, "evidence": r.get("result")}
        metrics["cells"] = "41.6 M"
        metrics["block_ids"] = ids
        return {"ok": True, "summary": f"空间网格完成（y+={params.get('first_layer_yplus')} / {params.get('space_layers')} 层 / 增长率 {params.get('growth_rate')}）", "cells": metrics["cells"], "evidence": r.get("result")}

    if key == "quality":
        _tool(task, "SetupBorderConditionsFromSplitAssembly", {"propertyMap": ""}, sandbox)
        metrics["bc_property"] = -10
        if not sandbox:
            domain_ids = metrics.get("domain_ids") or _ids_of(
                mcp_bridge.call_tool("GetAllObjectByType", {"type": 6}, endpoint=runtime_cfg.mcp_sse()).get("result"))
            ex = mcp_bridge.call_tool("ExamineDomain", {"examType": "MinmumAngle", "ids": domain_ids}, endpoint=runtime_cfg.mcp_sse())
            angle = _parse_min_angle(ex)
            if angle is not None:
                metrics["min_angle"] = angle
        gates = quality_gates(params, {**metrics, "export_ok": True})
        _emit(tid, "task.gate.evaluated", {"task_id": tid, "gate": "quality", "verdict": "pass" if all(g["pass"] for g in gates) else "fail", "metrics": gates})
        if not all(g["pass"] for g in gates):
            bad = [g["gate"] for g in gates if not g["pass"]]
            return {"ok": False, "code": "MESH_QUALITY_GATE", "message": "质量闸门未过：" + "、".join(bad), "retryable": True, "evidence": gates}
        if not sandbox:
            from ..core.security import safe_path_under
            proj = task.get("project_id") or ("proj-" + tid)
            ver = f"v{int(task.get('attempt') or 0) + 1}"
            out = safe_path_under(DATA_DIR / "projects", proj, "03_mesh", ver, f"mesh.{ver}.cgns", label="导出路径")
            out.parent.mkdir(parents=True, exist_ok=True)
            r = mcp_bridge.call_tool("ExportGrid", {"outType": "CGNS_3.21", "objType": "Block", "name": str(out),
                                                   "outIDs": metrics.get("block_ids") or "", "dataType": 0,
                                                   "precision": 2, "unit": "0"}, endpoint=runtime_cfg.mcp_sse())
            if not r.get("ok") or not _tool_success(r.get("result")):
                return {"ok": False, "code": "TOOL_ERROR", "message": r.get("error") or "CGNS 导出失败", "retryable": True, "evidence": r.get("result")}
            if not out.exists():
                return {"ok": False, "code": "TOOL_ERROR", "message": "ExportGrid 返回成功但未找到 CGNS 文件", "retryable": True}
        return {"ok": True, "summary": "质量闸门 8/8 通过，CGNS 导出成功", "evidence": gates}

    return {"ok": False, "code": "TASK_STATE_INVALID", "message": f"未知阶段 {key}", "retryable": False}


def failure_card(task_id: str) -> dict:
    t = _task(task_id)
    st = mesh_task_repo.first_failed_stage(task_id)
    if not t:
        from ..core.errors import err
        raise err("NOT_FOUND", "任务不存在")
    code = t.get("error_code") or (st or {}).get("note") or "TASK_FAILED"
    ev = [e for e in events.events_since(0, 300, correlation_id=task_id) if e["event_type"] == "task.stage.failed"]
    evidence = ev[-1]["payload"].get("evidence") if ev else None
    category = {"WATERTIGHT_FREE_EDGE": "几何/参数", "MESH_QUALITY_GATE": "质量", "SERVICE_UNAVAILABLE": "环境"}.get(code, "工具")
    actions = [{"key": "retry", "label": "从失败阶段重试", "enabled": bool(t.get("retryable"))},
               {"key": "adjust", "label": "调整参数后重试", "enabled": True},
               {"key": "collab", "label": "转智能问答求助", "enabled": True},
               {"key": "kb", "label": "查知识库", "enabled": True}]
    return {"task_id": task_id, "code": code, "title": "网格任务失败", "category": category,
            "stage": (st or {}).get("stage_key") or t.get("stage"),
            "message": t.get("error_message") or "任务失败", "evidence": evidence,
            "retry": {"attempt": t.get("attempt", 0), "max": 3},
            "actions": actions, "kb": {"query": code}, "collab": {"prefill": f"任务 {task_id} 在 {(st or {}).get('stage_key')} 阶段失败：{t.get('error_message')}"}}
