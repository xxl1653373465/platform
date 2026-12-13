"""假 Milvus worker：与 milvus_worker.py 同协议，内存实现，零 pymilvus 依赖。

额外支持两个测试专用 op：
  crash → os._exit(1) 模拟 gRPC 硬退出（验证父进程崩溃隔离）
  hang  → 长睡不响应（验证调用超时杀进程）
启动时故意向 stdout 写无标记噪声行，验证父协议的过滤能力。
"""
import json
import os
import sys
import time

MARK = "@@MW@@"


def _send(p):
    os.write(1, (MARK + json.dumps(p, ensure_ascii=False) + "\n").encode("utf-8"))


def main():
    os.write(1, b"noise line without marker\n")   # 协议噪声，父进程必须过滤
    cols = set()
    store = {}
    _send({"id": 0, "ok": True, "result": "ready"})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, op, a = req.get("id"), req.get("op"), req.get("args") or {}
        try:
            if op == "ping":
                res = "pong"
            elif op == "crash":
                os._exit(1)
            elif op == "hang":
                time.sleep(3600)
                res = None
            elif op == "has_collection":
                res = a["collection_name"] in cols
            elif op == "create_collection":
                cols.add(a["collection_name"])
                store[a["collection_name"]] = {}
                res = None
            elif op == "load_collection":
                res = None
            elif op == "upsert":
                for row in a["data"]:
                    store[a["collection_name"]][int(row["id"])] = {
                        k: v for k, v in row.items() if k not in ("id", "vector")}
                res = {"upsert_count": len(a["data"])}
            elif op == "delete":
                for i in a["ids"]:
                    store[a["collection_name"]].pop(int(i), None)
                res = {"delete_count": len(a["ids"])}
            elif op == "search":
                rows = store.get(a["collection_name"], {})
                hits = [{"id": i, "distance": 0.9, "entity": ent} for i, ent in rows.items()]
                res = [hits[: a.get("limit", 20)]]
            else:
                _send({"id": rid, "ok": False, "error": f"op not allowed: {op}"})
                continue
            _send({"id": rid, "ok": True, "result": res})
        except Exception as exc:
            _send({"id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
