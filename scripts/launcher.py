# -*- coding: utf-8 -*-
"""平台跨机零弹窗启停引导器（纯标准库 + psutil，走 Win32 CreateProcess，彻底规避 ShellExecute 安全中心拦截）。

解决两类 Windows 部署高频故障：
1. Windows 服务器开启 `Attachments\\ScanWithAntiVirus=3` 或内网域策略时，批处理 `start xxx.bat` 走
   `ShellExecuteEx` 会弹出「Windows 安全中心：无法打开这些文件（Internet 安全设置阻止打开…）」；
   本引导器直接通过 `subprocess.Popen`（底层 `CreateProcess`）后台无窗拉起 uvicorn 与浏览器进程，零弹窗。
2. 压缩包经浏览器/聊天软件下载解压后携带 `:Zone.Identifier`（Mark-of-the-Web）流标记，首次运行自动静默清除。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
LOG_DIR = ROOT / "data" / "logs"
LOG_FILE = LOG_DIR / "platform.out.log"
HEALTH_URL = "http://127.0.0.1:8010/api/v1/health"
APP_URL = "http://127.0.0.1:8010/#/index"


def unblock_project_files() -> int:
    """静默移除下载解压产生的 NTFS Zone.Identifier 安全流标记，防止双击脚本被 Windows 拦截。"""
    if os.name != "nt":
        return 0
    cleared = 0
    exts = {".bat", ".cmd", ".ps1", ".exe", ".dll", ".pyd"}
    for folder in (ROOT, ROOT / "scripts", ROOT / "runtime" / "python", ROOT / "runtime" / "neo4j"):
        if not folder.exists():
            continue
        it = folder.iterdir() if folder == ROOT else folder.rglob("*")
        for p in it:
            try:
                if p.is_file() and p.suffix.lower() in exts:
                    ads = f"{p}:Zone.Identifier"
                    if os.path.exists(ads):
                        os.remove(ads)
                        cleared += 1
            except OSError:
                continue
    return cleared


def is_healthy(timeout: float = 2.0) -> bool:
    """绕过系统 HTTP 代理探测本机 8010 健康端点。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def listening_pids(port: int) -> list[int]:
    pids: list[int] = []
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
                if c.pid not in pids:
                    pids.append(c.pid)
    except Exception:
        pass
    return pids


def open_browser_direct(url: str) -> None:
    """优先使用 CreateProcess 直接拉起本机浏览器可执行文件，规避 ShellExecute 的 Internet 安全区拦截。"""
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe",
        ]
        for exe in candidates:
            if exe.is_file():
                try:
                    subprocess.Popen(
                        [str(exe), url],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                    )
                    return
                except OSError:
                    continue
        for name in ("msedge", "chrome"):
            found = shutil.which(name)
            if found:
                try:
                    subprocess.Popen([found, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except OSError:
                    continue
    try:
        webbrowser.open(url)
    except Exception:
        pass


def cmd_start(args: list[str]) -> int:
    no_browser = "--no-browser" in args
    with_neo4j = "--neo4j" in args

    cleared = unblock_project_files()
    if cleared:
        print(f"[INFO] 已自动解除 {cleared} 个下载文件的 Windows 安全锁定标记")

    if with_neo4j:
        neo_ps1 = ROOT / "runtime" / "neo4j" / "gridstar_neo4j.ps1"
        if neo_ps1.is_file():
            print("[INFO] 正在启动内置 Neo4j 知识图谱服务...")
            env = {**os.environ, "GRIDSTAR_NO_BROWSER": "1"}
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(neo_ps1), "start"],
                env=env,
                check=False,
            )

    if is_healthy():
        print(f"[OK] CFD 智能平台已在运行：{APP_URL}")
        if not no_browser:
            open_browser_direct(APP_URL)
        return 0

    busy = listening_pids(8010)
    if busy:
        print(f"[ERROR] 端口 8010 已被进程 PID={busy} 占用且健康检查未通过。")
        print("[ERROR] 请先运行 停止平台.bat 释放端口后再试。")
        return 1

    if not (BACKEND_DIR / "app" / "main.py").is_file():
        print(f"[ERROR] 找不到后端入口文件：{BACKEND_DIR / 'app' / 'main.py'}")
        return 1

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[INFO] 项目目录：{ROOT}")
    print(f"[INFO] 运行环境：{sys.executable}")
    print("[INFO] 正在后台启动 CFD 网格生成智能平台（首次冷启动约需 5~30 秒）...", end="", flush=True)

    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW

    log_fh = open(LOG_FILE, "a", encoding="utf-8")
    log_fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting backend via launcher.py\n")
    log_fh.flush()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8010", "--log-level", "warning"],
        cwd=str(BACKEND_DIR),
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
    )

    for _ in range(90):
        if is_healthy(timeout=1.5):
            print("\n[OK] CFD 智能平台启动成功：" + APP_URL)
            if not no_browser:
                open_browser_direct(APP_URL)
            return 0
        if proc.poll() is not None:
            break
        print(".", end="", flush=True)
        time.sleep(1.0)

    print(f"\n[ERROR] 后端启动失败或超时，请查看日志：{LOG_FILE}")
    try:
        tail = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
        print("\n".join(tail))
    except OSError:
        pass
    return 1


def cmd_stop(args: list[str]) -> int:
    with_neo4j = "--neo4j" in args
    stopped: list[str] = []
    try:
        import psutil
        for pt in (8010, 5656):
            for pid in listening_pids(pt):
                try:
                    psutil.Process(pid).terminate()
                    stopped.append(f"port {pt} (PID {pid})")
                except Exception:
                    pass
        root_low = str(ROOT).lower()
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                nm = (p.info.get("name") or "").lower()
                if nm not in ("python.exe", "pythonw.exe", "milvus.exe"):
                    continue
                cmdline = " ".join(p.info.get("cmdline") or []).lower()
                if "milvus_worker.py" in cmdline and root_low in cmdline:
                    p.terminate()
                    stopped.append(f"milvus_worker (PID {p.info['pid']})")
            except Exception:
                continue
    except Exception as exc:
        print(f"[WARN] 进程清理提示：{exc}")

    if with_neo4j:
        neo_ps1 = ROOT / "runtime" / "neo4j" / "gridstar_neo4j.ps1"
        if neo_ps1.is_file():
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(neo_ps1), "stop"],
                check=False,
            )

    if stopped:
        print("[OK] 已停止服务：" + ", ".join(stopped))
    else:
        print("[OK] 当前没有运行中的平台后端进程。")
    return 0


def main() -> int:
    action = (sys.argv[1] if len(sys.argv) > 1 else "start").lower()
    extra = sys.argv[2:]
    if action == "stop":
        return cmd_stop(extra)
    return cmd_start(extra)


if __name__ == "__main__":
    sys.exit(main())
