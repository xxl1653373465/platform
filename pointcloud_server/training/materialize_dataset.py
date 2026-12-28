#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
materialize_dataset.py — 把数据集版本里的 samples/*.npz 物化成 Pointcept 可训练的目录

背景
----
数据集管理侧（server/dataset_admin、server/dataset）的统一约定是「每个样本一个 .npz」：

    <数据集根>/<业务>/<领域>/<分类>/<数据集>/<版本>/samples/<name>.npz
        coord    (N, 3) float32
        normal   (N, 3) float32
        segment  (N,)   int64
        instance (N,)   int64

而 Pointcept 的 DefaultDataset（Pointcept/pointcept/datasets/defaults.py）读的是
「每个样本一个目录 + 逐个 .npy」：

    <data_root>/<split>/<name>/{coord.npy, normal.npy, segment.npy, instance.npy}

其中 split 目录名固定是 train / test（config 里 data.train.split="train"、
data.val.split="test"）。监督文件的落盘名由 config 的 segment_file 决定：
6 类配置读 segment.npy，7 类配置读 segment_new.npy —— 本模块两份都写，避免
「配置指 A、数据只有 B」这种对不上。

本模块就是这两套形状之间的适配器：定位 samples → 划分 train/test → 解包铺目录 →
写 split.json 留痕。只依赖 numpy + Python 标准库。

两个用法
--------
1) 命令行（排错、单跑）：
     python materialize_dataset.py \
         --datasets-root /data/gridstar_datasets \
         --dataset '{"business":"part-recognition","domain":"aircraft",
                     "classification":"机身","dataset":"机身样本集"}' \
         --out /tmp/job_data
     python materialize_dataset.py --selftest        # 合成样本自测，不碰外部数据

2) 被训练服务 import：
     from materialize_dataset import materialize, resolve_samples_dir

划分策略
--------
* 按固定随机种子洗牌后切分，保证同一数据集多次训练划分稳定、可比。
* 样本数低于 SMALL_DATASET_THRESHOLD 时：全部进 train，test 复用同一批，
  并置 small_dataset=True —— 只用于链路冒烟，不是正式评估口径。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

SAMPLES_DIRNAME = "samples"
PGD_SUFFIX = ".pgd"
SPLIT_TRAIN = "train"
SPLIT_TEST = "test"
DEFAULT_SPLIT_RATIO = (0.8, 0.2)
DEFAULT_SEED = 42
SMALL_DATASET_THRESHOLD = 20

# 逐个样本要落盘的键（与 DefaultDataset.VALID_ASSETS 对齐）
_REQUIRED_KEYS = ("coord", "normal", "segment")
# segment 的两个落盘名：6 类 config 读前者，7 类读后者
DEFAULT_SEGMENT_FILENAMES = ("segment.npy", "segment_new.npy")


class MaterializeError(Exception):
    """物化失败；训练服务据此把 submit 判为失败并回错。"""


# ---------------------------------------------------------------------------
#  定位：把「数据集描述」解析成 samples 目录
# ---------------------------------------------------------------------------

def _version_sort_key(path: Path) -> Tuple[int, str]:
    match = re.match(r"^v?(\d+)$", path.name, re.IGNORECASE)
    return (int(match.group(1)) if match else -1, path.name.lower())


def _subdirs(parent: Path) -> List[Path]:
    if not parent.is_dir():
        return []
    return sorted(
        (item for item in parent.iterdir() if item.is_dir() and not item.name.startswith(".")),
        key=lambda item: item.name.lower(),
    )


def _newest_version_dir(dataset_dir: Path) -> Path:
    versions = _subdirs(dataset_dir)
    if not versions:
        raise MaterializeError("数据集目录下没有版本: %s" % dataset_dir)
    return sorted(versions, key=_version_sort_key)[-1]


def _samples_of(path: Path) -> Optional[Path]:
    """在给定路径里找装 *.npz 的那一层（samples 目录）。找不到返回 None。"""
    if not path.is_dir():
        return None
    if path.name == SAMPLES_DIRNAME:
        return path
    candidate = path / SAMPLES_DIRNAME
    if candidate.is_dir():
        return candidate
    if any(item.is_file() and item.suffix.lower() == ".npz" for item in path.iterdir()):
        return path
    return None


def resolve_samples_dir(datasets_root, dataset) -> Path:
    """把数据集定位解析成 samples 目录。找不到直接抛 MaterializeError。

    dataset 二选一：
      * dict：{"business","domain","classification","dataset","version"?}
              —— 按「业务/领域/分类/数据集/版本」定位，version 省略取最新版本。
      * str ：路径，可指向 samples 目录 / 数据集版本目录 / 数据集目录。
    """
    if isinstance(dataset, dict):
        business = str(dataset.get("business", "")).strip()
        domain = str(dataset.get("domain", "")).strip()
        classification = str(dataset.get("classification", "")).strip()
        name = str(dataset.get("dataset", "")).strip()
        version = str(dataset.get("version", "")).strip()
        if not (business and domain and classification and name):
            raise MaterializeError(
                "dataset 需要 business / domain / classification / dataset 四项")
        if not datasets_root:
            raise MaterializeError(
                "结构化定位需要数据集根（--datasets-root 或 GRIDSTAR_DATASETS_ROOT）")
        root = Path(str(datasets_root)).expanduser()
        dataset_dir = root / business / domain / classification / name
        if not dataset_dir.is_dir():
            raise MaterializeError("数据集不存在: %s" % dataset_dir)
        version_dir = dataset_dir / version if version else _newest_version_dir(dataset_dir)
        if not version_dir.is_dir():
            raise MaterializeError("数据集版本不存在: %s" % version_dir)
        samples = version_dir / SAMPLES_DIRNAME
        if not samples.is_dir():
            raise MaterializeError("版本目录下没有 samples: %s" % version_dir)
        return samples

    # str 路径
    raw = str(dataset).strip()
    if not raw:
        raise MaterializeError("dataset 为空")
    path = Path(raw).expanduser()
    if not path.is_absolute() and datasets_root:
        alt = Path(str(datasets_root)).expanduser() / path
        if alt.exists():
            path = alt
    if not path.exists():
        raise MaterializeError("数据集路径不存在: %s" % path)

    found = _samples_of(path)
    if found is not None:
        return found

    # 数据集目录：取最新版本下的 samples
    if _subdirs(path):
        newest = _newest_version_dir(path)
        found = _samples_of(newest)
        if found is not None:
            return found

    raise MaterializeError("路径里没找到 samples 目录: %s" % path)


# ---------------------------------------------------------------------------
#  准备：分类下的 .pgd 现场转换（对用户无感）
# ---------------------------------------------------------------------------

def find_pgds(classification_dir: Path) -> List[Path]:
    """分类目录下的所有 .pgd（含子目录，跳隐藏项与 samples/）。"""
    if not classification_dir.is_dir():
        return []
    found = []
    for item in sorted(classification_dir.rglob("*" + PGD_SUFFIX)):
        if not item.is_file():
            continue
        parts = item.relative_to(classification_dir).parts
        if any(part.startswith(".") for part in parts) or SAMPLES_DIRNAME in parts:
            continue
        found.append(item)
    return found


def _pgds_fingerprint(pgds: List[Path]) -> str:
    """用 名字+大小+mtime 给一批 .pgd 打指纹，.pgd 变了才重转。"""
    items = []
    for path in pgds:
        try:
            st = path.stat()
        except OSError:
            continue
        items.append("%s:%d:%d" % (path.name, st.st_size, st.st_mtime_ns))
    return hashlib.sha1("\n".join(items).encode("utf-8")).hexdigest()


def convert_pgds(classification_dir, out_dir, converter, python=None,
                 label_map=None, recursive=True) -> Dict:
    """把分类目录下的 .pgd 转成 samples/*.npz（调 pgd_to_training_sample.py）。

    返回 {"count": n, "out": str, "stdout_tail": str}；失败直接抛 MaterializeError。
    """
    converter = Path(str(converter))
    if not converter.is_file():
        raise MaterializeError("转换器不存在: %s" % converter)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cmd = [str(python or sys.executable), str(converter),
           "--pgd", str(classification_dir), "--out", str(out_dir)]
    if recursive:
        cmd.append("--recursive")
    if label_map:
        cmd += ["--label-map", str(label_map)]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    out = proc.stdout or ""
    tail = "\n".join(out.strip().splitlines()[-8:])
    if proc.returncode != 0:
        raise MaterializeError("转换 .pgd 失败（returncode=%d）：\n%s" % (proc.returncode, tail))
    produced = [item for item in out_dir.iterdir()
                if item.is_file() and item.suffix.lower() == ".npz"]
    if not produced:
        raise MaterializeError("转换没有产出 .npz，检查 .pgd 是否有效：\n%s" % tail)
    return {"count": len(produced), "out": str(out_dir), "stdout_tail": tail}


def prepare_samples(datasets_root, dataset, work_dir, converter, python=None,
                    label_map=None, use_cache=True) -> Tuple[Path, Dict]:
    """把「数据集描述」解析成 samples 目录，必要时现场把分类下的 .pgd 转出来。

    * dataset 给了数据集名 / 是路径  → 走结构化定位（resolve_samples_dir）。
    * dataset 只给到分类              → 用分类下的 .pgd 现场转换（带指纹缓存）。
      这是 WebUI 的默认路径：用户选分类即选定数据源，对 .pgd→samples 无感。

    返回 (samples_dir, meta)；meta["kind"] 是 "structured" 或 "converted"。
    """
    has_name = isinstance(dataset, dict) and str(dataset.get("dataset", "")).strip()
    if has_name or not isinstance(dataset, dict):
        return resolve_samples_dir(datasets_root, dataset), {"kind": "structured", "pgd_count": 0}

    business = str(dataset.get("business", "")).strip()
    domain = str(dataset.get("domain", "")).strip()
    classification = str(dataset.get("classification", "")).strip()
    if not (business and domain and classification):
        raise MaterializeError("dataset 需要 business / domain / classification 三项")
    if not datasets_root:
        raise MaterializeError("需要数据集根（--datasets-root 或 GRIDSTAR_DATASETS_ROOT）")

    classification_dir = Path(str(datasets_root)).expanduser() / business / domain / classification
    if not classification_dir.is_dir():
        raise MaterializeError("分类不存在: %s" % classification_dir)

    pgds = find_pgds(classification_dir)
    if not pgds:
        # 分类下没有 .pgd：退回已经转过样本的结构化数据集
        for candidate in _subdirs(classification_dir):
            found = _samples_of(candidate)
            if found is None:
                try:
                    found = _samples_of(_newest_version_dir(candidate))
                except MaterializeError:
                    found = None
            if found is not None:
                return found, {"kind": "structured", "pgd_count": 0, "dataset": candidate.name}
        raise MaterializeError("分类下没有 .pgd，也没有已转换的样本: %s" % classification_dir)

    if use_cache:
        cache_dir = Path(work_dir).parent / "samples_cache" / ("%s_%s_%s" % (business, domain, classification))
        samples = cache_dir / SAMPLES_DIRNAME
        stamp_file = cache_dir / ".pgd_fingerprint"
        stamp = _pgds_fingerprint(pgds)
        if samples.is_dir() and stamp_file.is_file():
            try:
                if stamp_file.read_text(encoding="utf-8").strip() == stamp and any(samples.iterdir()):
                    return samples, {"kind": "converted", "pgd_count": len(pgds), "cached": True}
            except OSError:
                pass
        convert_pgds(classification_dir, samples, converter, python=python, label_map=label_map)
        cache_dir.mkdir(parents=True, exist_ok=True)
        stamp_file.write_text(stamp, encoding="utf-8")
        return samples, {"kind": "converted", "pgd_count": len(pgds), "cached": False}

    samples = Path(work_dir) / SAMPLES_DIRNAME
    convert_pgds(classification_dir, samples, converter, python=python, label_map=label_map)
    return samples, {"kind": "converted", "pgd_count": len(pgds), "cached": False}


# ---------------------------------------------------------------------------
#  划分
# ---------------------------------------------------------------------------

def split_names(names: List[str], ratio=DEFAULT_SPLIT_RATIO,
                seed: int = DEFAULT_SEED) -> Tuple[List[str], List[str]]:
    """按固定种子把样本名切成 (train, test)。样本很少时全进 train、test 复用。"""
    ordered = sorted(names)
    total = len(ordered)
    if total == 0:
        raise MaterializeError("samples 目录下没有 .npz 样本")
    if total < SMALL_DATASET_THRESHOLD:
        return ordered, list(ordered)

    test_ratio = float(ratio[1]) if len(ratio) > 1 else 0.2
    test_ratio = min(max(test_ratio, 0.01), 0.9)
    n_test = int(round(total * test_ratio))
    n_test = min(max(n_test, 1), total - 1)

    shuffled = list(ordered)
    random.Random(seed).shuffle(shuffled)
    test = sorted(shuffled[:n_test])
    train = sorted(shuffled[n_test:])
    return train, test


# ---------------------------------------------------------------------------
#  物化
# ---------------------------------------------------------------------------

def _write_sample(npz_path: Path, dest_dir: Path, segment_filenames, class_map=None):
    """把一个 .npz 解包成 dest_dir 下的 .npy 组。形状不符直接抛错，由调用方记为 skipped。

    class_map：可选 {原始类别 id: 新类别 id}。给了就把 segment 重映射（未列入的原类别 → -1 忽略）。
    返回 (原始 segment 的唯一值, 重映射后 segment 的唯一值)，供上层统计。
    """
    with np.load(npz_path) as data:
        keys = set(data.files)
        missing = [k for k in _REQUIRED_KEYS if k not in keys]
        if missing:
            raise MaterializeError("样本缺少字段 %s: %s" % (",".join(missing), npz_path.name))
        coord = data["coord"].astype(np.float32)
        normal = data["normal"].astype(np.float32)
        segment = data["segment"].astype(np.int64)
        if "instance" in keys:
            instance = data["instance"].astype(np.int64)
        else:
            instance = np.zeros(segment.shape[0], dtype=np.int64)

    counts = {coord.shape[0], normal.shape[0], segment.shape[0], instance.shape[0]}
    if len(counts) != 1:
        raise MaterializeError("样本各字段点数不一致: %s" % npz_path.name)

    orig_labels = np.unique(segment)
    if class_map:
        mapped = np.full(segment.shape, -1, dtype=np.int64)
        for orig, new in class_map.items():
            mapped[segment == int(orig)] = int(new)
        segment = mapped

    dest_dir.mkdir(parents=True, exist_ok=True)
    np.save(dest_dir / "coord.npy", coord)
    np.save(dest_dir / "normal.npy", normal)
    for name in segment_filenames:
        np.save(dest_dir / name, segment)
    np.save(dest_dir / "instance.npy", instance)
    return orig_labels, np.unique(segment)


def materialize(samples_dir, out_root, ratio=DEFAULT_SPLIT_RATIO, seed: int = DEFAULT_SEED,
                segment_filenames=DEFAULT_SEGMENT_FILENAMES, clean: bool = True,
                class_map=None) -> Dict:
    """把 samples 目录物化到 out_root；返回统计信息（含 data_root）。

    产出：
        <out_root>/train/<name>/{coord,normal,segment(,segment_new),instance}.npy
        <out_root>/test/<name>/...
        <out_root>/split.json        划分清单与跳过项，便于复现与审计
    """
    samples_dir = Path(samples_dir)
    out_root = Path(out_root)
    if not samples_dir.is_dir():
        raise MaterializeError("samples 目录不存在: %s" % samples_dir)

    npz_files = sorted(
        (p for p in samples_dir.iterdir() if p.is_file() and p.suffix.lower() == ".npz"),
        key=lambda p: p.name.lower(),
    )
    if not npz_files:
        raise MaterializeError("samples 目录下没有 .npz 样本: %s" % samples_dir)

    name_to_path = {p.stem: p for p in npz_files}
    train_names, test_names = split_names(list(name_to_path.keys()), ratio, seed)

    if clean and out_root.exists():
        for split_name in (SPLIT_TRAIN, SPLIT_TEST):
            target = out_root / split_name
            if target.exists():
                shutil.rmtree(target)
    out_root.mkdir(parents=True, exist_ok=True)

    skipped = []
    train_ok: List[str] = []
    test_ok: List[str] = []
    observed = set()
    dropped = set()
    for split_name, chunk, ok_list in (
        (SPLIT_TRAIN, train_names, train_ok),
        (SPLIT_TEST, test_names, test_ok),
    ):
        for name in chunk:
            dest = out_root / split_name / name
            try:
                orig_labels, mapped_labels = _write_sample(name_to_path[name], dest, segment_filenames, class_map)
                observed.update(int(v) for v in mapped_labels if int(v) >= 0)
                if class_map:
                    dropped.update(int(v) for v in orig_labels
                                   if int(v) >= 0 and int(v) not in class_map)
                ok_list.append(name)
            except Exception as exc:  # noqa: BLE001 —— 单样本坏掉不该害整批
                skipped.append({"sample": name, "error": "%s: %s" % (type(exc).__name__, exc)})

    total = len(npz_files)
    small = total < SMALL_DATASET_THRESHOLD
    split_file = out_root / "split.json"
    split_file.write_text(
        json.dumps(
            {
                "samples_dir": str(samples_dir),
                "seed": seed,
                "ratio": list(ratio),
                "small_dataset": small,
                "train": train_ok,
                "test": test_ok,
                "skipped": skipped,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if not train_ok:
        raise MaterializeError("物化后没有可用训练样本（skipped=%d）" % len(skipped))

    return {
        "data_root": str(out_root),
        "samples_dir": str(samples_dir),
        "train_count": len(train_ok),
        "test_count": len(test_ok),
        "total": total,
        "small_dataset": small,
        "skipped": skipped,
        "split_file": str(split_file),
        "observed_labels": sorted(observed),
        "dropped_labels": sorted(dropped),
        "class_map": {int(k): int(v) for k, v in (class_map or {}).items()},
    }


def resolve_and_materialize(datasets_root, dataset, out_root,
                            ratio=DEFAULT_SPLIT_RATIO, seed: int = DEFAULT_SEED,
                            segment_filenames=DEFAULT_SEGMENT_FILENAMES,
                            class_map=None) -> Dict:
    """定位 + 物化，一步到位。训练服务用这个入口。"""
    samples_dir = resolve_samples_dir(datasets_root, dataset)
    return materialize(samples_dir, out_root, ratio=ratio, seed=seed,
                       segment_filenames=segment_filenames, class_map=class_map)


# ---------------------------------------------------------------------------
#  自测
# ---------------------------------------------------------------------------

def _selftest() -> int:
    """合成样本 → 物化 → 校验目录结构与文件，不触碰外部数据。"""
    with tempfile.TemporaryDirectory(prefix="materialize_selftest_") as tmp:
        tmp_path = Path(tmp)
        samples = tmp_path / "samples"
        samples.mkdir(parents=True)
        n_points, n_samples = 512, 30
        rng = np.random.default_rng(0)
        for i in range(n_samples):
            np.savez_compressed(
                samples / ("sample_%03d.npz" % i),
                coord=rng.random((n_points, 3)).astype(np.float32),
                normal=rng.random((n_points, 3)).astype(np.float32),
                segment=rng.integers(0, 7, n_points).astype(np.int64),
                instance=np.zeros(n_points, dtype=np.int64),
            )
        # 一个坏样本：缺 segment，应被记为 skipped 而不是拖垮整批
        np.savez_compressed(
            samples / "broken.npz",
            coord=rng.random((n_points, 3)).astype(np.float32),
            normal=rng.random((n_points, 3)).astype(np.float32),
        )

        out = tmp_path / "out"
        result = resolve_and_materialize(None, str(samples), out)

        assert Path(result["data_root"]) == out, result
        assert result["total"] == n_samples + 1, result
        assert result["train_count"] + result["test_count"] == n_samples, result
        assert len(result["skipped"]) == 1, result
        assert result["skipped"][0]["sample"] == "broken", result
        assert not result["small_dataset"], result

        # 抽一个样本，校验文件齐全且可被 numpy 读回
        sample_name = json.loads(
            Path(result["split_file"]).read_text(encoding="utf-8"))["train"][0]
        sample_dir = out / SPLIT_TRAIN / sample_name
        for fname in ("coord.npy", "normal.npy", "segment.npy", "segment_new.npy", "instance.npy"):
            assert (sample_dir / fname).is_file(), (sample_dir, fname)
        assert np.load(sample_dir / "segment.npy").shape[0] == n_points

        # 固定种子：再跑一遍，划分应完全一致
        result2 = resolve_and_materialize(None, str(samples), out)
        assert result2["train_count"] == result["train_count"], (result, result2)

        print("[selftest] OK")
        print("  samples_dir : %s" % result["samples_dir"])
        print("  data_root   : %s" % result["data_root"])
        print("  train/test  : %d / %d（skipped=%d）"
              % (result["train_count"], result["test_count"], len(result["skipped"])))
    return 0


# ---------------------------------------------------------------------------
#  命令行
# ---------------------------------------------------------------------------

def _parse_dataset_arg(raw: str):
    text = (raw or "").strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError as exc:
            raise SystemExit("--dataset 不是合法 JSON: %s" % exc) from exc
    return text


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把数据集 samples/*.npz 物化成 Pointcept 可训练的 train/test 目录")
    parser.add_argument("--datasets-root", default="",
                        help="数据集根（结构化定位时必需；缺省读 GRIDSTAR_DATASETS_ROOT）")
    parser.add_argument("--dataset", default="",
                        help="数据集定位：JSON（business/domain/classification/dataset[/version]）或路径")
    parser.add_argument("--out", default="",
                        help="物化输出目录（将含 train/ test/ split.json）")
    parser.add_argument("--ratio", default="0.8,0.2", help="train,test 比例，默认 0.8,0.2")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="划分随机种子")
    parser.add_argument("--selftest", action="store_true", help="合成样本自测，不碰外部数据")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()

    if not args.dataset or not args.out:
        parser.error("需要 --dataset 与 --out（或加 --selftest）")

    datasets_root = args.datasets_root or os.environ.get("GRIDSTAR_DATASETS_ROOT", "")
    ratio = tuple(float(x) for x in str(args.ratio).split(","))
    dataset = _parse_dataset_arg(args.dataset)
    result = resolve_and_materialize(datasets_root, dataset, args.out,
                                     ratio=ratio, seed=args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
