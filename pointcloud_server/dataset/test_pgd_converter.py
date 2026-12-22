#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_pgd_converter.py — pgd_to_training_sample.py 的回归测试

不依赖任何真实的 .pgd 文件：按 C++ 写出端（SuperFacePointCloudProcessor
::WritePreparedGeometry）的字段顺序，手工拼出最小可用的合成 .pgd，
覆盖三条路径：

    v3  自带 faceLabels            → label_source = "embedded"（优先）
    v2  只有装配分组段             → label_source = "label_map"（回退）
    v1  低于兼容下限               → 直接报错

用法：
    python test_pgd_converter.py
    python -m unittest test_pgd_converter -v
"""

from __future__ import annotations

import importlib.util
import os
import struct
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
_CONVERTER = _HERE / "pgd_to_training_sample.py"


def _load_converter():
    """把转换脚本当模块加载（它是脚本，不带包路径）。"""
    spec = importlib.util.spec_from_file_location("pgd_to_training_sample", str(_CONVERTER))
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载转换脚本: %s" % _CONVERTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
#  合成 .pgd（字段顺序必须与 C++ 写出端一致）
# ---------------------------------------------------------------------------
def _i32(value):
    return struct.pack("<i", int(value))


def _f32(value):
    return struct.pack("<f", float(value))


def _vec3(value):
    return struct.pack("<3f", float(value[0]), float(value[1]), float(value[2]))


def _arr_i32(values):
    return _i32(len(values)) + b"".join(_i32(v) for v in values)


def _arr_vec3(values):
    return _i32(len(values)) + b"".join(_vec3(v) for v in values)


def _arr_u8(values):
    return _i32(len(values)) + bytes(values)


def _arr_str(values):
    out = _i32(len(values))
    for text in values:
        raw = text.encode("utf-8")
        out += _i32(len(raw)) + raw
    return out


def build_pgd(version, face_labels=None, groups=None, label_names=None):
    """拼一个最小 .pgd：3 个超面、4 个点。

    faceIndices2048 = [0, 1, 2, 0]，于是逐点 segment 应等于
    [label[0], label[1], label[2], label[0]]。
    """
    if groups is None:
        groups = ["机翼上表面", "机身", "尾翼"]
    if label_names is None:
        label_names = ["nose", "fuselage", "main_wing"]

    buf = bytearray()
    buf += b"PGD1"
    buf += _i32(version)
    buf += _i32(len(groups))                      # faceCount

    # ---- 点云与索引 ----
    buf += _arr_vec3([])                          # points8192
    buf += _arr_vec3([])                          # normals8192
    buf += _arr_i32([])                           # faceIndices8192
    buf += _arr_vec3([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
                      (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)])   # points2048
    buf += _arr_vec3([(0.0, 0.0, 1.0)] * 4)       # normals2048
    buf += _arr_i32([0, 1, 2, 0])                 # faceIndices2048
    buf += _arr_i32([0, 1, 2, 0])                 # fpsIndices
    buf += _arr_vec3([])                          # carrierPoints
    buf += _arr_vec3([])                          # carrierNormals
    buf += _arr_i32([])                           # carrierFaceIndices

    # ---- 超面级数据 ----
    buf += _arr_i32([1, 1, 2])                    # directFaceCounts
    buf += _arr_vec3([(0.0, 0.0, 1.0)] * 3)       # faceMeanNormals
    buf += _arr_i32([0, 1, 2])                    # superFaceIds
    buf += _arr_vec3([])                          # rawPoints
    buf += _arr_i32([])                           # rawFaceIndices

    # ---- 邻接表（0 条） ----
    buf += _i32(0)

    # ---- 变换参数：center(12) + basis(36) + bboxCenter(12) + scaleFactor(4) ----
    buf += _vec3((0.0, 0.0, 0.0))
    buf += struct.pack("<9f", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    buf += _vec3((0.0, 0.0, 0.0))
    buf += _f32(1.0)

    # ---- 方向信息：5×vec3 + 3×i32 + 6×f32 + 9×f32 ----
    buf += b"".join(_vec3((0.0, 0.0, 0.0)) for _ in range(5))
    buf += _i32(2) + _i32(0) + _i32(1)
    buf += b"".join(_f32(1.0) for _ in range(6))
    buf += struct.pack("<9f", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

    # ---- 装配分组段（version 2 起） ----
    buf += _arr_str(groups)
    buf += _arr_u8([0] * len(groups))
    buf += _arr_str(label_names)

    # ---- 逐面类别（version 3 起） ----
    if version >= 3:
        if face_labels is None:
            face_labels = [4, 1, 2]
        buf += _arr_i32(face_labels)

    return bytes(buf)


# ---------------------------------------------------------------------------
#  测试
# ---------------------------------------------------------------------------
class TestPgdConverter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_converter()
        cls._tmp = tempfile.TemporaryDirectory(prefix="pgd_conv_test_")
        cls.tmp = cls._tmp.name

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _write_pgd(self, name, blob):
        path = os.path.join(self.tmp, name + ".pgd")
        with open(path, "wb") as fh:
            fh.write(blob)
        return path

    # ---- 路径 1：v3 自带 faceLabels ----
    def test_v3_uses_embedded_labels(self):
        path = self._write_pgd("v3_sample", build_pgd(3, face_labels=[4, 1, 2]))
        # 故意给一份「什么都匹配不上」的映射表：若走了回退路径，标签会全是 -1
        label_map = {"rules": [], "unmatched_id": -1}
        result = self.mod.convert_one(path, os.path.join(self.tmp, "out_v3"),
                                      label_map, "warn")

        self.assertEqual(result["label_source"], "embedded")
        self.assertEqual(result["classes"], [1, 2, 4])

        with np.load(result["out_file"]) as npz:
            segment = npz["segment"].tolist()
            instance = npz["instance"].tolist()
            coord = npz["coord"]
            normal = npz["normal"]

        self.assertEqual(segment, [4, 1, 2, 4])       # faceIndices2048 索引回 faceLabels
        self.assertEqual(instance, [0, 1, 2, 0])
        self.assertEqual(coord.shape, (4, 3))
        self.assertEqual(normal.shape, (4, 3))
        self.assertEqual(coord.dtype, np.float32)

    # ---- 路径 2：v2 只能回退到映射表 ----
    def test_v2_falls_back_to_label_map(self):
        path = self._write_pgd("v2_sample", build_pgd(2))
        label_map = {
            "rules": [
                {"contains": "机翼", "id": 4},
                {"contains": "机身", "id": 1},
                {"contains": "尾翼", "id": 6},
            ],
            "unmatched_id": -1,
        }
        result = self.mod.convert_one(path, os.path.join(self.tmp, "out_v2"),
                                      label_map, "warn")

        self.assertEqual(result["label_source"], "label_map")
        self.assertEqual(result["classes"], [1, 4, 6])
        with np.load(result["out_file"]) as npz:
            self.assertEqual(npz["segment"].tolist(), [4, 1, 6, 4])

    # ---- 路径 2b：v2 + 规则咬不住 → unmatched（-1）并记录下来 ----
    def test_v2_unmatched_recorded(self):
        path = self._write_pgd("v2_unmatched", build_pgd(2))
        label_map = {"rules": [{"contains": "机翼", "id": 4}], "unmatched_id": -1}
        result = self.mod.convert_one(path, os.path.join(self.tmp, "out_v2u"),
                                      label_map, "warn")

        self.assertEqual(result["label_source"], "label_map")
        self.assertEqual(sorted(result["unmatched_groups"]), sorted(["机身", "尾翼"]))

        # --unmatched error 时应直接报错
        with self.assertRaises(ValueError):
            self.mod.convert_one(path, os.path.join(self.tmp, "out_v2e"),
                                 label_map, "error")

    # ---- 路径 3：低于兼容下限的版本要拦下 ----
    def test_v1_rejected(self):
        path = self._write_pgd("v1_sample", build_pgd(1))
        with self.assertRaises(ValueError) as ctx:
            self.mod.convert_one(path, os.path.join(self.tmp, "out_v1"),
                                 {"rules": [], "unmatched_id": -1}, "warn")
        self.assertIn("版本", str(ctx.exception))

    # ---- 版本常量本身 ----
    def test_version_bounds(self):
        self.assertEqual(self.mod.PGD_VERSION, 3)
        self.assertEqual(self.mod.MIN_PGD_VERSION, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
