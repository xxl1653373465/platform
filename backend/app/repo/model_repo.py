"""模型/推理/标注/训练域数据访问：
base_model / model_version / inference_job / inference_result /
annotation_sample / training_run / training_test。

SQL 自 api/models.py 原样搬移，语义零变化。
v3.32 起 services/train.py 的训练/推理私有 SQL 亦收口于此（含样本回流 scope 规则）。
"""
from __future__ import annotations

from ..core.db import execute, now, one, query


# ---------------------------------------------------------------- 基模型 / 版本

def list_base_models() -> list[dict]:
    return query("SELECT * FROM base_model ORDER BY point")


def list_versions(base: str) -> list[dict]:
    return query("SELECT * FROM model_version WHERE base_model=? ORDER BY trained_at DESC", (base,))


def get_version(version: str) -> dict | None:
    return one("SELECT * FROM model_version WHERE version=?", (version,))


def archive_active(base: str) -> None:
    execute("UPDATE model_version SET status='history' WHERE base_model=? AND status='active'", (base,))


def activate_version(version: str) -> None:
    execute("UPDATE model_version SET status='active' WHERE version=?", (version,))


def disable_version(version: str) -> None:
    execute("UPDATE model_version SET status='disabled' WHERE version=?", (version,))


def set_base_version(model_id: str, short_version: str, metric) -> None:
    execute("UPDATE base_model SET version=?, metric=? WHERE model_id=?", (short_version, metric, model_id))


def get_base_version(model_id: str) -> dict | None:
    return one("SELECT version FROM base_model WHERE model_id=?", (model_id,))


def version_trend_rows() -> list[dict]:
    return query("SELECT base_model,version,acc,f1,trained_at,status FROM model_version ORDER BY trained_at")


def weakest_base() -> list[dict]:
    return query("""SELECT model_id,name,train_samples FROM base_model
                    WHERE train_samples < 500 ORDER BY train_samples LIMIT 1""")


# ---------------------------------------------------------------- 推理

def list_jobs() -> list[dict]:
    return query("SELECT * FROM inference_job ORDER BY started_at DESC LIMIT 30")


def get_job(jid: str) -> dict | None:
    return one("SELECT * FROM inference_job WHERE job_id=?", (jid,))


def list_results(jid: str) -> list[dict]:
    return query("SELECT * FROM inference_result WHERE job_id=? ORDER BY confidence ASC LIMIT 200", (jid,))


def get_result(rid: str) -> dict | None:
    return one("SELECT * FROM inference_result WHERE result_id=?", (rid,))


def correct_result(rid: str, cls: str, part: str, issue: str) -> None:
    execute("UPDATE inference_result SET corrected=1,corrected_class=?,corrected_part=?,issue=? WHERE result_id=?",
            (cls, part, issue, rid))


def bump_job_corrected(job_id: str) -> None:
    execute("UPDATE inference_job SET corrected=corrected+1 WHERE job_id=?", (job_id,))


# ---------------------------------------------------------------- 标注

def upsert_sample(sid: str, source_uri: str, cls: str, part: str, issue: str, annotator: str) -> None:
    execute("""INSERT OR REPLACE INTO annotation_sample(sample_id,domain,source_uri,width,height,label_class,part,issue,
               state,annotator,corrected,refluxed,updated_at) VALUES(?,?,?,?,?,?,?,?,'labeled',?,1,0,?)""",
            (sid, "mesh", source_uri, 96, 96, cls, part, issue, annotator, now()))


def list_samples(domain: str, state: str = "") -> list[dict]:
    sql = "SELECT * FROM annotation_sample WHERE domain=?"
    args: list = [domain]
    if state:
        sql += " AND state=?"
        args.append(state)
    sql += " ORDER BY corrected DESC, updated_at DESC LIMIT 200"
    return query(sql, args)


def label_sample(sid: str | None, label_class: str, part: str, issue, annotator: str) -> None:
    execute("""UPDATE annotation_sample SET label_class=?,part=?,issue=?,state='labeled',annotator=?,updated_at=? WHERE sample_id=?""",
            (label_class, part, issue, annotator, now(), sid))


def sample_stats(domain: str) -> dict:
    total = (one("SELECT COUNT(*) c FROM annotation_sample WHERE domain=?", (domain,)) or {"c": 0})["c"]
    labeled = (one("SELECT COUNT(*) c FROM annotation_sample WHERE domain=? AND state='labeled'", (domain,)) or {"c": 0})["c"]
    corrected = (one("SELECT COUNT(*) c FROM annotation_sample WHERE domain=? AND corrected=1", (domain,)) or {"c": 0})["c"]
    pending = (one("SELECT COUNT(*) c FROM annotation_sample WHERE domain=? AND corrected=1 AND refluxed=0", (domain,)) or {"c": 0})["c"]
    return {"total": total, "labeled": labeled, "corrected": corrected, "pending_reflux": pending}


def annotation_queue(point: str) -> list[dict]:
    return query("SELECT * FROM annotation_sample WHERE domain=? AND state<>'labeled' ORDER BY corrected DESC, updated_at DESC LIMIT 30", (point,))


# ---------------------------------------------------------------- 训练

def list_runs() -> list[dict]:
    return query("SELECT * FROM training_run ORDER BY started_at DESC LIMIT 30")


def get_run(rid: str) -> dict | None:
    return one("SELECT * FROM training_run WHERE run_id=?", (rid,))


def insert_test(tid: str, rid: str, version: str, acc, f1, precision, recall,
                confusion_json: str, failed_json: str, report: str) -> None:
    execute("""INSERT INTO training_test(test_id,run_id,version,acc,f1,precision,recall,confusion_json,
               failed_samples,report,tested_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (tid, rid, version, acc, f1, precision, recall, confusion_json, failed_json, report, now()))


def get_test(tid: str) -> dict | None:
    return one("SELECT * FROM training_test WHERE test_id=?", (tid,))


# ------------------------------------------------ v3.31：mesh_ops 缺陷/部件增量训练共用
# SQL 自 api/mesh_ops.py 原样搬移（defect_train / parts_train / _seg_model 等），语义零变化。

def get_base_model(model_id: str) -> dict | None:
    return one("SELECT * FROM base_model WHERE model_id=?", (model_id,))


def version_strings(base: str) -> list[dict]:
    return query("SELECT version FROM model_version WHERE base_model=?", (base,))


def insert_training_run(rid: str, train_type: str, mid: str, dataset_dir: str, epochs: int,
                        lr: float, bs: int, input_size: int, samples: int, corrected: int,
                        base_ver: str, new_ver: str, status: str = "running") -> None:
    """status 默认 running（mesh_ops 内嵌训练口径）；train.py 通用训练传 queued。"""
    execute("""INSERT INTO training_run(run_id,train_type,base_model,dataset_dir,epochs,lr,batch_size,input_size,
               sample_count,corrected_count,baseline_version,target_version,status,progress,epoch,started_at,log)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,'')""",
            (rid, train_type, mid, dataset_dir, epochs, lr, bs, input_size,
             samples, corrected, base_ver, new_ver, status, now()))


def start_run(rid: str) -> None:
    execute("UPDATE training_run SET status='running', started_at=? WHERE run_id=?", (now(), rid))


def append_run_epoch(rid: str, ep: int, loss: float, progress: float, log_line: str) -> None:
    execute("UPDATE training_run SET epoch=?, loss=?, progress=?, log=COALESCE(log,'')||? WHERE run_id=?",
            (ep, loss, progress, log_line, rid))


def complete_run(rid: str) -> None:
    execute("UPDATE training_run SET status='completed', progress=100, finished_at=? WHERE run_id=?",
            (now(), rid))


def fail_run(rid: str, reason: str) -> None:
    execute("UPDATE training_run SET status='failed', reason=?, finished_at=? WHERE run_id=?",
            (reason, now(), rid))


def upsert_active_version(vid: str, mid: str, train_type: str, dataset_version: str,
                          samples: int, corrected: int, base_ver: str, acc: float, f1: float,
                          status: str = "active") -> None:
    """status 默认 active（mesh_ops 口径）；train.py 通用训练登记为 completed 后再显式 activate。"""
    execute("""INSERT OR REPLACE INTO model_version(version,base_model,train_type,dataset_version,sample_count,
               corrected_count,baseline_version,acc,f1,trained_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (vid, mid, train_type, dataset_version, samples, corrected, base_ver, acc, f1, now(), status))


def update_base_after_train(mid: str, new_ver: str, metric: float, f1: float | None, samples: int) -> None:
    """f1=None 时不写 baseline_score（train.py 通用训练原口径）。"""
    if f1 is None:
        execute("UPDATE base_model SET version=?, metric=?, train_samples=?, updated_at=? WHERE model_id=?",
                (new_ver, metric, samples, now(), mid))
    else:
        execute("UPDATE base_model SET version=?, metric=?, baseline_score=?, train_samples=?, updated_at=? WHERE model_id=?",
                (new_ver, metric, f1, samples, now(), mid))


def archive_other_active(mid: str, keep_version: str) -> None:
    """归档除 keep_version 外的 active 版本（train.py 口径，与 archive_active 全归档不同）。"""
    execute("UPDATE model_version SET status='history' WHERE base_model=? AND version<>? AND status='active'",
            (mid, keep_version))


def insert_corrected_sample(sid: str, domain: str, source_uri: str, width: int, height: int,
                            cls: str, part: str, issue: str, annotator: str) -> None:
    """纠正/标注回流样本（corrected=1, refluxed=0, state='labeled'）。
    defect 域 560×330、parts 域 640×640，尺寸由调用方传入，与原实现一致。"""
    execute("""INSERT INTO annotation_sample(sample_id,domain,source_uri,width,height,label_class,part,issue,
               state,annotator,corrected,refluxed,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,1,0,?)""",
            (sid, domain, source_uri, width, height, cls, part, issue, "labeled", annotator, now()))


def recent_samples(domain: str, limit: int) -> list[dict]:
    """按 updated_at 倒序（注意与 list_samples 的 corrected 优先排序不同，各保原口径）。"""
    return query("SELECT * FROM annotation_sample WHERE domain=? ORDER BY updated_at DESC LIMIT ?",
                 (domain, limit))


def mesh_parts_samples() -> list[dict]:
    return query("SELECT * FROM annotation_sample WHERE domain IN ('mesh','parts') ORDER BY updated_at DESC LIMIT 60")


def pending_defect_samples(part_key: str) -> list[dict]:
    return query("""SELECT * FROM annotation_sample WHERE domain='defect' AND part=?
                    AND corrected=1 AND refluxed=0""", (part_key,))


def pending_parts_samples(mid_like: str) -> list[dict]:
    return query("""SELECT * FROM annotation_sample WHERE domain='parts' AND issue LIKE ?
                    AND corrected=1 AND refluxed=0""", (mid_like,))


def count_pending_parts(mid_like: str) -> int:
    return (one("""SELECT COUNT(*) c FROM annotation_sample WHERE domain='parts' AND issue LIKE ?
                  AND corrected=1 AND refluxed=0""", (mid_like,)) or {"c": 0})["c"]


def mark_refluxed_defect(part_key: str) -> None:
    execute("""UPDATE annotation_sample SET refluxed=1 WHERE domain='defect' AND part=?
               AND corrected=1 AND refluxed=0""", (part_key,))


def mark_refluxed_parts(mid_like: str) -> None:
    execute("""UPDATE annotation_sample SET refluxed=1 WHERE domain='parts' AND issue LIKE ?
               AND corrected=1 AND refluxed=0""", (mid_like,))


# ------------------------------------------------ v3.32：services/train.py 训练/推理私有 SQL 收口
# SQL 与 scope 规则自 services/train.py 原样搬移，语义零变化。

# 模型 → 标注数据集归属（识别体系隔离）。
# 平台只有两个识别体系：缺陷识别（DF-*，domain='defect'）与部件识别（M-SEG-*，domain='parts'）。
# M-SEG 是部件识别体系的通用基线（本地 numpy softmax 真跑），消费 mesh 域自测纠正样本。
# 关键：任何一次训练只能消费「本模型所属数据集」的待回流样本，绝不能跨域全表 UPDATE，
# 否则跑一次通用训练会把缺陷识别的待回流样本一起标记已消费，导致其永远无法增量训练。
MODEL_DOMAIN = {"M-SEG": "mesh"}


def _sample_scope(base_model: str) -> tuple[str, list]:
    """返回 (SQL 片段, 参数)：限定本次训练可消费的标注样本范围。"""
    mid = base_model or "M-SEG"
    if mid.startswith("DF-"):
        # 缺陷识别：按缺陷类型（annotation_sample.part 存缺陷 key）精确到单个模型
        return "domain='defect' AND part=?", [mid[3:]]
    if mid.startswith("M-SEG-"):
        # 部件识别领域模型：issue 里带 [M-SEG-XXX] 归属标记
        return "domain='parts' AND issue LIKE ?", ["%" + mid + "%"]
    dom = MODEL_DOMAIN.get(mid, "mesh")
    return "domain=?", [dom]


def count_pending_for_model(base_model: str) -> int:
    scope_sql, scope_args = _sample_scope(base_model)
    return (one(f"SELECT COUNT(*) c FROM annotation_sample WHERE corrected=1 AND refluxed=0 AND {scope_sql}",
                scope_args) or {"c": 0})["c"]


def mark_refluxed_for_model(base_model: str) -> None:
    """只消费本模型所属数据集的待回流样本（见 MODEL_DOMAIN / _sample_scope 说明）。"""
    scope_sql, scope_args = _sample_scope(base_model)
    execute(f"UPDATE annotation_sample SET refluxed=1 WHERE corrected=1 AND refluxed=0 AND {scope_sql}",
            scope_args)


def insert_inference_job(jid: str, base_model: str, model_dir: str, scope: str,
                         dataset_id: str, total: int) -> None:
    execute("""INSERT INTO inference_job(job_id,base_model,model_dir,scope,dataset_id,total,processed,status,
               correct,suspicious,wrong,corrected,accuracy,started_at) VALUES(?,?,?,?,?,?,0,'queued',0,0,0,0,0,?)""",
            (jid, base_model, model_dir, scope, dataset_id, total, now()))


def start_inference(jid: str) -> None:
    execute("UPDATE inference_job SET status='running' WHERE job_id=?", (jid,))


def insert_inference_result(result_id: str, jid: str, sample_uri: str, predicted_class: str,
                            predicted_part: str, confidence: float, verdict: str) -> None:
    execute("""INSERT INTO inference_result(result_id,job_id,sample_uri,predicted_class,predicted_part,
               confidence,verdict,corrected,refluxed) VALUES(?,?,?,?,?,?,?,0,0)""",
            (result_id, jid, sample_uri, predicted_class, predicted_part, confidence, verdict))


def update_inference_progress(jid: str, processed: int, correct: int, suspicious: int,
                              wrong: int, accuracy: float) -> None:
    execute("UPDATE inference_job SET processed=?,correct=?,suspicious=?,wrong=?,accuracy=? WHERE job_id=?",
            (processed, correct, suspicious, wrong, accuracy, jid))


def complete_inference(jid: str) -> None:
    execute("UPDATE inference_job SET status='completed', finished_at=? WHERE job_id=?", (now(), jid))


def fail_inference(jid: str, error: str) -> None:
    execute("UPDATE inference_job SET status='failed', error=?, finished_at=? WHERE job_id=?",
            (error, now(), jid))
