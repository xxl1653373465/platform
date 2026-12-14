from __future__ import annotations
import os, socket, subprocess, threading, time
from pathlib import Path
from ..core.config import GRIDSTAR_MCP_DIR, ENV_DIR, DATA_DIR
from ..core.db import now
from ..core import events
from ..core.errors import err
from ..repo import tool_repo
from . import runtime_cfg

_procs: dict[str, subprocess.Popen] = {}
_svc_lock = threading.RLock()
PY = ENV_DIR / "03-Python运行时" / "runtime" / "python.exe"


_port_cache: dict[tuple[str, int], tuple[float, bool]] = {}


def _clear_port_cache(*ports: int) -> None:
    if not ports:
        _port_cache.clear()
        return
    for k in list(_port_cache.keys()):
        if k[1] in ports:
            _port_cache.pop(k, None)


def _kill_port(port: int) -> None:
    """终止监听指定端口的进程；用于 GridStar 重启时同步重启 FastMCP，避免旧 MCP 持有旧窗口句柄。"""
    try:
        import psutil
        pids = set()
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == int(port) and c.status == psutil.CONN_LISTEN and c.pid:
                pids.add(c.pid)
        for pid in pids:
            try:
                psutil.Process(pid).terminate()
            except Exception:
                pass
    except Exception:
        pass


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    key = (host, int(port))
    hit = _port_cache.get(key)
    if hit and time.time() - hit[0] < 2.0:
        return hit[1]
    # 先查 LISTEN 表：GridStar 忙时 accept 队列可能暂时不响应，connect 会误判为不可达。
    ok = False
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == int(port) and c.status == psutil.CONN_LISTEN:
                ok = True
                break
    except Exception:
        ok = False
    if not ok:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            ok = s.connect_ex((host, int(port))) == 0
    _port_cache[key] = (time.time(), ok)
    return ok


def _set(service_id: str, **fields):
    tool_repo.update_local_service(service_id, fields)
    s = tool_repo.get_service(service_id)
    assert s is not None  # 刚更新的服务行必存在
    events.publish("service.status_changed", {"service_id": service_id, "status": s["status"],
                                              "error": s.get("error"), "pid": s.get("pid")}, producer="ServiceManager")
    return s


def sync_status() -> None:
    if port_open(runtime_cfg.http_port()):
        if (tool_repo.get_service("gridstar") or {}).get("status") != "connected":
            tool_repo.mark_gridstar_connected()
            events.publish("service.status_changed", {"service_id": "gridstar", "status": "connected"}, producer="ServiceManager")


def list_services() -> list[dict]:
    rows = tool_repo.list_local_services()
    out = []
    hp, mp = runtime_cfg.http_port(), runtime_cfg.mcp_port()
    for s in rows:
        d = dict(s)
        if d["service_id"] == "gridstar":
            if port_open(hp):
                d["reachable"] = True
                if d["status"] != "connected":
                    d["status"] = "connected"
                    d["error"] = ""
                    try:
                        tool_repo.mark_gridstar_connected()
                    except Exception:
                        pass
            else:
                d["reachable"] = False
                if d["status"] == "connected":
                    d["status"] = "error"
                    d["error"] = f"{hp} 端口不可达"
            d["mcp_reachable"] = port_open(mp)
        d["integrated"] = bool(d["integrated"])
        out.append(d)
    return out


def start(service_id: str) -> dict:
    with _svc_lock:
        s = tool_repo.get_service(service_id)
        if not s:
            raise err("NOT_FOUND", "服务不存在")
        if not s["integrated"]:
            raise err("SERVICE_NOT_IMPLEMENTED", "该服务为预留位，尚未接入")
        hp, mp = runtime_cfg.http_port(), runtime_cfg.mcp_port()
        if port_open(hp):
            _ensure_mcp()
            _set(service_id, status="connected", last_check_at=now(), error="", pid=str(_gridstar_pid() or ""))
            return {"id": service_id, "status": "connected"}
        # 重启 GridStar 时同时重启 FastMCP：旧 MCP 进程会持有旧 GridStar 窗口/COM 句柄，
        # 导致 ImportCADFile 等工具 ConnectionReset。
        _kill_port(mp)
        _clear_port_cache(hp, mp)
        _procs.pop("mcp", None)
        _set(service_id, status="starting", started_at=now(), error="")
        try:
            exe = runtime_cfg.get("gridstar_exe")
            if not Path(exe).exists():
                raise FileNotFoundError(exe)
            p = subprocess.Popen([exe], cwd=str(Path(exe).parent), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=0x08000000)
            _procs["gridstar"] = p
        except Exception as exc:
            _set(service_id, status="error", error=f"GridStar 启动失败：{exc}")
            raise err("SERVICE_UNAVAILABLE", f"GridStar 启动失败：{exc}") from exc
        for _ in range(30):
            time.sleep(1)
            _clear_port_cache(hp)
            if port_open(hp):
                _ensure_mcp()
                _set(service_id, status="connected", last_check_at=now(), pid=str(_gridstar_pid() or ""))
                return {"id": service_id, "status": "connected"}
        _set(service_id, status="error", error=f"启动超时：{hp} 不可达")
        raise err("SERVICE_UNAVAILABLE", "GridStar 启动超时")


def _gridstar_pid():
    try:
        image = Path(runtime_cfg.get("gridstar_exe")).name or "GridStar.exe"
        out = subprocess.check_output(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
                                      text=True, encoding="gbk", errors="ignore")
        first = out.strip().splitlines()[0] if out.strip() else ""
        return first.split(",")[1].strip('"') if "," in first else None
    except Exception:
        return None


def _ensure_mcp() -> bool:
    mp = runtime_cfg.mcp_port()
    if port_open(mp):
        return True
    try:
        agent_dir = GRIDSTAR_MCP_DIR
        log = DATA_DIR / "logs" / "gridstar_mcp.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        # 把运行时设置传给封装进程：目标后端地址 + 本实例 MCP 端口
        env = {**os.environ, "GRIDSTAR_HTTP_URL": runtime_cfg.http_url(), "MCP_PORT": str(mp)}
        with open(log, "a", encoding="utf-8") as log_f:
            p = subprocess.Popen([str(PY), "server.py"], cwd=str(agent_dir), stdout=log_f,
                                 stderr=subprocess.STDOUT, creationflags=0x08000000, env=env)
        _procs["mcp"] = p
        for _ in range(20):
            time.sleep(0.8)
            _clear_port_cache(mp)
            if port_open(mp):
                return True
    except Exception:
        return False
    return False


def stop(service_id: str) -> dict:
    with _svc_lock:
        s = tool_repo.get_service(service_id)
        if not s:
            raise err("NOT_FOUND", "服务不存在")
        if not s["integrated"]:
            raise err("SERVICE_NOT_IMPLEMENTED", "预留服务不可停止")
        hp, mp = runtime_cfg.http_port(), runtime_cfg.mcp_port()
        for key in ("mcp", "gridstar"):
            p = _procs.pop(key, None)
            if p and p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        try:
            image = Path(runtime_cfg.get("gridstar_exe")).name or "GridStar.exe"
            subprocess.run(["taskkill", "/IM", image, "/F"], capture_output=True, timeout=10)
        except Exception:
            pass
        _kill_port(mp)
        _procs.pop("mcp", None)
        # 停服后立即清端口缓存，防止紧接着 restart(1.2s < 2.0s TTL) 命中旧缓存误判已运行
        _clear_port_cache(hp, mp)
        _set(service_id, status="stopped", pid="", uptime="", last_check_at=now(), error="")
        return {"id": service_id, "status": "stopped"}


def restart(service_id: str) -> dict:
    """重启 = 先停后启（与原型 07 页 data-svc-restart 同口径）。

    为什么放服务端而不是前端连发两个请求：GridStar 停止后端口释放有延迟，
    前端两次 fetch 的间隔不可控，端口还没放开就 start 会被 port_open 误判为「已连接」。
    这里串行执行并留一小段等待，保证重启语义真实。
    """
    with _svc_lock:
        s = tool_repo.get_service(service_id)
        if not s:
            raise err("NOT_FOUND", "服务不存在")
        if not s["integrated"]:
            raise err("SERVICE_NOT_IMPLEMENTED", "该服务为预留位，尚未接入")
        stop(service_id)
        time.sleep(1.2)          # 等端口真正释放
        _clear_port_cache(runtime_cfg.http_port(), runtime_cfg.mcp_port())
        return start(service_id)


def health(service_id: str) -> dict:
    s = tool_repo.get_service(service_id)
    if not s:
        raise err("NOT_FOUND", "服务不存在")
    if not s["integrated"]:
        return {"status": "not_implemented", "latency_ms": None, "version": s.get("version")}
    t0 = time.time()
    ok = port_open(runtime_cfg.http_port())
    return {"status": "connected" if ok else "error", "latency_ms": int((time.time() - t0) * 1000),
            "version": s.get("version"), "mcp": port_open(runtime_cfg.mcp_port())}
