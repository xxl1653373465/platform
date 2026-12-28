# -*- coding: utf-8 -*-
"""重启平台后端（8010）。

为什么要单独写脚本：
  按 cmdline 含 'uvicorn' 匹配进程会误杀自己的 bash 父进程（cmdline 里也含这个字符串），
  必须按「监听 8010 的 python.exe」精确定位。这是本项目踩过的坑，固定下来避免重复。
"""
import os
import subprocess
import sys
import time

import psutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, "runtime", "python", "python.exe")
if not os.path.exists(PY):
    PY = sys.executable


def kill_8010():
    killed = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if (p.info["name"] or "").lower() not in ("python.exe", "pythonw.exe"):
                continue
            for c in p.connections(kind="tcp"):
                if c.laddr and c.laddr.port == 8010 and c.status == "LISTEN":
                    p.kill()
                    killed.append(p.info["pid"])
                    break
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return killed


def main():
    print("killed:", kill_8010())
    time.sleep(1.5)
    log_dir = os.path.join(ROOT, "data", "logs")
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "backend_v321.log"), "ab") as log:
        proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8010"],
            cwd=os.path.join(ROOT, "backend"), stdout=log, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    print("started pid:", proc.pid)
    import httpx
    for i in range(40):
        time.sleep(0.5)
        try:
            r = httpx.Client(trust_env=False).get("http://127.0.0.1:8010/api/v1/services", timeout=2)
            if r.status_code == 200:
                print("ready after", (i + 1) * 0.5, "s")
                return 0
        except Exception:
            pass
    print("NOT READY")
    return 1


if __name__ == "__main__":
    sys.exit(main())
