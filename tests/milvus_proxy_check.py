"""Milvus 子进程隔离离线回归（假 worker，零 pymilvus/onnx/Milvus 依赖）。

验证：
  P1 协议往返：建集合/upsert/search/delete + stdout 噪声过滤。
  P2 崩溃隔离：worker 硬退出只抛错，父进程存活，可重新拉起。
  P3 调用超时：hang 请求超时后 worker 被杀，不阻塞后续。
  P4 vector_store 全链路：_ensure 走 worker；崩溃后退避重拉自动恢复。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\milvus_proxy_check.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.knowledge.milvus_proxy import WorkerClient   # noqa: E402

FAKE = str(ROOT / "tests" / "_fake_milvus_worker.py")
PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def expect_raises(name, fn, exc_types):
    try:
        fn()
        rec(name, False, "未抛错")
    except exc_types:
        rec(name, True)
    except Exception as e:
        rec(name, False, f"异常类型 {type(e).__name__}: {e}")


def main():
    # ---- P1 协议往返 ----
    c = WorkerClient(":memory:", worker_script=FAKE, ready_timeout=30)
    rec("P1: 启动就绪（噪声被过滤）", c.alive())
    rec("P1: 初始无集合", c.has_collection("kb") is False)
    c.create_collection(collection_name="kb", dimension=8, metric_type="COSINE")
    rec("P1: 建集合", c.has_collection("kb") is True)
    c.load_collection("kb")
    c.upsert(collection_name="kb", data=[{"id": 1, "vector": [0.1] * 8,
                                          "library_id": "lib-x", "tags": "[]"}])
    res = c.search(collection_name="kb", data=[[0.1] * 8], limit=5,
                   output_fields=["library_id", "tags"], filter="")
    rec("P1: search 命中", res and res[0][0]["id"] == 1
        and res[0][0]["entity"]["library_id"] == "lib-x")
    c.delete(collection_name="kb", ids=[1])
    res = c.search(collection_name="kb", data=[[0.1] * 8], limit=5,
                   output_fields=["library_id", "tags"], filter="")
    rec("P1: delete 生效", res == [[]])
    expect_raises("P1: 非法 op 拒绝", lambda: c._call("drop_collection"), RuntimeError)
    rec("P1: 业务错误不杀 worker", c.alive())

    # ---- P2 崩溃隔离 ----
    expect_raises("P2: worker 硬退出抛错", lambda: c._call("crash"), RuntimeError)
    rec("P2: alive=False", c.alive() is False)
    rec("P2: 父进程存活", True)   # 能执行到这里即证明
    c2 = WorkerClient(":memory:", worker_script=FAKE, ready_timeout=30)
    rec("P2: 重新拉起可用", c2.alive() and c2._call("ping") == "pong")
    c2.close()

    # ---- P3 调用超时 ----
    c3 = WorkerClient(":memory:", worker_script=FAKE, ready_timeout=30)
    expect_raises("P3: hang 超时", lambda: c3._call("hang", timeout=1.0), TimeoutError)
    rec("P3: 超时后 worker 被杀", c3.alive() is False)

    # ---- P4 vector_store 全链路（假 worker + 假 embed）----
    from app.services.knowledge import vector_store as vs
    os.environ["BS_MILVUS_WORKER"] = FAKE
    real_embed, real_dim = vs.embed, vs.dimension
    vs.embed = lambda t, m=None: [0.1] * 8
    vs.dimension = lambda m=None: 8
    try:
        rec("P4: upsert 走 worker", vs.upsert(101, "lib-x", ["网格"], "边界层加密") is True)
        hits = vs.search("边界层加密")
        rec("P4: search 走 worker", any(h["chunk_id"] == 101 for h in hits))
        rec("P4: 通道是 WorkerClient", type(vs._client).__name__ == "WorkerClient")
        expect_raises("P4: 制造 worker 崩溃", lambda: vs._client._call("crash"), RuntimeError)
        rec("P4: 崩溃后降级不抛", vs.upsert(102, "lib-x", [], "x") is False)
        vs._next_retry = 0.0   # 跳过退避窗口，立即验证重拉
        rec("P4: 自动重拉恢复", vs.upsert(103, "lib-x", [], "恢复验证") is True)
        rec("P4: 重拉后可检索", any(h["chunk_id"] == 103 for h in vs.search("恢复验证")))
    finally:
        vs.embed, vs.dimension = real_embed, real_dim
        os.environ.pop("BS_MILVUS_WORKER", None)
        if vs._client is not None:
            vs._client.close()
        vs._client = None
        vs._ready.clear()
        vs._next_retry = 0.0

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("Milvus 隔离回归全部通过（真实 Milvus/onnx 全程未触碰）")


if __name__ == "__main__":
    main()
