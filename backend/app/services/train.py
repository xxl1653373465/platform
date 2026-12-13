from __future__ import annotations
import json, threading, time, random
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from ..core.config import DATA_DIR
from ..core.db import now, uid
from ..core import events
from ..core.errors import err
from ..repo import model_repo

CLASSES = ["弹头", "弹身", "尾段", "弹翼"]
COLORS = {"弹头": (220, 80, 80), "弹身": (80, 140, 220), "尾段": (90, 190, 120), "弹翼": (210, 170, 70)}
MODEL_ROOT = DATA_DIR / "models"
DATASET_ROOT = DATA_DIR / "datasets" / "missile"

# 模型 → 标注数据集归属（识别体系隔离）规则已收口至 model_repo.MODEL_DOMAIN / _sample_scope：
# 任何一次训练只能消费「本模型所属数据集」的待回流样本，绝不能跨域全表消费。


def _features(path: Path) -> np.ndarray:
    img = Image.open(path).convert("RGB").resize((32, 32))
    a = np.asarray(img, dtype=np.float32) / 255.0
    hist = []
    for c in range(3):
        h, _ = np.histogram(a[:, :, c], bins=8, range=(0, 1), density=True)
        hist.append(h)
    flat = a.reshape(-1)
    stats = np.array([a[:, :, c].mean() for c in range(3)] + [a[:, :, c].std() for c in range(3)])
    v = np.concatenate([np.concatenate(hist), flat[::37], stats])
    return v.astype(np.float32)


def _truth(path: Path) -> str | None:
    for c in CLASSES:
        if c in path.name or c in path.parent.name:
            return c
    return None


def make_demo_dataset(n_per_class: int = 160) -> dict:
    DATASET_ROOT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    made = 0
    for cls in CLASSES:
        d = DATASET_ROOT / cls
        d.mkdir(parents=True, exist_ok=True)
        for i in range(n_per_class):
            p = d / f"{cls}-{i:04d}.png"
            if p.exists():
                continue
            img = Image.new("RGB", (96, 96), (245, 245, 245))
            dr = ImageDraw.Draw(img)
            base = COLORS[cls]
            jitter = tuple(max(0, min(255, c + rng.randint(-25, 25))) for c in base)
            dr.rectangle([0, 0, 96, 96], fill=(240, 240, 240))
            if cls == "弹头":
                dr.polygon([(48, 8), (84, 80), (12, 80)], fill=jitter)
            elif cls == "弹身":
                dr.rectangle([18, 16, 78, 84], fill=jitter)
            elif cls == "尾段":
                dr.rectangle([10, 34, 86, 62], fill=jitter)
            else:
                dr.polygon([(8, 80), (48, 20), (88, 80)], fill=jitter)
            for _ in range(12):
                x, y = rng.randint(0, 90), rng.randint(0, 90)
                dr.point((x, y), fill=(rng.randint(0, 255),) * 3)
            img.save(p)
            made += 1
    total = len(list(DATASET_ROOT.rglob("*.png")))
    return {"dataset_dir": str(DATASET_ROOT), "created": made, "total": total, "classes": CLASSES}


def _load_dataset(dataset_dir: Path) -> tuple[np.ndarray, np.ndarray, list[Path]]:
    X, y, paths = [], [], []
    for p in sorted(dataset_dir.rglob("*.png")):
        truth = _truth(p)
        if truth is None:
            continue
        X.append(_features(p)); y.append(CLASSES.index(truth)); paths.append(p)
    if not X:
        return np.zeros((0, 0)), np.zeros((0,), dtype=int), []
    return np.stack(X), np.array(y), paths


def _softmax(z):
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def _train(X, y, epochs, lr, batch, input_size, run_id, total_epochs):
    n, dim = X.shape
    W = np.zeros((dim, len(CLASSES)), dtype=np.float32)
    b = np.zeros(len(CLASSES), dtype=np.float32)
    idx = np.arange(n)
    for ep in range(1, epochs + 1):
        np.random.shuffle(idx)
        total_loss = 0.0
        for s in range(0, n, batch):
            bi = idx[s:s + batch]
            xb, yb = X[bi], y[bi]
            p = _softmax(xb @ W + b)
            total_loss += float(-np.log(p[np.arange(len(yb)), yb] + 1e-9).mean())
            onehot = np.zeros_like(p); onehot[np.arange(len(yb)), yb] = 1
            g = (p - onehot) / len(yb)
            W -= lr * (xb.T @ g)
            b -= lr * g.sum(axis=0)
        loss = total_loss / max(1, (n + batch - 1) // batch)
        model_repo.append_run_epoch(run_id, ep, round(loss, 5), round(ep / epochs * 100, 1),
                                    f"epoch {ep}/{epochs} loss={loss:.4f} lr={lr}\n")
        events.publish("training.progress", {"run_id": run_id, "epoch": ep, "total_epochs": epochs,
                                             "loss": round(loss, 5), "lr": lr}, producer="TrainRunner")
    return W, b


def _eval(X, y, W, b):
    if len(y) == 0:
        return 0.0, 0.0, [[0] * len(CLASSES) for _ in CLASSES]
    p = _softmax(X @ W + b)
    pred = p.argmax(axis=1)
    acc = float((pred == y).mean())
    cm = [[0] * len(CLASSES) for _ in CLASSES]
    for t, q in zip(y, pred):
        cm[int(t)][int(q)] += 1
    f1s = []
    for c in range(len(CLASSES)):
        tp = cm[c][c]; fp = sum(cm[i][c] for i in range(len(CLASSES)) if i != c)
        fn = sum(cm[c][i] for i in range(len(CLASSES)) if i != c)
        prec = tp / (tp + fp) if tp + fp else 0
        rec = tp / (tp + fn) if tp + fn else 0
        f1s.append(2 * prec * rec / (prec + rec) if prec + rec else 0)
    return acc, float(np.mean(f1s)), cm


def create_run(payload: dict, owner: str) -> dict:
    from ..core.security import safe_segment
    run_type = payload.get("train_type", "incremental")
    base = safe_segment(payload.get("base_model", "M-SEG"), label="base_model")
    epochs = int(payload.get("epochs", 8)); lr = float(payload.get("lr", 0.001))
    batch = int(payload.get("batch_size", 16)); size = int(payload.get("input_size", 640))
    dataset_dir = Path(payload.get("dataset_dir") or str(DATASET_ROOT))
    problems = []
    if not (1 <= epochs <= 200): problems.append({"field": "epochs", "message": "1..200"})
    if not (0 < lr <= 0.1): problems.append({"field": "lr", "message": "(0,0.1]"})
    if not (1 <= batch <= 512): problems.append({"field": "batch_size", "message": "1..512"})
    if size not in (320, 416, 512, 640, 1280): problems.append({"field": "input_size", "message": "320/416/512/640/1280"})
    if problems:
        raise err("TRAINING_PARAM_INVALID", "训练参数越界", problems)
    if not dataset_dir.exists():
        raise err("TRAINING_PARAM_INVALID", f"数据集目录不存在：{dataset_dir}")
    count = len(list(dataset_dir.rglob("*.png"))) + len(list(dataset_dir.rglob("*.jpg")))
    if count == 0:
        raise err("TRAINING_PARAM_INVALID", "数据集目录中没有图片样本")
    if run_type == "scratch" and count < 500:
        raise err("TRAINING_SAMPLE_INSUFFICIENT", f"从零训练至少 500 个样本，当前 {count}")
    corrected = model_repo.count_pending_for_model(base)
    base_row = model_repo.get_base_model(base) or {}
    rid = "TR-" + str(int(time.time() * 1000))[-6:]
    version = f"{base_row.get('point','seg')}-v{time.strftime('%m%d%H%M')}"
    model_repo.insert_training_run(rid, run_type, base, str(dataset_dir), epochs, lr, batch, size,
                                   count, corrected, base_row.get("version", ""), version, status="queued")
    threading.Thread(target=_run_guarded, args=(rid,), daemon=True).start()
    return {"run_id": rid, "target_version": version, "sample_count": count, "status": "queued"}


def _run_guarded(run_id: str):
    try:
        _run(run_id)
    except Exception as exc:
        model_repo.fail_run(run_id, f"{type(exc).__name__}: {exc}")


def _run(run_id: str):
    r = model_repo.get_run(run_id)
    assert r is not None  # 训练运行记录刚创建，必存在
    model_repo.start_run(run_id)
    dataset = Path(r["dataset_dir"])
    X, y, paths = _load_dataset(dataset)
    if len(y) == 0:
        raise ValueError("数据集中没有可识别的样本（文件名需包含类别名）")
    rng = np.random.default_rng(7)
    idx = rng.permutation(len(y))
    cut = max(1, int(len(y) * 0.8))
    tr, va = idx[:cut], idx[cut:]
    W, b = _train(X[tr], y[tr], int(r["epochs"]), float(r["lr"]), int(r["batch_size"]), int(r["input_size"]), run_id, int(r["epochs"]))
    acc, f1, cm = _eval(X[va], y[va], W, b)
    from ..core.security import safe_path_under
    out = safe_path_under(MODEL_ROOT, r["base_model"], r["target_version"], label="模型输出目录")
    out.mkdir(parents=True, exist_ok=True)
    np.savez(out / "weights.npz", W=W, b=b, classes=np.array(CLASSES))
    meta = {"version": r["target_version"], "base_model": r["base_model"], "classes": CLASSES,
            "acc": round(acc, 4), "f1": round(f1, 4), "samples": len(y), "trained_at": now(),
            "temperature": 0.12, "backend": "numpy-softmax-fallback",
            "note": "本地轻量基线；未安装 torch/ultralytics，非 YOLO 训练"}
    (out / "metrics.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    model_repo.complete_run(run_id)
    model_repo.upsert_active_version(r["target_version"], r["base_model"], r["train_type"], "local-1",
                                     len(y), r["corrected_count"], r["baseline_version"], acc, f1,
                                     status="completed")
    model_repo.update_base_after_train(r["base_model"], r["target_version"], acc, None, len(y))
    model_repo.archive_other_active(r["base_model"], r["target_version"])
    model_repo.activate_version(r["target_version"])
    # 只消费本模型所属数据集的待回流样本（规则见 model_repo.MODEL_DOMAIN / _sample_scope）
    model_repo.mark_refluxed_for_model(r["base_model"])
    events.publish("training.completed", {"run_id": run_id, "version": r["target_version"], "acc": round(acc, 4),
                                          "f1": round(f1, 4), "confusion": cm, "backend": "numpy-softmax-fallback"},
                   producer="TrainRunner")


def list_model_dirs() -> list[str]:
    return sorted(str(p.parent) for p in MODEL_ROOT.rglob("weights.npz"))


def create_inference(payload: dict, owner: str) -> dict:
    from ..core.security import ensure_under_any
    model_dir = (payload.get("model_dir") or "").strip()
    if not model_dir:
        raise err("MODEL_MISSING", "必须先选择模型所在文件夹")
    md = ensure_under_any(Path(model_dir), (MODEL_ROOT,), label="模型目录")
    if not (md / "weights.npz").exists():
        raise err("MODEL_MISSING", f"模型目录中没有 weights.npz：{model_dir}")
    scope = payload.get("scope", "全部图片")
    dataset = Path(payload.get("dataset_id") or "")
    if not dataset.is_absolute():
        dataset = DATASET_ROOT
    images = sorted([p for p in dataset.rglob("*.png")] + [p for p in dataset.rglob("*.jpg")])
    if scope == "当前子目录" and payload.get("subdir"):
        images = [p for p in images if payload["subdir"] in str(p)]
    if not images:
        raise err("MODEL_MISSING", f"数据集目录没有图片：{dataset}")
    jid = "INF-" + str(int(time.time() * 1000))[-6:]
    model_repo.insert_inference_job(jid, payload.get("base_model", "M-SEG"), str(md), scope,
                                    str(dataset), len(images))
    threading.Thread(target=_infer_guarded, args=(jid, images, md), daemon=True).start()
    return {"job_id": jid, "total": len(images), "status": "queued"}


def _infer_guarded(jid, images, md):
    try:
        z = np.load(md / "weights.npz", allow_pickle=False)
        W, b = z["W"], z["b"]
        model_repo.start_inference(jid)
        correct = susp = wrong = 0
        for i, p in enumerate(images, 1):
            x = _features(p).reshape(1, -1)
            prob = _softmax((x @ W + b) / 0.12)[0]
            ci = int(prob.argmax()); conf = float(prob[ci])
            truth = _truth(p)
            if conf >= 0.9 and (truth is None or CLASSES[ci] == truth):
                verdict = "correct"; correct += 1
            elif conf >= 0.6:
                verdict = "suspect"; susp += 1
            else:
                verdict = "wrong"; wrong += 1
            model_repo.insert_inference_result(uid("ir-"), jid, str(p), CLASSES[ci], CLASSES[ci],
                                               round(conf, 4), verdict)
            model_repo.update_inference_progress(jid, i, correct, susp, wrong, round(correct / i, 4))
            if i % 5 == 0 or i == len(images):
                events.publish("inference.progress", {"job_id": jid, "processed": i, "total": len(images),
                                                      "correct": correct, "suspect": susp, "wrong": wrong,
                                                      "accuracy": round(correct / i, 4)}, producer="InferenceWorker")
        model_repo.complete_inference(jid)
    except Exception as exc:
        model_repo.fail_inference(jid, f"{type(exc).__name__}: {exc}")
