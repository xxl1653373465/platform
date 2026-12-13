"""向量存储可注入化离线回归（不依赖 Milvus/onnx，不发 HTTP，不碰生产库）。

验证：
  V1 注入后公开函数全部走内存后端，pymilvus 零导入（崩溃源彻底隔离）。
  V2 upsert/search 相关性排序、library 过滤、top_k 截断。
  V3 delete 生效；空 ids 语义与真实实现一致（返回 False）。
  V4 多模型向量空间隔离 + search_multi 跨空间分组口径。
  V5 上下文退出后自动恢复真实通道（_backend=None）。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\vector_store_check.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.knowledge import vector_store as vs            # noqa: E402
from app.services.knowledge.fake_vector_store import (           # noqa: E402
    FakeVectorStore, use_fake_vector_store)

PASS, FAIL = [], []


def rec(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def main():
    with use_fake_vector_store():
        rec("V1: available 走注入后端", vs.available() is True)
        rec("V1: status 标记 fake", vs.status()["db"] == ":memory:")
        rec("V1: pymilvus 零导入", "pymilvus" not in sys.modules)

        vs.upsert(1, "lib-a", ["网格"], "边界层网格加密策略")
        vs.upsert(2, "lib-a", ["湍流"], "湍流模型选择与壁面处理")
        vs.upsert(3, "lib-b", ["网格"], "结构网格拓扑分块")
        hits = vs.search("网格 加密")
        rec("V2: 相关性排序", hits and hits[0]["chunk_id"] == 1,
            f"实际 {[h['chunk_id'] for h in hits]}")
        rec("V2: 命中带 library/tags", hits[0]["library_id"] == "lib-a"
            and "网格" in hits[0]["tags"])
        hits = vs.search("网格", library_ids=["lib-b"])
        rec("V2: library 过滤", [h["chunk_id"] for h in hits] == [3])
        hits = vs.search("网格", top_k=1)
        rec("V2: top_k 截断", len(hits) == 1)

        rec("V3: 空 ids 返回 False", vs.delete([]) is False)
        vs.delete([2])
        rec("V3: delete 生效", all(h["chunk_id"] != 2 for h in vs.search("湍流模型")))

        # 多模型空间隔离：同 chunk_id 不同模型互不串扰
        vs.upsert(1, "lib-remote", ["远程"], "远程模型向量", model_id="lm-abc")
        hits = vs.search("远程模型向量")
        rec("V4: 默认空间不见远程向量", all(h["library_id"] != "lib-remote" for h in hits))
        hits = vs.search("远程模型向量", model_id="lm-abc")
        rec("V4: 远程空间命中", [h["chunk_id"] for h in hits] == [1])
        multi = vs.search_multi("网格 加密", top_k=5,
                                groups={"local-bge": ["lib-a"], "lm-abc": None, "lm-empty": []})
        rec("V4: search_multi 带 embed_model", all("embed_model" in h for h in multi))
        rec("V4: 空库分组被跳过", all(h["embed_model"] != "lm-empty" for h in multi))
        rec("V4: 跨空间均有结果",
            {h["embed_model"] for h in multi} == {"local-bge", "lm-abc"})

    rec("V5: 退出后恢复真实通道", vs._backend is None)
    rec("V5: FakeVectorStore 可独立实例化", isinstance(FakeVectorStore(), FakeVectorStore))

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("向量注入回归全部通过（Milvus/onnx 全程未触碰）")


if __name__ == "__main__":
    main()
