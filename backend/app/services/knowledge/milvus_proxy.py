"""Milvus worker 代理：接口与 MilvusClient 用法对齐，调用全部转发到子进程。

崩溃隔离语义
------------
- worker 硬退出（gRPC GOAWAY 等）→ 读线程收到 EOF → 在途/后续调用立刻抛错，
  **父进程不受影响**；vector_store._ensure 检测到 alive()=False 后退避重拉。
- 调用超时 → 杀掉 worker 并抛 TimeoutError，同样走降级与重拉。
- 普通业务异常 → worker 回 ok=false，代理抛 RuntimeError，worker 继续活着。

测试可用 worker_script 指向假 worker（见 tests/_fake_milvus_worker.py），
无需 pymilvus 即可验证协议/崩溃/超时/重拉全链路。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

MARK = "@@MW@@"


class WorkerClient:
    def __init__(self, db_path: str, worker_script: str | None = None,
                 ready_timeout: float = 120.0, call_timeout: float = 60.0):
        self._call_timeout = call_timeout
        script = worker_script or str(Path(__file__).with_name("milvus_worker.py"))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self._proc = subprocess.Popen(
            [sys.executable, "-u", script, str(db_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            creationflags=flags, text=True, encoding="utf-8", bufsize=1)
        self._q: queue.Queue = queue.Queue()
        self._dead = False
        self._lock = threading.Lock()
        self._id = 0
        threading.Thread(target=self._read_loop, daemon=True).start()
        # 等待就绪（Milvus Lite 首次初始化可能较慢）
        try:
            resp = self._q.get(timeout=ready_timeout)
        except queue.Empty:
            self._kill()
            raise TimeoutError(f"milvus worker 就绪超时（{ready_timeout}s）") from None
        if resp.get("__eof__") or not (resp.get("id") == 0 and resp.get("ok")):
            self._kill()
            raise RuntimeError(f"milvus worker 启动失败: {resp}")

    # ------------------------------------------------------------ 内部

    def _read_loop(self) -> None:
        out = self._proc.stdout
        try:
            assert out is not None  # worker 以 stdout=PIPE 启动
            for line in out:
                if line.startswith(MARK):
                    try:
                        self._q.put(json.loads(line[len(MARK):]))
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self._dead = True
            self._q.put({"__eof__": True})
            if out is not None:
                try:
                    out.close()
                except Exception:
                    pass

    def _kill(self) -> None:
        self._dead = True
        try:
            if self._proc.poll() is None:
                self._proc.kill()
                self._proc.wait(timeout=3.0)
        except Exception:
            pass
        # 仅在调用侧关 stdin；stdout 由 _read_loop 退出时自行关闭，避免跨线程关闭 TextIOWrapper 竞态
        if self._proc.stdin is not None:
            try:
                self._proc.stdin.close()
            except Exception:
                pass

    def _call(self, op: str, timeout: float | None = None, **args):
        with self._lock:
            if self._dead or self._proc.poll() is not None:
                self._dead = True
                raise RuntimeError("milvus worker 已退出")
            self._id += 1
            rid = self._id
            assert self._proc.stdin is not None  # worker 以 stdin=PIPE 启动
            try:
                self._proc.stdin.write(json.dumps({"id": rid, "op": op, "args": args},
                                                  ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._kill()
                raise RuntimeError(f"milvus worker 管道断裂: {exc}") from exc
            deadline = time.monotonic() + (timeout or self._call_timeout)
            while True:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    self._kill()
                    raise TimeoutError(f"milvus worker 调用超时: {op}")
                try:
                    resp = self._q.get(timeout=remain)
                except queue.Empty:
                    self._kill()
                    raise TimeoutError(f"milvus worker 调用超时: {op}") from None
                if resp.get("__eof__"):
                    self._dead = True
                    raise RuntimeError(f"milvus worker 在 {op} 期间退出（崩溃隔离生效）")
                if resp.get("id") != rid:
                    continue        # 丢弃超时请求的迟到响应
                if not resp.get("ok"):
                    raise RuntimeError(resp.get("error", "worker 未知错误"))
                return resp.get("result")

    # ------------------------------------------------------------ 对外（与 MilvusClient 用法对齐）

    def alive(self) -> bool:
        return not self._dead and self._proc.poll() is None

    def close(self) -> None:
        self._kill()

    def has_collection(self, collection_name: str):
        return self._call("has_collection", collection_name=collection_name)

    def create_collection(self, **kw):
        return self._call("create_collection", **kw)

    def load_collection(self, collection_name: str):
        return self._call("load_collection", collection_name=collection_name)

    def upsert(self, **kw):
        return self._call("upsert", **kw)

    def delete(self, **kw):
        return self._call("delete", **kw)

    def search(self, **kw):
        return self._call("search", **kw)
