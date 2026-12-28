"""全平台深度审计修复项离线回归测试（严格隔离临时 SQLite + FakeVectorStore，绝不触碰生产库）。

覆盖本次审计修复的核心缺陷：
1. Milvus collection 名称合法性清洗（含连字符/斜杠/前缀冲突隔离）+ 批量 upsert_many
2. 多模态知识库：CaptureGridStarWindow JSON 字符串适配、配置中心 mm_embedding 接入、分库去重与磁盘文件引用计数保护
3. 知识库与审批联动：种子逗号标签 demote 不报 500、降级批准彻底回收 chunk/FTS/向量、审批入库自动建向量与 FTS 索引、UTF-16 文本入库、删库级联清理多模态样本与图谱 refs
4. 检索与门控：y+/Ma6 短符号切词、多库联查不被首库 fts_only 劫持、场景门控自动纳入通用规范库
5. 分面与分类：自动短码删后不碰撞（CODE_EXISTS 修复）、multi=0 单选维度增量打标不违反单选约束
6. 图谱：schema_version 真实传播（不再硬编码 1）
7. 智能体与记忆：子智能体写审批回调透传与顶层事件提升（防借 call_agent 绕过写审批）、propose_memory 参数型闭环发布、会话记忆决策仅扫用户原文
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

_TMP_DIR = tempfile.TemporaryDirectory(prefix="cfd_audit_reg_")
_TMP_PATH = Path(_TMP_DIR.name)
os.environ["CFD_DATA_DIR"] = str(_TMP_PATH / "data")
os.environ["MESH_SANDBOX"] = "1"

import app.core.config as cfg  # noqa: E402
import app.core.db as db_mod  # noqa: E402

cfg.DATA_DIR = _TMP_PATH / "data"
cfg.DB_PATH = cfg.DATA_DIR / "platform_test.db"
db_mod.DB_PATH = cfg.DB_PATH

from app.core.db import init_db, one, query  # noqa: E402
from app.repo import llm_repo  # noqa: E402
from app.services import approvals, chat_memory, graph, llm_config, memory_recall, taxonomy  # noqa: E402
from app.services.agent import loop as agent_loop, loop_builtin, reflection, session as sess_mod, tool_exec  # noqa: E402
from app.services.knowledge import facets, gate, ingest, mm_embed, multimodal, retrieve, vector_store  # noqa: E402
from app.services.knowledge.fake_vector_store import use_fake_vector_store  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def _make_png(color=(40, 120, 200)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=color).save(buf, format="PNG")
    return buf.getvalue()


async def _test_subagent_approval_propagation() -> None:
    print("\n[7] 子智能体写操作审批透传（防绕过 HITL）")
    from app.services import agent_registry

    sub_agent = agent_registry.get_agent("ag-missile") or {
        "agent_id": "ag-test-sub",
        "name": "测试子智能体",
        "enabled": 1,
        "is_dispatcher": 0,
        "tools_mode": "all",
        "skills_mode": "all",
        "knowledge_mode": "all",
    }
    seen_approvals: list[tuple[str, str]] = []

    async def fake_approval_cb(call_id: str, tool_name: str, args: dict) -> dict:
        seen_approvals.append((call_id, tool_name))
        return {"approved": False, "args": args}

    scripts = [
        # 父调度智能体第 1 轮：委派子智能体
        [
            {"type": "tool_call", "id": "ac-1", "name": "call_agent",
             "args": {"agent_id": sub_agent["agent_id"], "task": "执行写工具测试"}, "truncated_args": False},
            {"type": "done", "stop_reason": "tool_calls"},
        ],
        # 子智能体第 1 轮：尝试调用破坏性/写工具 DeleteAllMesh
        [
            {"type": "tool_call", "id": "tc-write-1", "name": "DeleteAllMesh",
             "args": {"confirm": True}, "truncated_args": False},
            {"type": "done", "stop_reason": "tool_calls"},
        ],
        # 子智能体第 2 轮：收到拒绝后收尾
        [
            {"type": "text_chunk", "delta": "用户拒绝了写操作，已停止删除。"},
            {"type": "done", "stop_reason": "stop"},
        ],
        # 父调度智能体第 2 轮：汇总
        [
            {"type": "text_chunk", "delta": "子任务已按用户审批结果安全中止。"},
            {"type": "done", "stop_reason": "stop"},
        ],
    ]
    idx = 0

    async def fake_stream_chat(messages, tools=None, system_prompt="", **kw):
        nonlocal idx
        cur = scripts[min(idx, len(scripts) - 1)]
        idx += 1
        for ev in cur:
            yield ev

    orig_stream = agent_loop.stream_chat
    orig_get = agent_registry.get_agent
    agent_loop.stream_chat = fake_stream_chat
    agent_registry.get_agent = lambda aid: sub_agent if aid == sub_agent["agent_id"] else orig_get(aid)
    try:
        sess = sess_mod.AgentSession.load_or_create("audit-sub-approval-sid", "测试审批透传")
        refl = reflection.ReflectionLoop(enabled=True, max_rounds=2, auto_correct=True)
        # sandbox=False 以触发真实写审批守卫（审批回调拒绝后不会真实发起网络请求）
        exec_ = tool_exec.ToolExecutor(refl, parallel_enabled=True, session_id=sess.id, sandbox=False)
        top_events = []
        async for ev in agent_loop.run_agent_loop(
            "请委派子智能体清理网格",
            sess,
            exec_,
            refl,
            model="fake",
            base_url="http://127.0.0.1:9",
            api_key="x",
            allow_dispatch=True,
            approval_callback=fake_approval_cb,
            require_write_approval=True,
            run_id="run-audit-1",
        ):
            top_events.append(ev)
    finally:
        agent_loop.stream_chat = orig_stream
        agent_registry.get_agent = orig_get

    check("子智能体写工具触发父级 approval_callback", len(seen_approvals) == 1 and seen_approvals[0][1] == "DeleteAllMesh", str(seen_approvals))
    check("顶层事件流收到提升后的 tool_approval_required",
          any(e.get("type") == "tool_approval_required" and e.get("sub_call_id") == "ac-1" for e in top_events))


def main() -> int:
    init_db()
    from app.services import agent_registry as _ag_reg
    from app.services.knowledge import lib_seed as _lib_seed
    facets.ensure_seed()
    taxonomy.migrate_legacy()
    _lib_seed.ensure_proto_libraries()
    _ag_reg.ensure_seed()
    multimodal.MM_IMAGE_DIR = cfg.DATA_DIR / "knowledge" / "multimodal"

    with use_fake_vector_store():
        print("=" * 64)
        print("全平台深度审计修复项回归测试")
        print("=" * 64)

        # 1. Milvus collection 名称规范与批量写入
        print("\n[1] 向量集合命名规范与批量写入")
        col_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
        c_default = vector_store._collection_for(None, 512)
        c_hyphen = vector_store._collection_for("lm-qwen3-embed-0.6b/v1", 1024)
        c_p1 = vector_store._collection_for("lm-custom-embed-model-alpha", 1024)
        c_p2 = vector_store._collection_for("lm-custom-embed-model-beta", 1024)
        mm_default = vector_store._mm_collection_for(None, 128)
        mm_custom = vector_store._mm_collection_for("mm-jina-clip-v2.0", 768)
        check("默认文本集合保持向后兼容", c_default == cfg.COLLECTION, c_default)
        check("带连字符/斜杠的文本集合名合法", bool(col_re.match(c_hyphen)), c_hyphen)
        check("长前缀相同 model_id 派生集合不碰撞", c_p1 != c_p2, f"{c_p1} vs {c_p2}")
        check("默认多模态集合名无连字符且合法", bool(col_re.match(mm_default)), mm_default)
        check("自定义多模态集合名合法", bool(col_re.match(mm_custom)), mm_custom)
        n_up = vector_store.upsert_many([
            {"chunk_id": 90001, "library_id": "lib-mesh", "tags": ["y+"], "text": "边界层目标 y+ 取 1.0"},
            {"chunk_id": 90002, "library_id": "lib-mesh", "tags": ["Ma6"], "text": "高超声速 Ma6 弹身水密公差"},
        ])
        check("upsert_many 批量写入返回成功条数", n_up == 2, str(n_up))

        # 2. 多模态截图对接、配置中心联动与引用计数
        print("\n[2] 多模态截图协议、配置中心与磁盘引用计数")
        png_bytes = _make_png()
        fake_sa = types.ModuleType("gridstar_mcp.tools.screen_automation")
        fake_sa.__dict__["_capture_gridstar"] = lambda window_title="", activate=True, clean=True: json.dumps(
            {"status": "success", "result": {"image": base64.b64encode(png_bytes).decode("ascii"), "width": 24, "height": 24}}
        )
        sys.modules["gridstar_mcp.tools.screen_automation"] = fake_sa
        cap = multimodal.capture_gridstar_screenshot()
        check("_capture_gridstar JSON 字符串返回解析成功", cap.get("ok") is True and cap.get("bytes") == png_bytes, str(cap))

        pid = llm_config.save_provider({"name": "测试多模态网关", "base_url": "http://127.0.0.1:18080/v1", "api": "openai-chat"})
        mm_mid = llm_config.save_model({"provider_id": pid, "api_model": "Qwen3-VL-Embedding-2B", "label": "Qwen3-VL", "kind": "mm_embedding", "dimension": 256, "is_default": True})
        check("配置中心支持保存 mm_embedding 模型并解析默认", mm_embed.active_model_id() == mm_mid and mm_embed.dimension(mm_mid) == 256)
        # 停用远程假网关模型以恢复本地离线特征供后续测试
        llm_repo.update_model(mm_mid, pid, "Qwen3-VL-Embedding-2B", "Qwen3-VL", "mm_embedding", 256, 0, 0)
        check("停用远程 mm_embedding 后自动回退 local-visual-hash", mm_embed.active_model_id() == mm_embed.LOCAL_VISUAL_HASH)

        r_lib1 = multimodal.ingest_image(png_bytes, filename="wing_hole.png", library_id="lib-a", asset_type="defect", defect_type="hole", title="机翼孔洞A")
        r_lib2 = multimodal.ingest_image(png_bytes, filename="wing_hole.png", library_id="lib-b", asset_type="defect", defect_type="hole", title="机翼孔洞B")
        check("多模态样本按 (library_id, content_hash) 作用域去重", not r_lib1["deduplicated"] and not r_lib2["deduplicated"])
        shared_path = Path(r_lib1["item"]["image_path"])
        multimodal.delete_image(r_lib1["item"]["item_id"])
        check("跨库共享磁盘图片在仍有引用时不被误删", shared_path.exists())
        multimodal.delete_image(r_lib2["item"]["item_id"])
        check("引用归零后磁盘图片正常回收", not shared_path.exists())

        # 3. 审批、降级、UTF-16 入库与级联清理
        print("\n[3] 种子条目降级、审批建索引、UTF-16 入库与级联清理")
        seeded = one("SELECT entry_id FROM knowledge_entry WHERE tags LIKE '%,%' LIMIT 1")
        if seeded:
            dm = approvals.demote(seeded["entry_id"], force=True, by="陈工")
            check("逗号分隔标签种子条目 demote 不再抛 JSONDecodeError", dm.get("status") == "pending")

        ap = approvals.create_pending("knowledge", title="空天飞机热防护层网格首层高度规范",
                                      summary="高超声速热流计算要求壁面 y+ <= 0.8，首层高度 1e-6 m",
                                      tags=["y+", "空天飞机"], target="lib-mesh", submitter="王工")
        ap_res = approvals.approve(ap["uid"], "陈工")
        ap_eid = ap_res["entry_id"]
        vhits = retrieve.hybrid("空天飞机 y+ 首层高度", ["lib-mesh"], top_k=5)
        check("审批通过的知识条目自动写入分块与向量索引并可检索命中",
              any("1e-6" in it.get("text", "") for it in vhits["items"]), str(vhits["items"][:1]))

        dm2 = approvals.demote(ap_eid, force=True, by="陈工")
        approvals.approve(dm2["uid"], "陈工")
        leftover = query("SELECT chunk_id FROM kb_chunk WHERE file_id=?", (f"ef-{ap_eid}",))
        check("知识降级批准后同步彻底清理关联 chunk/FTS/向量", len(leftover) == 0 and one("SELECT 1 FROM knowledge_entry WHERE entry_id=?", (ap_eid,)) is None)

        utf16_bytes = "导弹水密处理自由边公差需要逐步放大并校验 ImportCADFile 与 DealWatertight。".encode("utf-16")
        ing = ingest.ingest_file("lib-mesh", "utf16_guide.txt", utf16_bytes, "全平台", 512)
        check("UTF-16 BOM 文本文件正常解析并批量入库", ing["chunks"] >= 1 and ing["vectors"] >= 1)

        # 4. 检索切词、多库策略与门控通用库覆盖
        print("\n[4] 检索短符号切词与门控通用库联查")
        toks = retrieve._terms("边界层 y+ 与 k-ε 湍流模型怎么取")
        check("短工程符号 y+ 与 k-ε 被完整保留", "y+" in toks and "k-ε" in toks, str(toks))
        sc_libs = gate._scope_by_scene({"domain": "导弹", "stage": "水密", "part": ""}) or []
        gen_libs = [r["library_id"] for r in query("SELECT library_id FROM knowledge_library WHERE domain IN ('通用','general')")]
        check("导弹场景门控同时包含通用规范知识库", all(gl in sc_libs for gl in gen_libs), f"scope={sc_libs}, gen={gen_libs}")

        # 5. 分类短码防碰撞与单选维度约束
        print("\n[5] 分面短码防碰撞与单选维度约束")
        sf = facets.create_facet("密级测试", multi=False)["facet_id"]
        t1 = facets.create_tag(sf, "内部")
        t2 = facets.create_tag(sf, "秘密")
        facets.delete_tag(t1["tag_id"])
        t3 = facets.create_tag(sf, "机密")
        check("删除中间章节后新建自动短码不报 CODE_EXISTS", t3.get("ok") is True and t3.get("tag_id") != t2.get("tag_id"), str(t3))
        taxonomy.add_tags("kb_entry", ing["entry_id"], [t2["tag_id"]], origin="manual")
        taxonomy.add_tags("kb_entry", ing["entry_id"], [t3["tag_id"]], origin="auto")
        cur_sf_tags = [t["tag_id"] for t in taxonomy.tags_of("kb_entry", ing["entry_id"]) if t["facet_id"] == sf]
        check("multi=0 单选维度增量 add_tags 自动替换旧标签", cur_sf_tags == [t3["tag_id"]], str(cur_sf_tags))

        # 6. 图谱 schema_version 传播与条目删除剥离 refs
        print("\n[6] 图谱 schema_version 传播与条目级联解绑")
        graph.extract("doc-sv3", "水密约束自由边为0并通过 DealWatertight 处理", entry_id=ing["entry_id"], schema_version=3)
        n_row = one("SELECT schema_version, refs FROM graph_node_cache WHERE label='水密'")
        e_row = one("SELECT schema_version FROM graph_edge_cache WHERE doc_id='doc-sv3' LIMIT 1")
        check("图谱节点与边均真实落库 schema_version=3",
              (n_row or {}).get("schema_version") == 3 and (e_row or {}).get("schema_version") == 3,
              f"node={n_row}, edge={e_row}")
        ingest.purge_entry(ing["entry_id"])
        n_after = one("SELECT refs FROM graph_node_cache WHERE label='水密'")
        check("删除条目后图谱节点 refs 自动剥离已删 entry_id",
              ing["entry_id"] not in json.loads((n_after or {}).get("refs") or "[]"))

        # 7. 子智能体写审批透传 + propose_memory 参数闭环 + 会话记忆决策提取边界
        asyncio.run(_test_subagent_approval_propagation())

        print("\n[8] 智能体 propose_memory 参数闭环与会话记忆提取")
        s_mem = sess_mod.AgentSession.load_or_create("audit-mem-sid", "记忆测试")
        ev_pm = loop_builtin._handle_internal(
            {"name": "propose_memory", "args": {"kind": "param", "key": "导弹首层高度", "value": "2.5e-6", "evidence": "ExamineBlock 验收通过", "domain": "导弹"}},
            s_mem,
        )
        pend_ap = one("SELECT uid, type, target FROM approval_item WHERE title LIKE '%导弹首层高度%' AND status='pending'")
        check("propose_memory(param) 创建真实待审参数及关联 approval_item",
              ev_pm is not None and pend_ap is not None and pend_ap["type"] == "param" and pend_ap["target"].startswith("mp-"),
              str(pend_ap))
        if pend_ap:
            approvals.approve(pend_ap["uid"], "陈工")
            recalled = memory_recall.recall("导弹首层高度", domain="导弹", kind="param", published_only=True)
            check("批准后参数记忆以 published 状态被 recall_memory 精准召回",
                  any(p["key"] == "导弹首层高度" and p["value"] == "2.5e-6" for p in recalled["param"]),
                  str(recalled["param"]))

        from app.repo import chat_repo
        chat_repo.insert_session("audit-cm-sid", "会话记忆测试", "OrchestratorAgent", "", "王工")
        added_mems = chat_memory.extract_and_store(
            "audit-cm-sid",
            "网格目标尺寸是多少？",
            "建议目标尺寸 12.5，注意不要使用过大的公差以免破面。",
        )
        check("会话记忆提取助手回复中的数值参数，且不把助手解释里的『不要…』误判为用户决策",
              any(m["kind"] == "param" for m in added_mems) and not any(m["kind"] == "decision" for m in added_mems),
              str(added_mems))

        # 9. 智能体内置多模态工具调用验证
        mm_item = multimodal.ingest_image(png_bytes, filename="missile_slender_fin.png", asset_type="model_geometry",
                                          vehicle_category="missile", title="导弹细长体带尾翼数模")
        ev_cls = loop_builtin._handle_internal(
            {"name": "classify_gridstar_model", "args": {"item_id": mm_item["item"]["item_id"], "hint_text": "missile slender fin"}},
            s_mem,
        )
        check("内置工具 classify_gridstar_model 成功识别导弹并推荐导弹工作流 Skill",
              ev_cls is not None and "missile-cfd-meshing-workflow" in (ev_cls.get("message") or ""),
              str(ev_cls))

    print("\n" + "=" * 64)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        try:
            if db_mod._conn is not None:
                db_mod._conn.close()
                db_mod._conn = None
            _TMP_DIR.cleanup()
        except Exception:
            pass
    sys.exit(rc)
