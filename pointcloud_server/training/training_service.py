#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
training_service.py — GridStar 训练服务（TCP）

职责
----
接收「数据集类型 + 训练参数 JSON」→ 生成/选定训练配置 → 在服务器上启动训练 →
提供进度查询 → 训练完成后把模型登记到模型仓库。

本服务不实现训练本身，只做「参数 → 配置 → 起进程 → 看日志 → 登记模型」的编排：
实际训练由 --train-cmd 指定的命令模板执行（默认调用 Pointcept 的 tools/train.py，
也可换成你们的 train_ptv3_752_8gpu.sh / sbatch）。

协议（与 dataset_manager_server.py 同一风格：一行 UTF-8 JSON + 可选裸字节负载）
------------------------------------------------------------------------------
  请求 = 一行 UTF-8 JSON（以 '\\n' 结尾）
  响应 = 一行 UTF-8 JSON（以 '\\n' 结尾）

  命令：
    {"cmd":"ping"}                                          → {"ok":true}
    {"cmd":"submit","name":"plane7_v1","dataset_type":"飞机","num_classes":7,
     "params":{"epoch":300,"batch_size":8},"base_config":"..."} → {"ok":true,"job_id":"..."}
    {"cmd":"status","job_id":"..."}                         → {"ok":true,"job":{...}}
    {"cmd":"jobs"}                                          → {"ok":true,"jobs":[...]}
    {"cmd":"log","job_id":"...","tail":200}                 → {"ok":true,"lines":[...]}
    {"cmd":"models"}                                        → {"ok":true,"models":[...]}
    {"cmd":"cancel","job_id":"..."}                         → {"ok":true}
    {"cmd":"resolve_dataset","dataset":{...}}               → {"ok":true,"result":{...}}
    {"cmd":"activate_model","dataset_type":"aircraft","name":"..."} → {"ok":true,"port":9008,...}
    {"cmd":"deactivate_model","dataset_type":"aircraft"}    → {"ok":true}
  任何错误统一返回 {"ok":false,"error":"..."}

  submit 支持 dataset（选定数据集，自动物化并把 data_root 注入训练参数）：
    {"cmd":"submit","name":"plane7_v1","preset":"plane_7class",
     "dataset":{"business":"part-recognition","domain":"aircraft",
                "classification":"机身","dataset":"机身样本集","version":"v2"},
     "split":{"ratio":[0.8,0.2],"seed":42}}
      → {"ok":true,"job_id":"...","data_root":"...","sample_counts":{"train":N,"test":M}}

工作区目录结构
--------------
  <workspace>/
    configs/<job_id>.json        作业配置记录（base config + params）
    jobs/<job_id>.json           作业台账（状态、pid、时间、指标）
    logs/<job_id>.log            训练日志（子进程 stdout+stderr）
    models/<dataset_type>/<name>/{model_best.pth, meta.json}   模型仓库

启动示例
--------
  python training_service.py \\
      --workspace /data/gridstar_training \\
      --train-root /data/train/4PT_train_7class \\
      --config-template /data/train/4PT_train_7class/Pointcept/configs/airplane/semseg-...py \\
      --train-cmd "{python} {train_root}/tools/train.py --config-file {config} --options {options} --options save_path={output_dir}" \\
      --port 9011 --http-port 9013

除 TCP（默认 9011）外，可用 --http-port 同进程再开一个 HTTP 监听（给 WebUI 直连，
默认 0 = 不开）。HTTP 命令与 TCP 一致，映射为：
  GET  /health                         → ping
  POST /training/submit                → submit
  POST /training/resolve_dataset       → resolve_dataset
  GET  /training/status?job_id=        → status
  GET  /training/jobs                  → jobs
  GET  /training/models                → models
  GET  /training/log?job_id=&tail=     → log
  POST /training/cancel                → cancel
  POST /training/model/enable          → model_enable（只写标记）
  POST /training/model/activate        → model_activate（自动探端口/接管旧实例/起推理实例 + 写 active 指针）
  POST /training/model/deactivate      → model_deactivate（停实例 + 清 active）

依赖：仅 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

# 推理端口/进程管理件与推理脚本同目录（bin/server/inference/）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "inference"))
_PORT_MANAGER_IMPORT_ERROR = None
try:
    import port_manager  # noqa: E402 - 须在 sys.path 调整后导入
except Exception as _exc:  # noqa: BLE001 - 模块缺失时只让“激活”退化，不拖垮训练服务
    port_manager = None
    _PORT_MANAGER_IMPORT_ERROR = _exc

MAX_HEADER_BYTES = 64 * 1024
RECV_CHUNK = 64 * 1024

# 推理脚本按类别数选：LABEL_NAMES 与 num_classes 硬编在脚本里，类别数对不上不能起。
INFERENCE_SCRIPT_BY_CLASSES = {
    6: "pointcloud_inference_server.py",
    7: "pointcloud_inference_server_7class.py",
}
# 领域 → 推理端口候选（首个为首选，其余为回退；与 C++ 侧默认一致：飞机 9008 / 导弹 9009）。
# 端口被非推理进程占着时自动顺延到下一个候选；被旧推理实例占着则尝试接管。
# 可用 --inference-ports "aircraft=9008|9108,missile=9009" 覆盖/扩充。
DEFAULT_INFERENCE_PORTS = {"aircraft": [9008, 9108], "missile": [9009, 9109]}

# 「启动中」状态超过这个秒数仍未结束，视为被中断的僵尸态（训练服务重启等），按 error 回前端。
ACTIVATING_TTL_SECONDS = 600


# ---------------------------------------------------------------------------
#  收发工具（与 dataset_manager_server.py 保持一致）
# ---------------------------------------------------------------------------

def recv_line(conn, limit=MAX_HEADER_BYTES):
    buffer = bytearray()
    while True:
        chunk = conn.recv(RECV_CHUNK)
        if not chunk:
            if not buffer:
                return None, b""
            return bytes(buffer), b""
        newline = chunk.find(b"\n")
        if newline != -1:
            buffer.extend(chunk[:newline])
            return bytes(buffer), chunk[newline + 1:]
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise ValueError("header too long")


def send_json(conn, payload: dict):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    conn.sendall(data)


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _to_float(value):
    """宽进严出：日志里抠出的数字串可能夹带杂质，转不动就返回 None，不带崩整段解析。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
#  训练服务
# ---------------------------------------------------------------------------

class TrainingService:

    def __init__(self, args):
        self.args = args
        self.workspace = Path(args.workspace).resolve()
        self.train_root = Path(args.train_root).resolve()
        # 数据集根：结构化定位 dataset 时用（须与 dataset_manager_server/dataset_admin 同根）
        self.datasets_root = (getattr(args, "datasets_root", "") or
                              os.environ.get("GRIDSTAR_DATASETS_ROOT", "")).strip()
        self.model_root = Path(args.model_root).resolve() if args.model_root \
            else self.workspace / "models"
        self.configs_dir = self.workspace / "configs"
        self.jobs_dir = self.workspace / "jobs"
        self.logs_dir = self.workspace / "logs"
        self.run_dir = self.workspace / "run"          # 推理实例的 pid 记录
        for d in (self.workspace, self.model_root, self.configs_dir, self.jobs_dir,
                  self.logs_dir, self.run_dir):
            d.mkdir(parents=True, exist_ok=True)

        # 推理实例托管：脚本目录、对外地址、领域→端口
        self.inference_dir = (Path(args.inference_dir).resolve()
                              if getattr(args, "inference_dir", None)
                              else Path(__file__).resolve().parent.parent / "inference")
        self.inference_host = (getattr(args, "inference_host", "") or "").strip()
        # 推理用 Pointcept 代码根：默认与训练根同（同包时可省），不一致时用 --inference-pointcept-root 单独指定
        _infer_pc = getattr(args, "inference_pointcept_root", "") or ""
        self.inference_pointcept_root = (Path(_infer_pc).resolve() if _infer_pc
                                         else self.train_root)
        # 起实例到端口监听的等待上限（模型加载/import 耗时长，10s 远远不够）
        try:
            self.inference_start_timeout = float(getattr(args, "inference_start_timeout", 0) or 120)
        except (TypeError, ValueError):
            self.inference_start_timeout = 120.0
        # 激活/停用是“先停后起”的复合操作；HTTP 与 TCP 线程可能并发调用，领域级串行避免互踩
        self._activate_lock = threading.Lock()
        self._starting = {}        # 领域 → 启动中信息（内存态；持久态在 activating.json）
        self._cancel_events = {}   # 领域 → 取消事件（deactivate 可中途叫停启动）
        # 领域 → 端口候选列表
        self.inference_ports = {key: list(val) for key, val in DEFAULT_INFERENCE_PORTS.items()}
        for item in (getattr(args, "inference_ports", "") or "").split(","):
            item = item.strip()
            if "=" not in item:
                continue
            key, _, val = item.partition("=")
            ports = [int(p) for p in re.split(r"[|+\s]+", val.strip()) if p.strip().isdigit()]
            if ports:
                self.inference_ports[key.strip()] = ports

        # .pgd → samples 转换器（分类即数据源时现场转换，用户无感）
        self.converter = Path(__file__).resolve().parent.parent / "dataset" / "pgd_to_training_sample.py"
        self.label_map = self.converter.parent / "label_map.json"

        self._lock = threading.Lock()
        self._processes = {}   # job_id -> Popen
        self._presets = None   # 预设表缓存（首次使用时加载）

    # ---------------- 协议层 ----------------

    def serve(self):
        print(f"[train] workspace = {self.workspace}", flush=True)
        print(f"[train] train_root = {self.train_root}", flush=True)
        print(f"[train] model_root = {self.model_root}", flush=True)
        print(f"[train] datasets_root = {self.datasets_root or '(unset)'}", flush=True)

        if self.args.http_port:
            threading.Thread(target=self._start_http, daemon=True).start()

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self.args.host, self.args.port))
        server.listen(16)
        print(f"[train] listening on {self.args.host}:{self.args.port}", flush=True)
        try:
            while True:
                conn, addr = server.accept()
                threading.Thread(target=self.handle_client, args=(conn, addr),
                                 daemon=True).start()
        except KeyboardInterrupt:
            print("\n[train] shutting down", flush=True)
        finally:
            server.close()

    # ---------------- HTTP 入口（给 WebUI 直连；TCP 协议保持不动） ----------------

    def _start_http(self):
        """同进程再开一个 HTTP 监听，命令与 TCP 一致；只依赖标准库。"""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlparse

        svc = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"   # 每条响应都必须带准确的 Content-Length

            def log_message(self, *args):
                pass

            def _cors(self):
                # WebUI 可能在别的源（本机 agent 或浏览器直开），放开跨域
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                requested = self.headers.get("Access-Control-Request-Headers")
                self.send_header("Access-Control-Allow-Headers", requested or "Content-Type")

            def _json(self, payload, status=200):
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self._cors()
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    return {}
                return data if isinstance(data, dict) else {}

            def _dispatch(self, method):
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                params = parse_qs(parsed.query)

                def qs(name, default=""):
                    values = params.get(name)
                    return values[0] if values else default

                body = self._body() if method == "POST" else {}
                try:
                    if path in ("/health", "/training/ping"):
                        return self._json({"ok": True, "time": now_str()})
                    if path == "/training/submit" and method == "POST":
                        return self._json(svc.cmd_submit(body))
                    if path == "/training/resolve_dataset" and method == "POST":
                        return self._json(svc.cmd_resolve_dataset(body))
                    if path == "/training/status":
                        return self._json(svc.cmd_status({"job_id": qs("job_id")}))
                    if path == "/training/jobs":
                        return self._json(svc.cmd_jobs())
                    if path == "/training/models":
                        return self._json(svc.cmd_models())
                    if path == "/training/model/enable" and method == "POST":
                        return self._json(svc.cmd_model_enable(body))
                    if path == "/training/model/activate" and method == "POST":
                        return self._json(svc.cmd_model_activate(body))
                    if path == "/training/model/deactivate" and method == "POST":
                        return self._json(svc.cmd_model_deactivate(body))
                    if path == "/training/log":
                        try:
                            tail = int(qs("tail", "200") or 200)
                        except ValueError:
                            tail = 200
                        return self._json(svc.cmd_log({"job_id": qs("job_id"), "tail": tail}))
                    if path == "/training/cancel" and method == "POST":
                        return self._json(svc.cmd_cancel(body))
                    return self._json({"ok": False, "error": "not found"}, 404)
                except Exception as exc:  # noqa: BLE001 - 兑底成 500，不让连接静默断
                    return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

            def do_GET(self):
                self._dispatch("GET")

            def do_POST(self):
                self._dispatch("POST")

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self._cors()
                self.end_headers()

        try:
            server = ThreadingHTTPServer((self.args.host, self.args.http_port), Handler)
            server.daemon_threads = True
            print(f"[train] http on {self.args.host}:{self.args.http_port}", flush=True)
            server.serve_forever()
        except Exception as exc:  # noqa: BLE001
            print(f"[train] http listen failed: {type(exc).__name__}: {exc}", flush=True)

    def handle_client(self, conn, addr):
        try:
            line, _leftover = recv_line(conn)
            if line is None:
                return
            try:
                req = json.loads(line.decode("utf-8"))
            except Exception:
                send_json(conn, {"ok": False, "error": "invalid json header"})
                return
            if not isinstance(req, dict):
                send_json(conn, {"ok": False, "error": "header must be a json object"})
                return

            cmd = str(req.get("cmd", "")).lower()
            if cmd == "ping":
                send_json(conn, {"ok": True, "time": now_str()})
            elif cmd == "submit":
                send_json(conn, self.cmd_submit(req))
            elif cmd == "status":
                send_json(conn, self.cmd_status(req))
            elif cmd == "jobs":
                send_json(conn, self.cmd_jobs())
            elif cmd == "log":
                send_json(conn, self.cmd_log(req))
            elif cmd == "models":
                send_json(conn, self.cmd_models())
            elif cmd == "cancel":
                send_json(conn, self.cmd_cancel(req))
            elif cmd == "resolve_dataset":
                send_json(conn, self.cmd_resolve_dataset(req))
            elif cmd == "activate_model":
                send_json(conn, self.cmd_model_activate(req))
            elif cmd == "deactivate_model":
                send_json(conn, self.cmd_model_deactivate(req))
            else:
                send_json(conn, {"ok": False, "error": f"unknown cmd: {cmd!r}"})
        except Exception as exc:
            print(f"[train] error handling {addr}: {type(exc).__name__}: {exc}", flush=True)
            traceback.print_exc()
            try:
                send_json(conn, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            except Exception:
                pass
        finally:
            conn.close()

    # ---------------- 命令 ----------------

    def cmd_submit(self, req):
        name = str(req.get("name", "")).strip()
        if not name:
            return {"ok": False, "error": "name is required"}
        if not re.match(r"^[A-Za-z0-9_.\-]+$", name):
            return {"ok": False, "error": "name may only contain [A-Za-z0-9_.-]"}

        dataset_type = str(req.get("dataset_type", "default")).strip() or "default"
        num_classes = req.get("num_classes", None)
        label_names = req.get("label_names", []) or []
        params = req.get("params", {}) or {}
        if not isinstance(params, dict):
            return {"ok": False, "error": "params must be an object"}
        if not isinstance(label_names, list):
            return {"ok": False, "error": "label_names must be an array"}

        # 预设打底：req 里显式给的字段优先
        preset_name = str(req.get("preset", "")).strip()
        base_config_raw = str(req.get("base_config", "")).strip()
        if preset_name:
            preset = self._load_presets().get(preset_name)
            if not isinstance(preset, dict):
                return {"ok": False, "error": f"unknown preset: {preset_name}"}
            if num_classes is None:
                num_classes = preset.get("num_classes")
            if not label_names:
                label_names = preset.get("label_names", []) or []
            merged_params = dict(preset.get("params", {}) or {})
            merged_params.update(params)
            params = merged_params
            if not base_config_raw and preset.get("base_config"):
                base_config_raw = str(preset["base_config"])

        # 类别集（可选）：前端编排的类别，决定本次 num_classes 与标签重映射。
        # 给了就以它为准（覆盖 preset 的 num_classes / label_names），未列入的类别被当忽略。
        classes = req.get("classes")
        class_map = None
        if isinstance(classes, list) and classes:
            ids = []
            for item in classes:
                try:
                    ids.append(int(item.get("id")))
                except (AttributeError, TypeError, ValueError):
                    return {"ok": False, "error": "classes 里每项需含整数 id"}
            num_classes = len(ids)
            label_names = [str(item.get("en") or ("class_%d" % i))
                           for i, item in enumerate(classes)]
            class_map = {orig: new for new, orig in enumerate(ids)}

        # 增量训练（可选）：以某个已登记模型为初始化权重，基于它再训出一个新模型。
        # 请求带 base_model={"dataset_type":..,"name":..}，这里解析成绝对权重路径并注入
        # --options weight（前端「基础模型」选择对应于此）。类别须与基础模型一致，否则
        # head 维度对不上——不一致直接报错，不静默对齐。
        base_model_req = req.get("base_model")
        base_model_used = None
        if isinstance(base_model_req, dict) and base_model_req:
            bm_domain = str(base_model_req.get("dataset_type") or dataset_type or "default").strip() or "default"
            bm_name = str(base_model_req.get("name") or "").strip()
            if not bm_name:
                return {"ok": False, "error": "base_model.name is required"}
            for seg in (bm_domain, bm_name):
                if ".." in seg or "/" in seg or "\\" in seg:
                    return {"ok": False, "error": "invalid base_model dataset_type/name"}
            bm_meta = self._read_json(self.model_root / bm_domain / bm_name / "meta.json")
            if not bm_meta:
                return {"ok": False, "error": "base model not found: %s/%s" % (bm_domain, bm_name)}
            bm_weights = self.model_root / bm_domain / bm_name / (bm_meta.get("weights") or "model_best.pth")
            if not bm_weights.is_file():
                return {"ok": False, "error": "base model weights missing: %s" % bm_weights}
            bm_num_classes = bm_meta.get("num_classes")
            if num_classes is not None and bm_num_classes is not None \
                    and int(num_classes) != int(bm_num_classes):
                return {"ok": False, "error": (
                    "增量训练的类别数（%d）与基础模型 %s/%s（%d 类）不一致：增量训练须沿用基础模型的类别集"
                    % (int(num_classes), bm_domain, bm_name, int(bm_num_classes)))}
            # 显式给的 weight 优先（默认走基础模型权重，让下面的 --init-weight 不再兜底注入）
            if "weight" not in params:
                params["weight"] = str(bm_weights)
            base_model_used = {
                "dataset_type": bm_domain, "name": bm_name,
                "num_classes": bm_num_classes,
                "label_names": bm_meta.get("label_names") or [],
                "weights": str(bm_weights),
            }
            print("[train] %s incremental from %s/%s (weight=%s)"
                  % (name, bm_domain, bm_name, bm_weights), flush=True)

        base_config = base_config_raw or self.args.config_template
        if not base_config:
            return {"ok": False, "error": "no base_config and no --config-template set"}
        base_config = str(Path(base_config).resolve())

        job_id = self._new_job_id(name)
        output_dir = self.train_root / "exp" / job_id
        log_file = self.logs_dir / f"{job_id}.log"

        # 类别集生效时，生成一份覆盖了 num_classes / names 的 config（不动原 config）
        if class_map is not None:
            base_config = self._write_class_config(job_id, base_config, num_classes, label_names)

        # 选定数据集 → 物化成 train/test 目录，并把 data_root 注入训练参数。
        # 走 params（会被拼成 --options k=v），不改 config 模板、不碰模型结构与超参。
        material = None
        dataset_spec = req.get("dataset")
        if dataset_spec:
            try:
                material = self._materialize_dataset(job_id, dataset_spec, req.get("split"),
                                                     class_map=class_map)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "dataset materialize failed: %s: %s"
                        % (type(exc).__name__, exc)}
            data_root = material["data_root"]
            if any(k in params for k in ("data_root", "data.train.data_root")):
                print("[train] warn: dataset 覆盖了 params 里已有的 data_root", flush=True)
            params["data_root"] = data_root
            params["data.train.data_root"] = data_root
            params["data.val.data_root"] = data_root
            params["data.test.data_root"] = data_root

            # 类别口径校验：以预设/请求声明的 num_classes 为准，数据标签必须落在 [0, num_classes)。
            # 不一致就报错，不静默对齐（避免 6 类模型吃 7 类标签这类错配）。
            observed = [v for v in material.get("observed_labels", []) if v >= 0]
            if num_classes is not None and observed and max(observed) >= int(num_classes):
                return {"ok": False, "error": (
                    "数据集标签最大值为 %d，超过了声明的 %d 类：类别口径不一致"
                    "（数据集比预设多了类，或 num_classes 配小了）。数据集实际出现的类别：%s"
                    % (max(observed), int(num_classes), material.get("observed_labels", [])))}

        # 初始化权重（可选）：训练包备了 7 类扩展权重时，默认拿它初始化
        # （--init-weight 指向那份 .pth；文件不在就不注入，避免 CheckpointLoader 报错）
        init_weight = (getattr(self.args, "init_weight", "") or "").strip()
        if init_weight and "weight" not in params and Path(init_weight).is_file():
            params["weight"] = init_weight

        # 保存作业配置记录（base config + 参数）
        config_record = {
            "job_id": job_id,
            "name": name,
            "dataset_type": dataset_type,
            "num_classes": num_classes,
            "label_names": label_names,
            "base_config": base_config,
            "params": params,
            "output_dir": str(output_dir),
            "dataset": material,
            "base_model": base_model_used,
            "created_at": now_str(),
        }
        self._write_json(self.configs_dir / f"{job_id}.json", config_record)

        job = {
            "job_id": job_id,
            "name": name,
            "dataset_type": dataset_type,
            "num_classes": num_classes,
            "label_names": label_names,
            "params": params,
            "base_config": base_config,
            "output_dir": str(output_dir),
            "log_file": str(log_file),
            "dataset": material,
            "base_model": base_model_used,
            "status": "queued",
            "pid": None,
            "created_at": now_str(),
            "started_at": None,
            "finished_at": None,
            "metrics": {},
            "error": "",
            "model": None,
        }

        try:
            self._launch(job)
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = f"{type(exc).__name__}: {exc}"
            job["finished_at"] = now_str()
            self._save_job(job)
            return {"ok": False, "error": job["error"], "job_id": job_id}

        self._save_job(job)
        response = {"ok": True, "job_id": job_id, "output_dir": str(output_dir)}
        if material is not None:
            response["data_root"] = material["data_root"]
            response["sample_counts"] = {
                "train": material["train_count"], "test": material["test_count"]}
            response["small_dataset"] = material["small_dataset"]
            response["observed_labels"] = material.get("observed_labels", [])
            response["dropped_labels"] = material.get("dropped_labels", [])
        response["num_classes"] = num_classes
        response["label_names"] = label_names
        return response

    def cmd_status(self, req):
        job_id = str(req.get("job_id", ""))
        job = self._load_job(job_id)
        if job is None:
            return {"ok": False, "error": f"unknown job: {job_id}"}
        # 不论 running/done 都重解析一次日志：这样已完成的作业也能拿到最新口径的指标
        parsed = self._parse_progress(Path(job.get("log_file", "")))
        if parsed:
            job["metrics"] = parsed
        return {"ok": True, "job": job}
    def cmd_jobs(self):
        jobs = []
        for path in sorted(self.jobs_dir.glob("*.json")):
            job = self._read_json(path)
            if job:
                jobs.append({
                    "job_id": job.get("job_id"),
                    "name": job.get("name"),
                    "dataset_type": job.get("dataset_type"),
                    "status": job.get("status"),
                    "created_at": job.get("created_at"),
                })
        return {"ok": True, "jobs": jobs}

    def cmd_log(self, req):
        job_id = str(req.get("job_id", ""))
        tail = int(req.get("tail", 200))
        job = self._load_job(job_id)
        if job is None:
            return {"ok": False, "error": f"unknown job: {job_id}"}
        log_path = Path(job["log_file"])
        if not log_path.is_file():
            return {"ok": True, "lines": []}
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return {"ok": True, "lines": lines[-max(1, tail):]}

    def cmd_models(self):
        # 各领域当前的 active 指针（“启用”的真实出处）
        active_by_domain = {}
        for active_path in self.model_root.glob("*/active.json"):
            info = self._read_json(active_path)
            if isinstance(info, dict):
                active_by_domain[active_path.parent.name] = info
        # 各领域的启动中/失败状态（activating.json）
        activating_by_domain = {}
        for act_path in self.model_root.glob("*/activating.json"):
            info = self._read_json(act_path)
            if not isinstance(info, dict):
                continue
            if self._activating_stale(info):
                info = dict(info)
                info["state"] = "error"
                info["error"] = info.get("error") or "启动未完成（可能被中断），请重试"
            activating_by_domain[act_path.parent.name] = info
        models = []
        for meta_path in sorted(self.model_root.glob("*/*/meta.json")):
            meta = self._read_json(meta_path)
            if not meta:
                continue
            # 旧 meta 兼容：补齐 enabled 默认值与权重大小（缺失时现取一次文件大小）
            if not isinstance(meta.get("enabled"), bool):
                meta["enabled"] = False
            if meta.get("weight_bytes") is None:
                weight_path = meta_path.parent / (meta.get("weights") or "model_best.pth")
                try:
                    meta["weight_bytes"] = weight_path.stat().st_size
                except OSError:
                    pass
            # 合并“是否当前生效”及其推理地址：前端详情 / MCP 工具据此判断
            domain = meta.get("dataset_type", "default") or "default"
            act = active_by_domain.get(domain)
            is_active = bool(act and act.get("name") == meta.get("name"))
            meta["active"] = is_active
            if is_active:
                meta["inference"] = {
                    "host": act.get("host", ""),
                    "port": act.get("port"),
                    "num_classes": act.get("num_classes"),
                    "pid": act.get("pid"),
                }
            # 状态：ready（已生效）/ starting / error / idle
            pending = activating_by_domain.get(domain)
            if pending and pending.get("name") == meta.get("name"):
                meta["state"] = pending.get("state") or "starting"
                meta["state_error"] = pending.get("error", "")
            elif is_active:
                meta["state"] = "ready"
            else:
                meta["state"] = "idle"
            models.append(meta)
        return {"ok": True, "models": models, "active": active_by_domain,
                "activating": activating_by_domain}

    def cmd_model_enable(self, req):
        """标记模型是否启用：只写 meta.json 的 enabled 字段，不触发任何后续动作。"""
        name = str(req.get("name", "")).strip()
        dataset_type = str(req.get("dataset_type", "") or "default").strip() or "default"
        if not name:
            return {"ok": False, "error": "name is required"}
        for seg in (dataset_type, name):
            if ".." in seg or "/" in seg or "\\" in seg:
                return {"ok": False, "error": "invalid dataset_type/name"}
        meta_path = self.model_root / dataset_type / name / "meta.json"
        meta = self._read_json(meta_path)
        if not meta:
            return {"ok": False, "error": "model not found: %s/%s" % (dataset_type, name)}
        enabled = bool(req.get("enabled", True))
        meta["enabled"] = enabled
        self._write_json(meta_path, meta)
        print("[train] model %s: %s/%s" % ("enabled" if enabled else "disabled",
                                            dataset_type, name), flush=True)
        return {"ok": True, "name": name, "dataset_type": dataset_type, "enabled": enabled}

    # ---------------- 模型激活（部署推理实例 + active.json） ----------------

    def cmd_model_activate(self, req):
        """启用模型：同步校验后立即返回，实例在后台起（前端轮询 /training/models 看状态）。"""
        return self._do_model_activate(req)

    def _do_model_activate(self, req):
        """启用模型：先做同步校验（快、能立刻报错），再起后台线程拉实例。

        同步校验：模型存在、num_classes 有对应脚本、领域有端口候选、权重文件在。
        后台线程完成“停旧实例 → 起新实例 → 写 active.json”；期间状态落 activating.json,
        由 /training/models 回给前端（state=starting / ready / error）。
        """
        if port_manager is None:
            return {"ok": False, "error": "port_manager 模块缺失（应与 training_service.py 部署到同仓库的 "
                    "bin/server/inference/ 下）：%s" % _PORT_MANAGER_IMPORT_ERROR}
        name = str(req.get("name", "")).strip()
        dataset_type = str(req.get("dataset_type", "") or "default").strip() or "default"
        if not name:
            return {"ok": False, "error": "name is required"}
        for seg in (dataset_type, name):
            if ".." in seg or "/" in seg or "\\" in seg:
                return {"ok": False, "error": "invalid dataset_type/name"}
        meta = self._read_json(self.model_root / dataset_type / name / "meta.json")
        if not meta:
            return {"ok": False, "error": "model not found: %s/%s" % (dataset_type, name)}

        num_classes = meta.get("num_classes")
        script_name = INFERENCE_SCRIPT_BY_CLASSES.get(num_classes)
        if not script_name:
            return {"ok": False, "error": "no inference script for num_classes=%s (supported: %s)"
                                   % (num_classes, ",".join(str(k) for k in sorted(INFERENCE_SCRIPT_BY_CLASSES)))}
        script_path = self.inference_dir / script_name
        if not script_path.is_file():
            return {"ok": False, "error": "inference script missing: %s" % script_path}

        candidates = self.inference_ports.get(dataset_type)
        if not candidates:
            known = ",".join(sorted(self.inference_ports))
            return {"ok": False, "error": "no inference port for domain '%s' (known: %s; 用 --inference-ports 扩展)"
                                   % (dataset_type, known)}
        weights_path = self.model_root / dataset_type / name / (meta.get("weights") or "model_best.pth")
        if not weights_path.is_file():
            return {"ok": False, "error": "weights missing: %s" % weights_path}

        # 幂等：该领域已有实例在启动中，不重复起
        running = self._starting.get(dataset_type)
        if running:
            return {"ok": True, "state": "starting", "dataset_type": dataset_type, "name": name,
                    "port": running.get("port"), "note": "该领域已有实例正在启动，请稍候"}

        cancel = threading.Event()
        self._cancel_events[dataset_type] = cancel
        self._starting[dataset_type] = {
            "dataset_type": dataset_type, "name": name, "state": "starting", "error": "",
            "port": None, "started_at": now_str(), "updated_at": now_str(),
        }
        self._write_activating(dataset_type, self._starting[dataset_type])
        threading.Thread(
            target=self._activate_worker,
            args=(dataset_type, name, script_path, weights_path, list(candidates), cancel),
            name="activate-%s" % dataset_type, daemon=True).start()
        print("[train] activate scheduled: %s/%s" % (dataset_type, name), flush=True)
        return {"ok": True, "state": "starting", "dataset_type": dataset_type, "name": name,
                "port": None, "note": "已开始启动，首次加载模型可能要十几秒"}

    def _activate_worker(self, dataset_type, name, script_path, weights_path, candidates, cancel):
        """后台起实例：停旧 → 起新 → 写 active.json；全程持领域锁，可被 cancel 打断。"""
        try:
            with self._activate_lock:
                if cancel.is_set():
                    self._write_active(dataset_type, None)
                    self._write_activating(dataset_type, None)
                    return
                self._stop_domain_instance(dataset_type)
                self._write_active(dataset_type, None)
                started = self._start_inference_instance(
                    dataset_type, script_path, weights_path, candidates,
                    log_path=self.logs_dir / ("inference_%s.log" % dataset_type),
                    python=(self.args.python or ""), cancel=cancel)
                if cancel.is_set():
                    if started.get("ok"):
                        port_manager.kill(started["pid"])
                        self._remove_pid_record(started["port"])
                    self._write_active(dataset_type, None)
                    self._write_activating(dataset_type, None)
                    print("[train] activate cancelled: %s/%s" % (dataset_type, name), flush=True)
                    return
                if not started.get("ok"):
                    self._write_active(dataset_type, None)
                    self._write_activating(dataset_type, {
                        "dataset_type": dataset_type, "name": name, "state": "error",
                        "error": started.get("error", "启动失败"), "port": None,
                        "updated_at": now_str()})
                    print("[train] activate failed: %s/%s → %s"
                          % (dataset_type, name, started.get("error")), flush=True)
                    return
                port = started["port"]
                meta_now = self._read_json(self.model_root / dataset_type / name / "meta.json") or {}
                self._write_active(dataset_type, {
                    "dataset_type": dataset_type, "name": name,
                    "num_classes": meta_now.get("num_classes"),
                    "labels": meta_now.get("label_names") or [],
                    "host": self.inference_host or "127.0.0.1",
                    "port": port, "pid": started["pid"],
                    "script": str(script_path), "weights": str(weights_path),
                    "enabled": True, "updated_at": now_str()})
                self._write_activating(dataset_type, None)
                print("[train] model active: %s/%s → port %d (pid %d)%s"
                      % (dataset_type, name, port, started["pid"],
                         "  [" + started["note"] + "]" if started.get("note") else ""), flush=True)
        except Exception as exc:  # noqa: BLE001 - 后台线程不能静默失败
            self._write_active(dataset_type, None)
            self._write_activating(dataset_type, {
                "dataset_type": dataset_type, "name": name, "state": "error",
                "error": "%s: %s" % (type(exc).__name__, exc), "port": None, "updated_at": now_str()})
            print("[train] activate error: %s/%s → %s: %s"
                  % (dataset_type, name, type(exc).__name__, exc), flush=True)
        finally:
            self._starting.pop(dataset_type, None)
            self._cancel_events.pop(dataset_type, None)

    def cmd_model_deactivate(self, req):
        """停用模型：启动中则请求取消；否则同步停（几秒）。"""
        return self._do_model_deactivate(req)

    def _do_model_deactivate(self, req):
        dataset_type = str(req.get("dataset_type", "") or "").strip()
        if not dataset_type:
            return {"ok": False, "error": "dataset_type is required"}
        running = self._starting.get(dataset_type)
        if running:
            event = self._cancel_events.get(dataset_type)
            if event is not None:
                event.set()
            print("[train] deactivate: cancel requested for %s" % dataset_type, flush=True)
            return {"ok": True, "state": "stopping", "name": running.get("name"),
                    "note": "启动中，已请求取消"}
        with self._activate_lock:
            info = self._read_active(dataset_type)
            stopped = self._stop_domain_instance(dataset_type)
            self._write_active(dataset_type, None)
            self._write_activating(dataset_type, None)
        print("[train] model deactivated: %s (stopped=%s)" % (dataset_type, stopped), flush=True)
        return {"ok": True, "state": "idle", "name": (info or {}).get("name"),
                "stopped": bool(stopped), "stopped_pids": stopped}

    # ---------------- active.json 与推理进程管理 ----------------

    def _active_path(self, dataset_type):
        return self.model_root / dataset_type / "active.json"

    def _read_active(self, dataset_type):
        info = self._read_json(self._active_path(dataset_type))
        return info if isinstance(info, dict) else None

    def _write_active(self, dataset_type, info):
        if info is None:
            try:
                self._active_path(dataset_type).unlink()
            except OSError:
                pass
            return
        self._write_json(self._active_path(dataset_type), info)

    def _pid_record(self, port):
        return self.run_dir / ("inference_%d.json" % port)

    def _activating_path(self, dataset_type):
        return self.model_root / dataset_type / "activating.json"

    def _write_activating(self, dataset_type, info):
        """写/清“启动中”状态；前端靠它显示转圈（真实生效仍看 active.json）。"""
        if info is None:
            try:
                self._activating_path(dataset_type).unlink()
            except OSError:
                pass
            return
        self._write_json(self._activating_path(dataset_type), info)

    @staticmethod
    def _activating_stale(info):
        """启动中状态是否已过期（训练服务重启/进程被中断留下的僵尸态）。error 态不算过期。"""
        if info.get("state") == "error":
            return False
        try:
            began = datetime.strptime(info.get("started_at") or "", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False
        return (datetime.now() - began).total_seconds() > ACTIVATING_TTL_SECONDS

    def _start_inference_instance(self, dataset_type, script_path, weights_path, candidates, log_path, python="", cancel=None):
        """在候选端口上起一个推理实例：自动探测、接管旧推理实例、或改用空闲端口。

        cancel（threading.Event）非空时，等待途中可被叫停（停用请求），会清掉刚起的进程。
        返回 {"ok", "pid", "port", "note", "error"}（取消时 ok=False + cancelled=True）。
        """
        if port_manager is None:
            return {"ok": False, "error": "port_manager 模块缺失（应与 training_service.py 部署到同仓库的 "
                    "bin/server/inference/ 下）：%s" % _PORT_MANAGER_IMPORT_ERROR}
        if cancel is not None and cancel.is_set():
            return {"ok": False, "cancelled": True, "error": "已取消"}
        if not self.train_root:
            return {"ok": False, "error": "train_root 未配置（--train-root），推理脚本需要 Pointcept 代码根"}
        python = python or sys.executable
        pointcept_root = self.inference_pointcept_root or self.train_root

        # 1) 过期的 pid 记录只做清理，不据此杀进程（pid 会被系统复用，杀错代价大）；
        #    真正停实例由调用方先走的 _stop_domain_instance 和第 2 步的端口接管完成。
        for port in candidates:
            if not port_manager.in_use(int(port)):
                self._remove_pid_record(int(port))

        # 2) 选端口：空闲 → 直接用；旧推理实例（本领域）→ 接管；别的进程 → 顺延候选
        note = ""
        port = None
        for cand in candidates:
            cand = int(cand)
            if not port_manager.in_use(cand):
                port = cand
                break
            info = port_manager.inspect(cand)
            if info.get("unknown_owner"):
                note = "端口 %d 被占用但查不到归属进程，跳过" % cand
                continue
            mine = [x for x in info["listeners"]
                    if x["inference"] and x.get("domain") in (None, dataset_type)]
            if mine:
                res = port_manager.stop_port(cand, only_domain=dataset_type)
                if res["error"]:
                    return {"ok": False, "error": (
                        "端口 %d 上的旧推理实例停不掉（%s）；请手动清理，“或”给该领域配一个备用端口"
                        "（--inference-ports %s=…|%d）" % (cand, res["error"], dataset_type, cand + 100))}
                if not port_manager.in_use(cand):
                    port = cand
                    note = "已接管端口 %d 上的旧推理实例(pid %s)" % (
                        cand, ",".join(str(p) for p in res["stopped"]) or "?")
                    break
                return {"ok": False, "error": "端口 %d 已停旧实例但仍被占用" % cand}
            # 被别的进程占着（或别的领域的推理）：不动它，试下一个候选端口
            note = "端口 %d 被其它进程占用（pid %s），改用空闲端口" % (
                cand, ",".join(str(x["pid"]) for x in info["listeners"]))
        if port is None:
            return {"ok": False, "error": "候选端口 %s 都不可用；请释放端口或扩展 --inference-ports"
                    % ",".join(str(c) for c in candidates)}

        # 3) 起进程
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # -u：不缓冲（脚本到“模型加载完”才打印，中间静默；万一以后有缓冲，-u 保证日志不丢）
        cmd = [python, "-u", str(script_path), "--model", str(weights_path),
               "--pointcept-root", str(pointcept_root), "--port", str(port)]
        self._log_note(log_path, "start: %s" % " ".join(cmd))
        with open(log_path, "ab", buffering=0) as log_handle:
            proc = subprocess.Popen(cmd, cwd=str(self.inference_dir), stdout=log_handle,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        # 4) 探活：端口监听成功才算起来（脚本先加载模型才 bind，耐心等；期间给日志写心跳）
        timeout = max(5.0, float(self.inference_start_timeout))
        iterations = int(timeout / 0.25)
        note_every = min(40, max(4, iterations // 3))   # 心跳：约每 10s 一行，短超时时也至少落两行
        ready = False
        last_note = 0
        for i in range(iterations):
            if cancel is not None and cancel.is_set():
                if proc.poll() is None:
                    self._log_note(log_path, "cancel: 收到停用请求，终止正在启动的实例")
                    port_manager.kill(proc.pid)
                return {"ok": False, "cancelled": True, "error": "已取消"}
            if port_manager.in_use(port):
                ready = True
                break
            if proc.poll() is not None:
                return {"ok": False, "error": "推理进程启动后立刻退出（exit=%s）；日志尾部：%s"
                        % (proc.returncode, self._tail_lines(log_path, 12))}
            if i - last_note >= note_every:
                last_note = i
                self._log_note(log_path, "waiting: 端口 %d 尚未监听（已 %.0fs，pid %d 存活，应在加载模型）"
                               % (port, i * 0.25, proc.pid))
            time.sleep(0.25)
        if not ready:
            self._log_note(log_path, "timeout: %.0fs 内端口 %d 未监听，终止实例" % (timeout, port))
            port_manager.kill(proc.pid)
            return {"ok": False, "error":
                    "推理实例 %.0f 秒内未监听端口 %d（进程存活但模型未加载完）；"
                    "可调大 --inference-start-timeout。日志尾部：%s"
                    % (timeout, port, self._tail_lines(log_path, 15))}
        self._log_note(log_path, "listening: 端口 %d 已就绪（pid %d）" % (port, proc.pid))
        self._write_json(self._pid_record(port),
                         {"pid": proc.pid, "port": port, "script": str(script_path),
                          "weights": str(weights_path), "started_at": now_str()})
        return {"ok": True, "pid": proc.pid, "port": port, "note": note}

    def _remove_pid_record(self, port):
        try:
            os.remove(self._pid_record(port))
        except OSError:
            pass

    @staticmethod
    def _log_note(path, text):
        """往推理日志里落一行（父进程写，不依赖子进程输出）——日志不空、有进度可查。"""
        try:
            with open(path, "a", encoding="utf-8") as fp:
                fp.write("[%s] %s\n" % (now_str(), text))
        except OSError:
            pass

    @staticmethod
    def _tail_lines(path, n):
        try:
            with open(path, "rb") as fp:
                data = fp.read(-1)
            lines = data.decode("utf-8", "replace").splitlines()
            return " | ".join(line.strip() for line in lines[-n:] if line.strip()) or "(空)"
        except OSError:
            return "(读不到日志)"

    def _domain_ports(self, dataset_type):
        """该领域要照看的端口：active 指针里的实际端口 + 候选端口。"""
        ports = []
        info = self._read_active(dataset_type)
        if info and info.get("port"):
            ports.append(int(info["port"]))
        for port in self.inference_ports.get(dataset_type, []):
            if int(port) not in ports:
                ports.append(int(port))
        return ports

    def _stop_domain_instance(self, dataset_type):
        """停某领域的推理实例：先按 pid 记录，再按端口兜底（只停本领域或认不出领域的推理服务）。

        返回已停 pid 列表。这样即使 pid 记录丢了、或实例是 start_services.sh 起的，
        也能按端口找回来——不再出现“端口被占却停不掉”。
        """
        if port_manager is None:
            return []
        stopped = []
        ports = self._domain_ports(dataset_type)
        for port in ports:
            # 按记录杀前先认一眼：pid 活着且命令行确实是推理服务才杀（防 pid 复用误杀）
            record = self._read_json(self._pid_record(port))
            if isinstance(record, dict) and record.get("pid"):
                pid = int(record["pid"])
                if port_manager.pid_alive(pid) and port_manager.is_inference_pid(pid):
                    if port_manager.kill(pid):
                        stopped.append(pid)
                self._remove_pid_record(port)
        for port in ports:
            res = port_manager.stop_port(port, only_domain=dataset_type)
            stopped.extend(res["stopped"])
        return sorted(set(stopped))

    def cmd_cancel(self, req):
        job_id = str(req.get("job_id", ""))
        proc = self._processes.get(job_id)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            return {"ok": True, "cancelled": job_id}
        return {"ok": False, "error": f"job not running: {job_id}"}

    def cmd_resolve_dataset(self, req):
        """干跑：只解析数据集、物化到临时目录并回出样本数，不启动训练。

        给前端「选完数据集先看有多少样本」用，也方便排错。
        """
        dataset_spec = req.get("dataset")
        if not dataset_spec:
            return {"ok": False, "error": "dataset is required"}
        out_root = req.get("out") or str(Path(tempfile.gettempdir()) / "gridstar_resolve_dataset")
        try:
            material = self._materialize_dataset("resolve", dataset_spec, req.get("split"),
                                                 out_root=Path(out_root))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        return {"ok": True, "result": material}

    # ---------------- 数据集物化 ----------------

    def _materialize_dataset(self, job_id, dataset_spec, split_spec, out_root=None, class_map=None):
        """定位并物化数据集；返回 materialize_dataset 的统计字典。

        dataset_spec：dict（business/domain/classification[/dataset[/version]]）或路径字符串。
                      只给到分类时，自动把分类下的 .pgd 转成 samples（用户无感）。
        split_spec  ：可选 {"ratio":[0.8,0.2],"seed":42}。
        out_root    ：缺省落在 <workspace>/jobs/<job_id>/data。
        """
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import materialize_dataset  # 与本服务同目录

        if out_root is None:
            out_root = self.jobs_dir / job_id / "data"
        ratio = materialize_dataset.DEFAULT_SPLIT_RATIO
        seed = materialize_dataset.DEFAULT_SEED
        if isinstance(split_spec, dict):
            if split_spec.get("ratio"):
                ratio = tuple(float(x) for x in split_spec["ratio"])
            if split_spec.get("seed") is not None:
                seed = int(split_spec["seed"])
        # 先拿到 samples 目录：已转过就用现成的，只给到分类就把分类下的 .pgd 现场转出来
        samples_dir, source = materialize_dataset.prepare_samples(
            self.datasets_root, dataset_spec, self.workspace / "prepare" / job_id,
            converter=self.converter, python=self.args.python or None,
            label_map=self.label_map if self.label_map.is_file() else None)
        result = materialize_dataset.materialize(
            samples_dir, out_root, ratio=ratio, seed=seed, class_map=class_map)
        result["source"] = source
        return result

    def _write_class_config(self, job_id, base_config, num_classes, label_names):
        """生成一份以类别集为准的 config：_base_ 指原 config，覆盖 model/data 的 num_classes 与 names。

        不改训练包里的 config；类别顺序即输出 id。
        """
        target = self.configs_dir / f"{job_id}_classes.py"
        body = (
            "# 由训练服务生成：在 %s 基础上按类别集覆盖 num_classes 与 names\n"
            "_base_ = [\"%s\"]\n\n"
            "model = dict(num_classes=%d)\n"
            "data = dict(num_classes=%d, names=%r)\n"
            % (Path(base_config).name, str(base_config).replace("\\", "/"),
               int(num_classes), int(num_classes), list(label_names))
        )
        target.write_text(body, encoding="utf-8")
        return str(target)

    # ---------------- 训练启动与监控 ----------------

    def _launch(self, job):
        job_id = job["job_id"]
        output_dir = Path(job["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)
        log_file = Path(job["log_file"])

        command = self._build_command(job)
        print(f"[train] {job_id} launch: {' '.join(command)}", flush=True)

        env = dict(os.environ)
        # 子进程输出强制无缓冲：stdout 重定向到文件时默认是块缓冲，
        # 会让日志成块滞后落盘，连带 /training/log 与进度解析都读到旧内容。
        env["PYTHONUNBUFFERED"] = "1"
        env["GRIDSTAR_JOB_ID"] = job_id
        if job.get("num_classes") is not None:
            env["GRIDSTAR_NUM_CLASSES"] = str(job["num_classes"])
        env["GRIDSTAR_DATASET_TYPE"] = str(job.get("dataset_type", ""))
        # Pointcept 需要代码根与 libs 在 PYTHONPATH 上（官方启动脚本也这么做），
        # 否则子进程 import pointcept 会失败。train_root 指 Pointcept 层。
        root = str(self.train_root)
        extra = os.pathsep.join([root, os.path.join(root, "libs")])
        env["PYTHONPATH"] = extra + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

        log_handle = open(log_file, "a", encoding="utf-8")
        log_handle.write(f"==== job {job_id} started at {now_str()} ====\n")
        log_handle.write("$ " + " ".join(command) + "\n")
        log_handle.flush()

        proc = subprocess.Popen(
            command,
            cwd=str(self.train_root),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            env=env,
        )
        job["status"] = "running"
        job["pid"] = proc.pid
        job["started_at"] = now_str()
        self._processes[job_id] = proc
        self._save_job(job)

        threading.Thread(target=self._monitor, args=(job_id, proc, log_handle),
                         daemon=True).start()

    def _monitor(self, job_id, proc, log_handle):
        returncode = proc.wait()
        try:
            log_handle.close()
        except Exception:
            pass

        job = self._load_job(job_id) or {}
        job["finished_at"] = now_str()
        try:
            job["metrics"] = self._parse_progress(Path(job.get("log_file", "")))
        except Exception as exc:  # 解析再出岔子也不能带崩收尾，否则模型不登记、台账停在 running
            job["metrics"] = {}
            job["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
        job["returncode"] = returncode

        if returncode == 0:
            job["status"] = "done"
            try:
                model = self._register_model(job)
                job["model"] = model
            except Exception as exc:
                job["model_error"] = f"{type(exc).__name__}: {exc}"
        else:
            job["status"] = "failed"
            job["error"] = f"training exited with code {returncode}"

        self._save_job(job)
        self._processes.pop(job_id, None)
        print(f"[train] {job_id} finished: {job.get('status')} (rc={returncode})", flush=True)

    def _build_command(self, job):
        params = job.get("params", {}) or {}
        options = [f"{k}={v}" for k, v in params.items()]
        # save_path 必须和其余参数写在同一个 --options 里：Pointcept 的 --options 是
        # DictAction（setattr 赋值），写两个 --options 会互相覆盖，只留最后一个。
        output_dir = job.get("output_dir", "")
        if output_dir:
            options = [item for item in options if not item.startswith("save_path=")]
            options.append(f"save_path={output_dir}")
        values = {
            "python": self.args.python or sys.executable,
            "train_root": str(self.train_root),
            "config": job.get("base_config", ""),
            "options": " ".join(options),
            "output_dir": job.get("output_dir", ""),
            "job_id": job.get("job_id", ""),
            "name": job.get("name", ""),
            "log_file": job.get("log_file", ""),
        }
        rendered = self.args.train_cmd.format(**values)
        posix = (os.name != "nt")
        return shlex.split(rendered, posix=posix)

    # ---------------- 参数预设 ----------------

    def _load_presets(self):
        if self._presets is None:
            path = Path(self.args.presets) if self.args.presets \
                else Path(__file__).resolve().parent / "training_presets.json"
            self._presets = self._read_json(path) or {}
        return self._presets

    # ---------------- 模型登记 ----------------

    def _register_model(self, job):
        output_dir = Path(job["output_dir"])
        weights = self._find_weights(output_dir)
        if weights is None:
            return None

        dataset_type = job.get("dataset_type", "default") or "default"
        name = job.get("name", job["job_id"])
        target_dir = self.model_root / dataset_type / name
        target_dir.mkdir(parents=True, exist_ok=True)

        target_weights = target_dir / "model_best.pth"
        shutil.copy2(weights, target_weights)

        meta = {
            "name": name,
            "dataset_type": dataset_type,
            "num_classes": job.get("num_classes"),
            "label_names": job.get("label_names", []),
            "params": job.get("params", {}),
            "metrics": job.get("metrics", {}),
            "base_config": job.get("base_config", ""),
            "job_id": job.get("job_id"),
            "weights": "model_best.pth",
            "created_at": job.get("created_at"),
            "finished_at": job.get("finished_at"),
            # 是否启用：仅为 meta 上的标记（历史遗留）。真正生效的是领域级 active.json
            # （由 /training/model/activate 写入，记 host/port），前端与 MCP 只认 active。
            "enabled": False,
        }
        # 权重大小：登记时量一次，前端详情直接读，不再各自去 stat
        try:
            meta["weight_bytes"] = target_weights.stat().st_size
        except OSError:
            meta["weight_bytes"] = None
        # 增量训练血缘：本次基于哪个已登记模型续训（从零训练则为 None）
        base_model = job.get("base_model")
        if isinstance(base_model, dict) and base_model:
            meta["base_model"] = {
                "dataset_type": base_model.get("dataset_type"),
                "name": base_model.get("name"),
                "num_classes": base_model.get("num_classes"),
            }
        # 数据集摘要：样本量/标签，取自本次训练物化的结果
        material = job.get("dataset")
        if isinstance(material, dict) and material:
            meta["dataset"] = {
                "source": material.get("source"),
                "train_count": material.get("train_count"),
                "test_count": material.get("test_count"),
                "observed_labels": material.get("observed_labels", []),
            }
        self._write_json(target_dir / "meta.json", meta)
        print(f"[train] model registered: {target_dir}", flush=True)
        return {"dir": str(target_dir), "weights": str(target_weights)}

    @staticmethod
    def _find_weights(output_dir: Path):
        candidates = [
            output_dir / "model" / "model_best.pth",
            output_dir / "model_best.pth",
            output_dir / "model" / "model_last.pth",
            output_dir / "model_last.pth",
        ]
        for path in candidates:
            if path.is_file():
                return path
        for path in output_dir.rglob("model_best.pth"):
            return path
        return None

    # ---------------- 进度解析（宽松，可随实际日志调整） ----------------

    @staticmethod
    def _parse_progress(log_path: Path):
        metrics = {}
        if not log_path or not Path(log_path).is_file():
            return metrics
        try:
            text = Path(log_path).read_text(encoding="utf-8", errors="replace")
        except Exception:
            return metrics

        # epoch：这个训练器打的是 "Train: [8/10][1/7] ..."（日志里未必有 "Epoch" 字样）。
        # 先认 "Epoch/Train: cur/total"，认不到再退回认孤立的 [cur/total] 或单个 epoch 数字；
        # 取出现过的最大 cur，避开末尾总结行的干扰。
        pairs = re.findall(r"(?:[Ee]poch|Train:)\s*\[?\s*(\d+)\s*[/／]\s*(\d+)\s*\]?", text)
        if not pairs:
            pairs = re.findall(r"\[(\d+)\s*[/／]\s*(\d+)\]", text)
        if not pairs:
            pairs = [(n, "") for n in re.findall(r"[Ee]poch\s*\[?\s*(\d+)", text)]
        curs = [int(a) for a, _ in pairs]
        if curs:
            metrics["epoch"] = max(curs)
        totals = [int(b) for _, b in pairs if b]
        if totals:
            metrics["epoch_total"] = max(totals)

        # "Val result: mIoU/mAcc/allAcc a/b/c." 三个指标挤在一行，要成组取。
        # 数字用「至多一个小数点、以数字结尾」的正则：写成 [0-9.]+ 会把句末的
        # 『.』也吃进第三个数，float('0.9902.') 直接抛 ValueError，
        # 把整个 /training/status 带崩（前端进度条就卡住不动了）。
        val = re.findall(
            r"mIoU\s*/\s*mAcc\s*/\s*allAcc\s+"
            r"([0-9]*\.?[0-9]+)\s*/\s*([0-9]*\.?[0-9]+)\s*/\s*([0-9]*\.?[0-9]+)", text)
        if val:
            trio = [_to_float(x) for x in val[-1]]
            if all(v is not None for v in trio):
                metrics["mIoU"], metrics["mAcc"], metrics["allAcc"] = trio
        else:
            for key in ("mIoU", "mAcc", "allAcc"):
                found = re.findall(key + r"[^\d]{0,8}([0-9]*\.?[0-9]+)", text)
                num = _to_float(found[-1]) if found else None
                if num is not None:
                    metrics[key] = num

        loss_matches = re.findall(r"loss[^\d]{0,8}([0-9]*\.?[0-9]+)", text, flags=re.IGNORECASE)
        num = _to_float(loss_matches[-1]) if loss_matches else None
        if num is not None:
            metrics["loss"] = num

        return metrics

    # ---------------- 台账读写 ----------------

    def _new_job_id(self, name):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"{stamp}_{name}"
        with self._lock:
            index = 1
            candidate = job_id
            while (self.jobs_dir / f"{candidate}.json").exists():
                candidate = f"{job_id}_{index}"
                index += 1
        return candidate

    def _job_path(self, job_id):
        return self.jobs_dir / f"{job_id}.json"

    def _load_job(self, job_id):
        return self._read_json(self._job_path(job_id))

    def _save_job(self, job):
        with self._lock:
            self._write_json(self._job_path(job["job_id"]), job)

    @staticmethod
    def _read_json(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                return json.load(fp)
        except Exception:
            return None

    @staticmethod
    def _write_json(path, payload):
        tmp = Path(str(path) + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


# ---------------------------------------------------------------------------
#  入口
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(description="GridStar training orchestration TCP server")
    parser.add_argument("--host", default="0.0.0.0", help="TCP 监听地址")
    parser.add_argument("--port", type=int, default=9011, help="TCP 监听端口")
    parser.add_argument("--http-port", type=int, default=0,
                        help="HTTP 监听端口（给 WebUI 直连；0 = 不开）")
    parser.add_argument("--workspace", type=Path, required=True,
                        help="工作区（configs/jobs/logs/models 的父目录）")
    parser.add_argument("--train-root", type=Path, required=True,
                        help="Pointcept 代码根（含 tools/ 与 configs/；也是训练进程的 cwd）")
    parser.add_argument("--config-template", default="",
                        help="默认基础 config 路径（submit 未给 base_config 时使用）")
    parser.add_argument("--model-root", type=Path, default=None,
                        help="模型仓库根目录（缺省 <workspace>/models）")
    parser.add_argument("--python", default="",
                        help="训练用 python 可执行（缺省用本服务同款）")
    parser.add_argument("--train-cmd", default=(
        "{python} {train_root}/tools/train.py "
        "--config-file {config} --options {options}"),
        help="训练命令模板，占位符：{python} {train_root} {config} {options} "
             "{output_dir} {job_id} {name} {log_file}。"
             "注意：Pointcept 的 --options 是 DictAction（setattr 赋值），"
             "写两个 --options 会互相覆盖，save_path 已由服务并进 {options}。")
    parser.add_argument("--init-weight", default="",
                        help="初始化权重（可选；存在则作为 --options weight 注入，供 7 类从扩展权重初始化）")
    parser.add_argument("--presets", default="",
                        help="训练参数预设表路径（缺省同目录 training_presets.json）")
    parser.add_argument("--datasets-root", default="",
                        help="数据集根（结构化 dataset 定位用；缺省读 GRIDSTAR_DATASETS_ROOT）")
    parser.add_argument("--inference-dir", type=Path, default=None,
                        help="推理脚本目录（缺省 bin/server/inference，即本文件上级的 inference/）")
    parser.add_argument("--inference-ports", default="",
                        help="领域→推理端口候选，逗号分隔领域、| 分隔候选，如 aircraft=9008|9108,missile=9009；"
                             "缺省 aircraft=9008|9108,missile=9009|9109")
    parser.add_argument("--inference-host", default="",
                        help="写入 active.json 的对外地址（缺省 127.0.0.1；跨机部署填服务器可达 IP）")
    parser.add_argument("--inference-pointcept-root", default="",
                        help="推理实例用的 Pointcept 代码根（缺省复用 --train-root；与训练根不同时必填）")
    parser.add_argument("--inference-start-timeout", type=float, default=120,
                        help="起推理实例后等端口监听的上限秒数（缺省 120；冷缓存首次加载模型可能较慢）")
    return parser.parse_args()


def main():
    args = parse_args()
    TrainingService(args).serve()


if __name__ == "__main__":
    main()
