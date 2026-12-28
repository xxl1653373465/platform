"""多模态知识库离线回归（临时 SQLite + FakeVectorStore，不碰生产库/Milvus）。

验证：
  M1 入库与 SHA-256 去重、删除同步清理向量。
  M2 以图搜图、以文搜图、图文混合检索与 asset_type/vehicle_category 过滤。
  M3 缺陷识别交叉验证：确认一致 / 疑似误报 / 疑似错分 / 新缺陷。
  M4 人工反馈后指标统计：准确率、知识库共识准确率、精确率/召回率/F1、混淆矩阵。
  M5 网格生成前多视角模型识别（飞机/导弹/空天飞机）+ 真实 builtin_skills 工作流推荐。
  M6 冷启动无历史几何图时退回 Zero-Shot 文本原型识别。

运行：
  E:\\气动\\智能平台\\环境\\03-Python运行时\\runtime\\python.exe tests\\multimodal_kb_check.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PASS, FAIL = [], []


def rec(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="mmkb_check_"))
    try:
        from app.core import config, db
        from app.services.knowledge import multimodal as mm
        from app.services.knowledge.fake_vector_store import use_fake_vector_store

        # 重定向到临时目录，绝不碰生产 platform.db / data/knowledge/multimodal
        db_path = tmp / "test.db"
        img_dir = tmp / "mm_images"
        config.DB_PATH = db_path
        db.DB_PATH = db_path
        db._conn = None
        mm.MM_IMAGE_DIR = img_dir
        db.init_db()

        with use_fake_vector_store():
            st = mm.status()
            rec("M0: status 返回可用", st["embedding"]["available"] is True and st["vector"]["available"] is True)
            rec("M0: pymilvus 零导入", "pymilvus" not in sys.modules)

            # ---- M1 入库与去重 ----
            r1 = mm.ingest_image(b"aircraft jet wing iso view 1", filename="ac_iso.png",
                                 asset_type="model_geometry", vehicle_category="aircraft",
                                 view_angle="iso", title="固定翼飞机等轴测")
            r2 = mm.ingest_image(b"aircraft jet wing iso view 1", filename="ac_dup.png",
                                 asset_type="model_geometry", vehicle_category="aircraft",
                                 view_angle="iso", title="重复图片")
            rec("M1: 去重生效", r1["deduplicated"] is False and r2["deduplicated"] is True
                and r1["item"]["item_id"] == r2["item"]["item_id"])

            mm.ingest_image(b"missile slender fin iso view 1", filename="ms_iso.png",
                            asset_type="model_geometry", vehicle_category="missile",
                            view_angle="iso", title="细长体导弹等轴测")
            mm.ingest_image(b"spaceplane hypersonic delta wing orbiter", filename="sp_iso.png",
                            asset_type="model_geometry", vehicle_category="spaceplane",
                            view_angle="iso", title="空天飞机升力体")

            # 缺陷与正常样本
            mm.ingest_image(b"aircraft wing hole gap crack 1", filename="hole1.png",
                            asset_type="defect", vehicle_category="aircraft",
                            defect_type="hole", title="机翼破面孔洞")
            mm.ingest_image(b"aircraft flap hole opening 2", filename="hole2.png",
                            asset_type="defect", vehicle_category="aircraft",
                            defect_type="hole", title="襟翼孔洞")
            mm.ingest_image(b"aircraft overlap self_intersection 1", filename="ov1.png",
                            asset_type="defect", vehicle_category="aircraft",
                            defect_type="overlap", title="整流罩重叠")
            mm.ingest_image(b"aircraft overlap self_intersection 2", filename="ov2.png",
                            asset_type="defect", vehicle_category="aircraft",
                            defect_type="overlap", title="翼身搭接重叠")
            mm.ingest_image(b"aircraft clean normal valid mesh ok 1", filename="ok1.png",
                            asset_type="normal", vehicle_category="aircraft",
                            defect_type="normal", title="正常表面网格")
            mm.ingest_image(b"aircraft good clean normal mesh 2", filename="ok2.png",
                            asset_type="normal", vehicle_category="aircraft",
                            defect_type="normal", title="合格表面")

            tmp_item = mm.ingest_image(b"temporary delete me", filename="tmp.png",
                                       asset_type="defect", defect_type="leak", title="待删除")
            del_res = mm.delete_image(tmp_item["item"]["item_id"])
            rec("M1: 删除同步清理", del_res["deleted"] is True and del_res["vector_deleted"] is True)

            # ---- M2 图文检索 ----
            img_hits = mm.search_by_image(b"missile slender fin query", top_k=1,
                                          filters={"asset_type": "model_geometry"})
            rec("M2: 以图搜图命中导弹",
                bool(img_hits["hits"]) and img_hits["hits"][0]["item"]["vehicle_category"] == "missile",
                str(img_hits))

            txt_hits = mm.search_by_text("aircraft hole 破面 孔洞", top_k=2,
                                         filters={"asset_type": "defect"})
            rec("M2: 以文搜图命中孔洞",
                bool(txt_hits["hits"]) and txt_hits["hits"][0]["item"]["defect_type"] == "hole",
                str(txt_hits))

            hyb_hits = mm.hybrid_search(b"aircraft wing query", "overlap 自相交 重叠",
                                        top_k=2, filters={"asset_type": "defect"})
            rec("M2: 混合检索命中重叠",
                bool(hyb_hits["hits"]) and hyb_hits["hits"][0]["item"]["defect_type"] == "overlap",
                str(hyb_hits))

            # ---- M3 缺陷交叉验证 ----
            v_ok = mm.verify_defect(b"aircraft wing hole crack test",
                                    predicted_label="hole", detector_confidence=0.90,
                                    vehicle_category="aircraft")
            rec("M3: 一致确认", v_ok["status"] == "confirmed" and v_ok["is_consistent"] is True, str(v_ok))

            v_fp = mm.verify_defect(b"aircraft clean normal mesh ok",
                                    predicted_label="hole", detector_confidence=0.72,
                                    vehicle_category="aircraft")
            rec("M3: 疑似误报", v_fp["status"] == "suspected_false_positive" and v_fp["needs_human_review"] is True,
                str(v_fp))

            v_mis = mm.verify_defect(b"aircraft overlap self_intersection test",
                                     predicted_label="hole", detector_confidence=0.80,
                                     vehicle_category="aircraft")
            rec("M3: 疑似错分", v_mis["status"] == "suspected_misclassification"
                and v_mis["kb_consensus_label"] == "overlap", str(v_mis))

            v_new = mm.verify_defect(b"\x01\x02\x03\xff\xee\xdd\xcc\xbb\xaa\x99",
                                     predicted_label="hole", detector_confidence=0.60,
                                     vehicle_category="aircraft")
            rec("M3: 新缺陷识别", v_new["status"] == "novel_defect" and v_new["needs_human_review"] is True,
                str(v_new))

            # ---- M4 人工反馈与指标 ----
            rec("M4: 提交真实标签1", mm.submit_verification_feedback(v_ok["record_id"], "hole") is True)
            rec("M4: 提交真实标签2", mm.submit_verification_feedback(v_fp["record_id"], "normal") is True)
            metrics = mm.verification_metrics()
            rec("M4: 统计准确", metrics["total_verifications"] == 4
                and metrics["labeled_count"] == 2
                and metrics["detector_accuracy"] == 0.5
                and metrics["kb_consensus_accuracy"] == 1.0, str(metrics))

            # ---- M5 网格生成前多视角模型识别 ----
            c_sp = mm.classify_model([
                b"gridstar spaceplane delta wing iso",
                b"gridstar hypersonic lifting body side",
            ])
            rec("M5: 识别空天飞机+推荐工作流",
                c_sp["predicted_category"] == "spaceplane"
                and c_sp["recommended_skill"] == "aerospace-plane-cfd-meshing-workflow"
                and c_sp["num_views"] == 2, str(c_sp))

        # ---- M6 冷启动 Zero-Shot ----
        with use_fake_vector_store():
            c_zs = mm.classify_model([b"gridstar slender missile fin"])
            rec("M6: 冷启动 Zero-Shot 识别导弹",
                c_zs["predicted_category"] == "missile"
                and c_zs["mode"] == "zero_shot_only"
                and c_zs["recommended_skill"] == "missile-cfd-meshing-workflow", str(c_zs))

    finally:
        try:
            from app.core import db
            if db._conn is not None:
                db._conn.close()
                db._conn = None
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n合计 {len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)
    print("多模态知识库离线回归全部通过！")


if __name__ == "__main__":
    main()
