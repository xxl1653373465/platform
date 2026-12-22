#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_materialize_dataset.py — materialize_dataset.py 的回归测试

不依赖外部数据集：用合成 .npz 覆盖

    定位   结构化（业务/领域/分类/数据集[/版本]）与路径两种
    划分   比例、固定种子可复现、小样本复用 train
    物化   五个 .npy 齐全、split.json 落盘、坏样本记 skipped
    错误   缺字段 / 长度不一致 / 定位不到 → 报错

用法：
    python test_materialize_dataset.py
    python -m unittest test_materialize_dataset -v
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:  # pragma: no cover
    sys.stderr.write("需要 numpy：请用带 numpy 的 Python 运行本测试\n")
    raise


_HERE = Path(__file__).resolve().parent
_MODULE = _HERE / "materialize_dataset.py"


def _load_module():
    """把物化脚本当模块加载（它是脚本，不带包路径）。"""
    spec = importlib.util.spec_from_file_location("materialize_dataset", str(_MODULE))
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载物化脚本: %s" % _MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


md = _load_module()


def _write_npz(path, n_points=256, classes=7, seed=0):
    rng = np.random.default_rng(seed)
    np.savez_compressed(
        path,
        coord=rng.random((n_points, 3)).astype(np.float32),
        normal=rng.random((n_points, 3)).astype(np.float32),
        segment=rng.integers(0, classes, n_points).astype(np.int64),
        instance=np.zeros(n_points, dtype=np.int64),
    )


class MaterializeTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="materialize_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_samples(self, count):
        samples = self.tmp / "samples"
        samples.mkdir(parents=True, exist_ok=True)
        for i in range(count):
            _write_npz(samples / ("s%03d.npz" % i), seed=i)
        return samples

    # ---- 划分 ----

    def test_split_ratio_and_determinism(self):
        names = ["n%03d" % i for i in range(100)]
        train, test = md.split_names(names, ratio=(0.8, 0.2), seed=42)
        self.assertEqual(len(train), 80)
        self.assertEqual(len(test), 20)
        train2, test2 = md.split_names(names, ratio=(0.8, 0.2), seed=42)
        self.assertEqual(train, train2)
        self.assertEqual(test, test2)

    def test_small_dataset_reuses_train(self):
        names = ["n%02d" % i for i in range(5)]
        train, test = md.split_names(names)
        self.assertEqual(train, test)
        self.assertEqual(len(train), 5)

    # ---- 物化 ----

    def test_materialize_writes_files(self):
        samples = self._make_samples(30)
        out = self.tmp / "out"
        res = md.materialize(samples, out)
        self.assertEqual(res["total"], 30)
        self.assertEqual(res["train_count"] + res["test_count"], 30)
        self.assertFalse(res["small_dataset"])
        one = next((out / "train").iterdir())
        for f in ("coord.npy", "normal.npy", "segment.npy", "segment_new.npy", "instance.npy"):
            self.assertTrue((one / f).is_file(), f)
        self.assertTrue((out / "split.json").is_file())

    def test_broken_sample_skipped(self):
        samples = self._make_samples(30)
        np.savez_compressed(  # 缺 segment
            samples / "broken.npz",
            coord=np.zeros((16, 3), np.float32),
            normal=np.zeros((16, 3), np.float32),
        )
        res = md.materialize(samples, self.tmp / "out2")
        self.assertEqual([s["sample"] for s in res["skipped"]], ["broken"])
        self.assertEqual(res["train_count"] + res["test_count"], 30)

    def test_mismatched_lengths_skipped(self):
        samples = self.tmp / "bad" / "samples"
        samples.mkdir(parents=True)
        np.savez_compressed(
            samples / "mismatch.npz",
            coord=np.zeros((10, 3), np.float32),
            normal=np.zeros((10, 3), np.float32),
            segment=np.zeros(9, np.int64),
            instance=np.zeros(10, np.int64),
        )
        # 全是坏样本 → 无可用训练样本，应报错
        with self.assertRaises(md.MaterializeError):
            md.materialize(samples, self.tmp / "out3")

    # ---- 定位 ----

    def test_resolve_structured_and_path(self):
        root = self.tmp / "datasets"
        samples = root / "part-recognition" / "aircraft" / "机身" / "ds1" / "v1" / "samples"
        samples.mkdir(parents=True)
        _write_npz(samples / "a.npz")
        spec = {"business": "part-recognition", "domain": "aircraft",
                "classification": "机身", "dataset": "ds1"}
        self.assertEqual(md.resolve_samples_dir(root, spec), samples)
        # 省略 version → 取最新版本
        (root / "part-recognition" / "aircraft" / "机身" / "ds1" / "v2" / "samples").mkdir(parents=True)
        self.assertEqual(md.resolve_samples_dir(root, spec).name, "samples")
        self.assertEqual(md.resolve_samples_dir(root, spec).parent.name, "v2")
        # 路径定位
        self.assertEqual(md.resolve_samples_dir(None, str(samples)), samples)

    def test_resolve_missing_raises(self):
        with self.assertRaises(md.MaterializeError):
            md.resolve_samples_dir(self.tmp, {"business": "b", "domain": "d",
                                              "classification": "c", "dataset": "nope"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
