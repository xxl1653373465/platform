#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pgd_probe.py — 按 pgd_to_training_sample.py 的字段顺序逐段探 .pgd，定位错位点。

用法：
    python pgd_probe.py <a.pgd> [more.pgd ...]

它只读、不改任何东西。输出每段的 count 与跳过的字节数；
一旦某段 count 不合理（越界/负数），就是从这里开始跟预期布局对不上。
"""
import struct
import sys
from pathlib import Path

# 与 pgd_to_training_sample.read_pgd 保持一致的字段顺序：(名字, 元素类型, 每元素几个数)
LAYOUT = [
    ("points8192",         "f", 3),
    ("normals8192",        "f", 3),
    ("faceIndices8192",    "i", 1),
    ("points2048",         "f", 3),
    ("normals2048",        "f", 3),
    ("faceIndices2048",    "i", 1),
    ("fpsIndices",         "i", 1),
    ("carrierPoints",      "f", 3),
    ("carrierNormals",     "f", 3),
    ("carrierFaceIndices", "i", 1),
    ("directFaceCounts",   "i", 1),
    ("faceMeanNormals",    "f", 3),
    ("superFaceIds",       "i", 1),
    ("rawPoints",          "f", 3),
    ("rawFaceIndices",     "i", 1),
]


def probe(path):
    print("=" * 60)
    print("file      :", path)
    raw = Path(path).read_bytes()
    size = len(raw)
    print("size      :", size)
    if size < 12:
        print("!! 文件太小，连头都不够")
        return
    if raw[:4] != b"PGD1":
        print("!! magic 不是 PGD1，实际是:", raw[:4])
        return

    off = 4
    version, = struct.unpack_from("<i", raw, off); off += 4
    face_count, = struct.unpack_from("<i", raw, off); off += 4
    print("version   :", version)
    print("face_count:", face_count)
    print("-" * 60)

    for name, _kind, mult in LAYOUT:
        if off + 4 > size:
            print("%-20s !! 读 count 时已越界（off=%d，文件 %d 字节）" % (name, off, size))
            print(">> 从这里往后都不可信了；上一段结束位置 = %d" % off)
            return
        n, = struct.unpack_from("<i", raw, off); off += 4
        width = 4 * mult
        span = n * width
        flag = ""
        if n < 0 or n > 100_000_000 or off + span > size:
            flag = "   <<<< 这里不对！(n=%d, 需 %d 字节, 剩余 %d)" % (n, span, size - off)
        print("%-20s count=%-12d 跳过 %-10d 字节  (下一段 off=%d)%s" % (name, n, span, off, flag))
        if flag:
            print(">> 错位从这里开始：这之前的字段与实际格式一致，这段起对不上。")
            return
        off += span

    print("-" * 60)
    print("固定段全部读完，剩余 %d 字节（邻接表 + 变换参数 + 方向 + 装配分组段）" % (size - off))
    print("若剩余字节 ≈ 该文件应有的大小，说明布局一致；若明显不符，就是后面某段长度算错。")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    for arg in sys.argv[1:]:
        probe(arg)
