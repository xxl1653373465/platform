#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pgd_to_training_sample.py — 把 .pgd（v2）转成 Pointcept 训练样本（.npz 单文件）

作用
----
读取 GridStar 导出的预处理几何文件（*.pgd，version=2），用其中的「装配分组段」
（faceGroupNames）经映射表（label_map.json）还原逐点语义标签，输出**每个样本一个
.npz 文件**，落到目标目录（通常是某个数据集版本的 samples/ 下）。

    <out>/<样本名>.npz
        coord     (N, 3)  float32   —— 来自 .pgd 的 points2048
        normal    (N, 3)  float32   —— 来自 .pgd 的 normals2048
        segment   (N,)    int64     —— 由 faceIndices2048 → 组名 → 类别 id
        instance  (N,)    int64     —— faceIndices2048（每点所属超面索引）

映射链（标签来源二选一）：
  1. .pgd 自带 faceLabels（version 3 起）—— 导出时已跑过识别，优先采用；
  2. 回退：点 → faceIndices2048 → 超面索引 → faceGroupNames[索引] → 规则匹配 → 类别 id
     （version 2 老文件没有 faceLabels，只能走这条）

与后端目录约定的关系
--------------------
WebUI 数据集后端（agent 侧 dataset_store.py）的目录约定是：

    <数据集根>/<业务>/<领域>/<数据集>/<版本>/{manifest.json, samples/*.npz, raw/*}

其中「样本」= samples/ 下的一个 .npz 文件。本工具正是产出这种文件，因此典型用法是：

    python pgd_to_training_sample.py --pgd <某分类目录> --out <数据集版本>/samples

说明
----
* 类别体系（几类、谁排第几）由训练时的 config 决定，本工具只把**组名**翻译成 id；
  label_map.json 里的 label_names 仅供对照与记录，不参与计算。
* 未匹配到规则的组名默认写 -1（等价 Pointcept 的 ignore_index）；可用
  --unmatched error 改为直接报错。
* 组名匹配**顺序敏感**（先命中先用），规则顺序见 label_map.json 的 rules。

用法
----
  python pgd_to_training_sample.py --pgd a.pgd --out D:/ds/v1/samples
  python pgd_to_training_sample.py --pgd D:/pgd_dir --out D:/ds/v1/samples -r
  python pgd_to_training_sample.py --pgd a.pgd --out D:/ds/v1/samples --label-map my_map.json

  # 转换前先看组名（核对 label_map.json 的规则是否咬得住）
  python pgd_to_training_sample.py --pgd D:/pgd_dir --dump-groups

依赖：numpy。
"""

import argparse
import json
import os
import struct
import sys
from pathlib import Path

import numpy as np

MAGIC_PGD = b"PGD1"
# 当前最高版本（v2 = 装配分组段；v3 = 再含逐面类别 faceLabels）
PGD_VERSION = 3
# 兼容下限：v2 仍可读（faceLabels 为空，转换时回退「组名 → 规则」映射表）
MIN_PGD_VERSION = 2


# ---------------------------------------------------------------------------
#  .pgd（version 2）完整解析
# ---------------------------------------------------------------------------
def _tail_face_labels(buf, face_count):
    """从文件尾取 v3 的逐面类别：末尾是 count(==face_count) + face_count 个 int32。

    为什么要从尾部取：本文档的「固定偏移段」（points8192…rawFaceIndices）在实测文件上
    完全对得上，但它之后的邻接表/变换/方向/分组几段，各家版本写法不一致（实测某份 v3：
    邻接表每项 36 字节而非 32），按固定偏移读会算偏。而 v3 的 faceLabels 永远是最后一段，
    从尾部定位最稳，且它正是 v3 转换唯一需要的标签来源。
    """
    if face_count <= 0 or len(buf) < 4 + face_count * 4:
        return []
    count_at = len(buf) - (4 + face_count * 4)
    n, = struct.unpack_from("<i", buf, count_at)
    if n != face_count:
        return []
    return list(struct.unpack_from("<%di" % face_count, buf, count_at + 4))


def read_pgd(path):
    with open(path, "rb") as fp:
        buf = fp.read()

    if len(buf) < 12 or buf[:4] != MAGIC_PGD:
        raise ValueError("不是有效的 .pgd 文件（magic 不匹配）: %s" % path)

    off = 4
    version, = struct.unpack_from("<i", buf, off); off += 4
    if version < MIN_PGD_VERSION or version > PGD_VERSION:
        raise ValueError("不支持的 .pgd 版本: %d（支持 %d~%d）"
                         % (version, MIN_PGD_VERSION, PGD_VERSION))
    face_count, = struct.unpack_from("<i", buf, off); off += 4

    def read_i32():
        nonlocal off
        value, = struct.unpack_from("<i", buf, off); off += 4
        return value

    def vec3_array():
        nonlocal off
        n, = struct.unpack_from("<i", buf, off); off += 4
        arr = np.frombuffer(buf, dtype="<f4", count=n * 3, offset=off).reshape(n, 3)
        off += n * 12
        return np.array(arr)

    def i32_array():
        nonlocal off
        n, = struct.unpack_from("<i", buf, off); off += 4
        arr = np.frombuffer(buf, dtype="<i4", count=n, offset=off)
        off += n * 4
        return np.array(arr)

    def str_array():
        nonlocal off
        n, = struct.unpack_from("<i", buf, off); off += 4
        out = []
        for _ in range(n):
            length, = struct.unpack_from("<i", buf, off); off += 4
            text = buf[off:off + length].decode("utf-8", errors="replace")
            off += length
            out.append(text)
        return out

    def u8_array():
        nonlocal off
        n, = struct.unpack_from("<i", buf, off); off += 4
        arr = np.frombuffer(buf, dtype=np.uint8, count=n, offset=off)
        off += n
        return np.array(arr)

    data = {"face_count": face_count, "version": version}

    data["points8192"] = vec3_array()
    data["normals8192"] = vec3_array()
    data["faceIndices8192"] = i32_array()
    data["points2048"] = vec3_array()
    data["normals2048"] = vec3_array()
    data["faceIndices2048"] = i32_array()
    data["fpsIndices"] = i32_array()
    data["carrierPoints"] = vec3_array()
    data["carrierNormals"] = vec3_array()
    data["carrierFaceIndices"] = i32_array()
    data["directFaceCounts"] = i32_array()
    data["faceMeanNormals"] = vec3_array()
    data["superFaceIds"] = i32_array()
    data["rawPoints"] = vec3_array()
    data["rawFaceIndices"] = i32_array()

    # 邻接表：count + count × 32 字节
    adjacency_count = read_i32()
    off += adjacency_count * 32

    # 变换参数：center(12) + basis(36) + bboxCenter(12) + scaleFactor(4)
    off += 12 + 36 + 12 + 4

    # 方向信息：5×vec3 + 3×i32 + 6×f32 + 9×f32
    off += 5 * 12 + 3 * 4 + 6 * 4 + 9 * 4

    # 装配分组段（version 2 起）+ 逐面类别（version 3 起）
    #
    # v3 自带逐面类别，转换时优先用它（不需要组名），而 faceLabels 固化在文件末尾，
    # 所以这里直接"从尾部取"，不再依赖上面那几段的偏移（那些段的宽度因版本而异）。
    # v2 没有逐面类别，只能按「组名 → 规则」回退，仍走固定偏移。
    if version >= 3:
        data["faceGroupNames"] = []
        data["faceLabelConfirmed"] = []
        data["labelNames"] = []
        data["faceLabels"] = _tail_face_labels(buf, face_count)
    else:
        data["faceGroupNames"] = str_array()
        data["faceLabelConfirmed"] = u8_array()
        data["labelNames"] = str_array()
        data["faceLabels"] = []

    return data


# ---------------------------------------------------------------------------
#  组名 → 类别 id
# ---------------------------------------------------------------------------
def map_group_to_id(group, rules, unmatched_id):
    key = (group or "").strip().lower()
    if not key:
        return unmatched_id
    for rule in rules:
        token = str(rule.get("contains", "")).strip().lower()
        if token and token in key:
            return int(rule["id"])
    return unmatched_id


# ---------------------------------------------------------------------------
#  转换
# ---------------------------------------------------------------------------
def convert_one(pgd_path, out_dir, label_map, unmatched_mode):
    """把一个 .pgd 转成 <out_dir>/<样本名>.npz，返回统计信息。"""
    data = read_pgd(pgd_path)
    rules = label_map.get("rules", [])
    unmatched_id = int(label_map.get("unmatched_id", -1))

    face_count = int(data["face_count"])

    # 优先用 .pgd 自带的逐面类别（version 3 起）：导出时已跑过识别，标签就以它为准
    embedded = data.get("faceLabels")
    if embedded is None:
        embedded = []
    unmatched_groups = []
    if face_count > 0 and len(embedded) == face_count:
        label_of_face = np.asarray(embedded, dtype=np.int64)
        label_source = "embedded"
    else:
        # 回退：v2 老文件没有逐面类别，按「装配组名 → 规则」推算
        label_source = "label_map"
        groups = data["faceGroupNames"]
        if len(groups) != face_count:
            raise ValueError("faceGroupNames 长度(%d) 与 faceCount(%d) 不一致"
                             % (len(groups), face_count))

        label_of_face = np.empty(face_count, dtype=np.int64)
        for f in range(face_count):
            gid = map_group_to_id(groups[f], rules, unmatched_id)
            if gid == unmatched_id and (groups[f] or "").strip():
                unmatched_groups.append(groups[f])
                if unmatched_mode == "error":
                    raise ValueError("组名无法映射为类别 id: %r（规则未覆盖）" % groups[f])
            label_of_face[f] = gid

    face_idx = data["faceIndices2048"].astype(np.int64)
    n_points = int(face_idx.shape[0])
    if n_points == 0:
        raise ValueError("faceIndices2048 为空，样本无效")
    if face_idx.min() < 0 or face_idx.max() >= face_count:
        raise ValueError("faceIndices2048 越界（faceCount=%d）" % face_count)

    segment = label_of_face[face_idx]

    sample_name = Path(pgd_path).stem
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    out_file = out_root / (sample_name + ".npz")
    np.savez_compressed(
        out_file,
        coord=data["points2048"].astype(np.float32),
        normal=data["normals2048"].astype(np.float32),
        segment=segment.astype(np.int64),
        instance=face_idx.astype(np.int64),
    )

    # 统计：各类别点数（-1 为未匹配/忽略）
    stats = {}
    for value, count in zip(*np.unique(segment, return_counts=True)):
        stats[int(value)] = int(count)
    classes = sorted(k for k in stats if k >= 0)

    return {
        "sample": sample_name,
        "out_file": str(out_file),
        "points": n_points,
        "faces": face_count,
        "classes": classes,
        "label_counts": stats,
        "label_source": label_source,
        "unmatched_groups": sorted(set(unmatched_groups)),
    }


def collect_pgd(inputs, recursive):
    files = []
    for item in inputs:
        if os.path.isdir(item):
            walker = os.walk(item) if recursive else [(item, [], os.listdir(item))]
            for root, _dirs, names in walker:
                for name in names:
                    if name.lower().endswith(".pgd"):
                        files.append(os.path.join(root, name))
        elif os.path.isfile(item):
            files.append(item)
        else:
            print("[警告] 路径不存在，已跳过: %s" % item, file=sys.stderr)
    seen, unique = set(), []
    for f in files:
        key = os.path.abspath(f)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def main():
    default_map = str(Path(__file__).resolve().parent / "label_map.json")
    parser = argparse.ArgumentParser(
        description="把 .pgd(v2/v3) 转成 Pointcept 训练样本（每个样本一个 .npz）")
    parser.add_argument("--pgd", "-i", nargs="+", required=True,
                        help="一个或多个 .pgd 文件，或包含 .pgd 的目录")
    parser.add_argument("--out", "-o",
                        help="输出目录（通常是数据集版本的 samples/ 目录）")
    parser.add_argument("--label-map", default=default_map,
                        help="组名→类别映射表（默认同目录 label_map.json）")
    parser.add_argument("--unmatched", choices=("ignore", "error"), default="ignore",
                        help="组名未匹配时的行为：ignore 写 -1（默认）/ error 报错")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="递归扫描子目录（仅对目录输入生效）")
    parser.add_argument("--dump-groups", action="store_true",
                        help="体检：打印 .pgd 版本、是否自带逐面类别、组名（不做转换）")
    args = parser.parse_args()

    pgd_files = collect_pgd(args.pgd, args.recursive)
    if not pgd_files:
        print("[错误] 未找到任何 .pgd 文件", file=sys.stderr)
        return 2

    if args.dump_groups:
        for pgd_path in pgd_files:
            try:
                data = read_pgd(pgd_path)
            except (OSError, ValueError) as exc:
                print("[错误] %s：%s" % (os.path.basename(pgd_path), exc), file=sys.stderr)
                continue
            groups = sorted({str(g).strip() for g in data.get("faceGroupNames", [])
                             if str(g).strip()})
            embedded = data.get("faceLabels")
            if embedded is None:
                embedded = []

            print("%s  ——  .pgd v%d，%d 个超面，%d 个组名"
                  % (os.path.basename(pgd_path), int(data.get("version", 0)),
                     int(data.get("face_count", 0)), len(groups)))

            if len(embedded):
                counts = {}
                for value in embedded:
                    cid = int(value)
                    counts[cid] = counts.get(cid, 0) + 1
                names = data.get("labelNames") or []
                desc = ", ".join(
                    "%s=%d" % ((names[c] if 0 <= c < len(names) else "id%d" % c), counts[c])
                    for c in sorted(counts))
                print("    自带逐面类别：有（转换时直接采用，不需要 label_map.json）")
                print("    类别分布：%s" % desc)
            else:
                print("    自带逐面类别：无（v2 老文件，转换时按组名回退映射表）")

            print("    组名：")
            for group in groups:
                print("      %s" % group)
        return 0

    if not args.out:
        parser.error("--out 是必需的（除非只用 --dump-groups）")

    with open(args.label_map, "r", encoding="utf-8") as fp:
        label_map = json.load(fp)

    print("共 %d 个 .pgd 待转换，映射表 %s" % (len(pgd_files), args.label_map))
    ok, fail = 0, 0
    for pgd_path in pgd_files:
        try:
            result = convert_one(pgd_path, args.out, label_map, args.unmatched)
            ok += 1
            print("  [成功] %s  →  %s  (points=%d, faces=%d)"
                  % (os.path.basename(pgd_path), result["out_file"],
                     result["points"], result["faces"]))
            print("         标签来源: %s（%s）"
                  % (result["label_source"],
                     "文件自带 faceLabels" if result["label_source"] == "embedded"
                     else "label_map 映射表"))
            print("         类别点数: %s" % result["label_counts"])
            if result["unmatched_groups"]:
                print("         未匹配组名: %s" % result["unmatched_groups"])
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print("  [失败] %s : %s" % (pgd_path, exc), file=sys.stderr)

    print("完成：成功 %d，失败 %d" % (ok, fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
