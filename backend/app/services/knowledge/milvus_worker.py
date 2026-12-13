"""Milvus Lite worker 子进程（由 milvus_proxy.WorkerClient 拉起，勿手动运行）。

为什么需要它：Milvus Lite 内嵌 gRPC 的 keepalive 缺陷（too_many_pings GOAWAY）
会触发**进程级硬退出**——在后端进程内直连时，一次向量检索就可能杀死整个平台。
把 MilvusClient 关进独立子进程后，最坏情况只是 worker 死掉，父进程检测到
EOF/超时后按降级口径返回，并在退避后自动重新拉起。

协议：stdin/stdout 行式 JSON。
  请求  {"id": n, "op": "...", "args": {...}}
  响应  @@MW@@{"id": n, "ok": true, "result": ...}
        @@MW@@{"id": n, "ok": false, "error": "..."}
  就绪  @@MW@@{"id": 0, "ok": true, "result": "ready"}
stdout 只走协议（os.write 直写 fd 1）；sys.stdout 重定向到 stderr，
pymilvus 的任何打印都不会污染协议通道。
"""
from __future__ import annotations

import json
import os
import sys

MARK = "@@MW@@"
OPS = {"has_collection", "create_collection", "load_collection",
       "upsert", "delete", "search", "ping"}


def _send(payload: dict) -> None:
    os.write(1, (MARK + json.dumps(payload, ensure_ascii=False, default=str) + "\n").encode("utf-8"))


def main() -> None:
    db_path = sys.argv[1]
    sys.stdout = sys.stderr          # 库输出全部走 stderr，stdout 专属协议
    from pymilvus import MilvusClient
    client = MilvusClient(db_path)
    _send({"id": 0, "ok": True, "result": "ready"})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, op, args = req.get("id"), req.get("op"), req.get("args") or {}
        if op == "ping":
            _send({"id": rid, "ok": True, "result": "pong"})
            continue
        if op not in OPS:
            _send({"id": rid, "ok": False, "error": f"op not allowed: {op}"})
            continue
        try:
            res = getattr(client, op)(**args)
            if op == "search":
                # 归一为纯 JSON 结构，避免 pymilvus 返回对象不可序列化
                res = [[{"id": int(h.get("id")), "distance": float(h.get("distance", 0)),
                         "entity": dict(h.get("entity") or {})} for h in group]
                       for group in (res or [])]
            _send({"id": rid, "ok": True, "result": res})
        except Exception as exc:
            # 普通异常不致命：回错误响应，进程继续服务
            _send({"id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
