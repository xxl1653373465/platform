"""m015：多模态知识库检索、缺陷对比验证与网格生成前模型识别。

新增两张表：
  - kb_image_item：多模态图片/几何视图元数据表（向量写入 Milvus 独立 collection）
  - defect_verify_record：缺陷识别与知识库图文检索交叉验证审计表（支持准确率/混淆矩阵统计）
"""
from __future__ import annotations

VERSION = 15
NAME = "multimodal_kb"


def upgrade(c) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS kb_image_item(
          item_id INTEGER PRIMARY KEY AUTOINCREMENT,
          library_id TEXT NOT NULL DEFAULT '',
          entry_id TEXT NOT NULL DEFAULT '',
          asset_type TEXT NOT NULL DEFAULT 'defect',
          title TEXT NOT NULL DEFAULT '',
          description TEXT NOT NULL DEFAULT '',
          image_path TEXT NOT NULL DEFAULT '',
          content_hash TEXT NOT NULL DEFAULT '',
          vehicle_category TEXT NOT NULL DEFAULT '',
          defect_type TEXT NOT NULL DEFAULT '',
          view_angle TEXT NOT NULL DEFAULT '',
          embed_model TEXT NOT NULL DEFAULT 'local-visual-hash',
          vector_dim INTEGER NOT NULL DEFAULT 128,
          tags_json TEXT NOT NULL DEFAULT '[]',
          metadata_json TEXT NOT NULL DEFAULT '{}',
          source TEXT NOT NULL DEFAULT 'gridstar',
          created_at TEXT NOT NULL DEFAULT '',
          created_by TEXT NOT NULL DEFAULT '')
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_kb_img_asset_type ON kb_image_item(asset_type)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_kb_img_vehicle_cat ON kb_image_item(vehicle_category)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_kb_img_defect_type ON kb_image_item(defect_type)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_kb_img_library ON kb_image_item(library_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_kb_img_hash ON kb_image_item(content_hash)")

    c.execute("""
        CREATE TABLE IF NOT EXISTS defect_verify_record(
          record_id TEXT PRIMARY KEY,
          file_name TEXT NOT NULL DEFAULT '',
          predicted_label TEXT NOT NULL,
          detector_confidence REAL NOT NULL DEFAULT 0,
          kb_consensus_label TEXT NOT NULL DEFAULT '',
          kb_consensus_score REAL NOT NULL DEFAULT 0,
          top_similarity REAL NOT NULL DEFAULT 0,
          status TEXT NOT NULL,
          is_consistent INTEGER NOT NULL DEFAULT 0,
          needs_human_review INTEGER NOT NULL DEFAULT 1,
          ground_truth_label TEXT NOT NULL DEFAULT '',
          vehicle_category TEXT NOT NULL DEFAULT '',
          image_hash TEXT NOT NULL DEFAULT '',
          image_path TEXT NOT NULL DEFAULT '',
          label_votes_json TEXT NOT NULL DEFAULT '{}',
          similar_hits_json TEXT NOT NULL DEFAULT '[]',
          reason TEXT NOT NULL DEFAULT '',
          detector_version TEXT NOT NULL DEFAULT '',
          metadata_json TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL DEFAULT '',
          created_by TEXT NOT NULL DEFAULT '')
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_dvr_status ON defect_verify_record(status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dvr_pred ON defect_verify_record(predicted_label)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dvr_created ON defect_verify_record(created_at)")
