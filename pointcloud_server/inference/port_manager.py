#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""port_manager.py — 推理实例的端口与进程管理（服务器侧）。

为什么需要它
------------
推理服务是常驻进程、端口是硬资源，而端口可能被三类东西占着：
  1) 本训练服务自己起过的实例（有 pid 记录）；
  2) start_services.sh 手工起的固定权重实例（pid 记录在别处）；
  3) 别的进程 / 上次没退干净的僵死进程。
早先「启用模型」只在有自己 pid 记录时才停，遇到 2/3 就直接拒绝，于是出现
「端口 9008 仍被占用且停不掉旧实例」。

本模块把「探测 → 判定归属 → 接管或改端口」集中到一处，训练服务激活时调用，
start_services.sh 也可用同一份逻辑（CLI：status / stop / free），避免两处各写一套。

判定原则（不误杀）
------------------
- 只有当占用者是**推理服务**（命令行含 pointcloud_inference_server）时才接管；
- 是推理服务但停不掉（权限不足 / 僵死）→ 报错，不另起第二个（同领域一个实例，省显存）；
- 不是推理服务（别的进程）→ 不动它，改用一个空闲端口；
- 探测不到 pid 但端口在用（缺 lsof/ss 等工具）→ 当作“非推理”，改端口。

依赖：Python 标准库；POSIX 上优先用 lsof / ss / fuser，Windows 上退到 netstat+taskkill。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

INFERENCE_MARK = "pointcloud_inference_server"
_MODEL_PATH_RE = re.compile(r"models[/\\]([^/\\]+)[/\\]")


def _run(cmd, timeout=6):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or ""), (proc.stderr or "")
    except Exception:
        return 1, "", ""


def in_use(port):
    """端口是否已被监听。bind 不带 SO_REUSEADDR：有监听者就失败，判得准。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1.0)
    try:
        sock.bind(("127.0.0.1", int(port)))
        return False
    except OSError:
        return True
    finally:
        sock.close()


def _cmdline_of(pid):
    if os.name == "posix":
        try:
            raw = open("/proc/%d/cmdline" % pid, "rb").read()
            return " ".join(part.decode("utf-8", "replace")
                            for part in raw.split(b"\x00") if part)
        except OSError:
            pass
        rc, out, _ = _run(["ps", "-p", str(pid), "-o", "args="])
        return out.strip()
    rc, out, _ = _run(["powershell", "-NoProfile", "-Command",
                       "(Get-CimInstance Win32_Process -Filter \"ProcessId=%d\").CommandLine" % pid])
    return out.strip()


def listeners(port):
    """某端口上的监听进程 [(pid, cmdline), ...]；探测不到返回 []。"""
    pids = []
    if os.name == "posix":
        if shutil.which("lsof"):
            _, out, _ = _run(["lsof", "-ti", "tcp:%d" % port, "-sTCP:LISTEN"])
            pids = [int(x) for x in out.split() if x.strip().isdigit()]
        if not pids and shutil.which("ss"):
            _, out, _ = _run(["ss", "-ltnpH", "sport = :%d" % port])
            pids = [int(m) for m in re.findall(r"pid=(\d+)", out)]
        if not pids and shutil.which("fuser"):
            _, out, _ = _run(["fuser", "%d/tcp" % port])
            pids = [int(x) for x in out.split() if x.strip().isdigit()]
    else:
        _, out, _ = _run(["netstat", "-ano", "-p", "TCP"])
        for line in out.splitlines():
            if "LISTEN" in line.upper() and re.search(r"[:.]%d\b" % port, line):
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pids.append(int(parts[-1]))
    return [(pid, _cmdline_of(pid)) for pid in dict.fromkeys(pids)]


def is_inference(cmdline):
    return INFERENCE_MARK in (cmdline or "")


def domain_of(cmdline):
    """从命令行里的 --model 路径反推领域：.../models/<领域>/<名称>/...，取不到返回 None。"""
    match = _MODEL_PATH_RE.search(cmdline or "")
    return match.group(1) if match else None


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    except Exception:
        return False
    return True


def kill(pid, wait=5.0):
    """TERM → 等 → KILL。返回是否已不存活。"""
    if not pid_alive(pid):
        return True
    try:
        os.kill(int(pid), signal.SIGTERM)
    except Exception:
        return not pid_alive(pid)
    deadline = time.time() + wait
    while time.time() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    try:
        if os.name == "posix":
            os.kill(int(pid), signal.SIGKILL)
        else:
            _run(["taskkill", "/PID", str(pid), "/F"])
    except Exception:
        pass
    time.sleep(0.3)
    return not pid_alive(pid)


def cmdline_of(pid):
    """取进程命令行（拿不到返回 ""）。供调用方校验 pid 是否真的指向推理服务。"""
    return _cmdline_of(pid)


def is_inference_pid(pid):
    """某 pid 是否为推理服务（防 pid 复用误杀：杀前先认一眼）。"""
    return is_inference(_cmdline_of(pid))


def stop_port(port, kill_non_inference=False, only_domain=None):
    """停掉某端口上的监听者。

    默认只停推理服务（其余进程不动）。only_domain 非空时，只停“领域匹配或认不出领域”的
    推理服务（避免误停别的领域偶然占到这个端口的实例）。返回 dict：
      {"stopped": [pid...], "skipped": [{"pid","cmdline"}...], "unknown": bool, "error": str}
    """
    result = {"stopped": [], "skipped": [], "unknown": False, "error": ""}
    if not in_use(port):
        return result
    found = listeners(port)
    if not found:
        # 端口在用但查不到归属（缺工具/受限）——不猜，交由调用方改端口
        result["unknown"] = True
        return result
    for pid, cmdline in found:
        if is_inference(cmdline) or kill_non_inference:
            if only_domain is not None and is_inference(cmdline):
                dom = domain_of(cmdline)
                if dom is not None and dom != only_domain:
                    result["skipped"].append({"pid": pid, "cmdline": (cmdline or "")[:200]})
                    continue
            if kill(pid):
                result["stopped"].append(pid)
            else:
                result["error"] = "进程 %d 停不掉（权限不足？）" % pid
        else:
            result["skipped"].append({"pid": pid, "cmdline": (cmdline or "")[:200]})
    return result


def pick_free_port(candidates):
    """从候选里挑第一个空闲端口；全占返回 None。"""
    for port in candidates:
        if not in_use(port):
            return int(port)
    return None


def inspect(port):
    """端口现状摘要，给 status/日志用。"""
    if not in_use(port):
        return {"port": int(port), "in_use": False}
    found = listeners(int(port))
    return {
        "port": int(port),
        "in_use": True,
        "listeners": [
            {"pid": pid, "inference": is_inference(cl), "domain": domain_of(cl),
             "cmdline": (cl or "")[:200]}
            for pid, cl in found
        ],
        "unknown_owner": not found,
    }


def _main(argv):
    if len(argv) < 2 or argv[1] not in ("status", "stop", "free"):
        print("用法: port_manager.py status <port> [<port>...] | stop <port> | free <port> [<port>...]")
        return 2
    action, ports = argv[1], [int(x) for x in argv[2:] if x.isdigit()]
    if action == "status":
        for port in ports:
            print(inspect(port))
    elif action == "stop":
        for port in ports:
            print(stop_port(port))
    elif action == "free":
        for port in ports:
            print("port %d free=%s" % (port, not in_use(port)))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
