#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_inference_client.py — 推理服务连通性/可用性测试（不需要 GridStar）。

按 PCL1 协议直连推理实例，发一批点、收逐点概率，打印类别分布与耗时。
用来确认「启用模型」起的实例真的能推理。

协议
  请求 = b"PCL1" + int32 numPoints + numPoints×6×float32（xyz + 法向）
  响应 = b"PCL1" + int32 numPoints + int32 numClasses + numPoints×numClasses×float32
  注意：一个连接只处理一次，所以每次请求都新开连接。

用法
  # ① 随机点：只验“服务活着、协议通、能算”
  python test_inference_client.py --host 127.0.0.1 --port 9008

  # ② 真实训练样本：能看“认得像不像”（机翼的点应落到 main_wing 之类）
  python test_inference_client.py --host 127.0.0.1 --port 9008 --npz <某个 sample.npz>

  找不到样本时：find <数据集或workspace根> -name '*.npz' 2>/dev/null | head
"""

import argparse
import random
import socket
import struct
import sys
import time

MAGIC = b"PCL1"


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("连接被服务端关闭（期望 %d 字节，实收 %d）" % (n, len(buf)))
        buf.extend(chunk)
    return bytes(buf)


def load_points(args):
    """返回 (points, source_desc)。points 为 [(x,y,z,nx,ny,nz), ...]。"""
    if args.npz:
        try:
            import numpy as np
        except ImportError:
            raise SystemExit("--npz 需要 numpy（在 infer 环境里跑即可）") from None
        data = np.load(args.npz)
        coord = data["coord"] if "coord" in data else data["points"]
        normal = data["normal"] if "normal" in data else None
        n = len(coord)
        use = min(n, args.points) if args.points else n
        pts = []
        for i in range(use):
            x, y, z = (float(v) for v in coord[i][:3])
            if normal is not None:
                nx, ny, nz = (float(v) for v in normal[i][:3])
            else:
                nx = ny = nz = 0.0
            pts.append((x, y, z, nx, ny, nz))
        return pts, "npz:%s（共 %d 点，取 %d）" % (args.npz, n, use)

    rnd = random.Random(args.seed)
    pts = []
    for _ in range(args.points):
        x, y, z = (rnd.uniform(-1.0, 1.0) for _ in range(3))
        nx, ny, nz = (rnd.uniform(-1.0, 1.0) for _ in range(3))
        norm = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
        pts.append((x, y, z, nx / norm, ny / norm, nz / norm))
    return pts, "随机点（seed=%d）" % args.seed


def one_round(host, port, payload, num_points, timeout):
    """发一次、收一次，返回 (numClasses, probs_list, elapsed)。"""
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        t0 = time.perf_counter()
        sock.sendall(payload)
        header = recv_exact(sock, 12)
        if header[:4] != MAGIC:
            raise ValueError("响应 magic 不对：%r" % header[:4])
        got_points, num_classes = struct.unpack("<ii", header[4:12])
        if got_points != num_points:
            raise ValueError("点数不一致：请求 %d，回应 %d" % (num_points, got_points))
        body = recv_exact(sock, num_points * num_classes * 4)
        elapsed = time.perf_counter() - t0
    probs = struct.unpack("<%df" % (num_points * num_classes), body)
    return num_classes, probs, elapsed


def main():
    ap = argparse.ArgumentParser(description="推理实例连通性/可用性测试")
    ap.add_argument("--host", default="127.0.0.1", help="推理服务地址")
    ap.add_argument("--port", type=int, default=9008, help="推理服务端口")
    ap.add_argument("--points", type=int, default=2048, help="发送点数（0 = npz 全量）")
    ap.add_argument("--repeat", type=int, default=3, help="重复次数（每次新连接）")
    ap.add_argument("--npz", default="", help="用真实训练样本代替随机点")
    ap.add_argument("--seed", type=int, default=1, help="随机点种子")
    ap.add_argument("--timeout", type=float, default=120.0, help="单次超时秒")
    args = ap.parse_args()

    pts, desc = load_points(args)
    num_points = len(pts)
    payload = (MAGIC + struct.pack("<i", num_points)
               + b"".join(struct.pack("<6f", *p) for p in pts))
    print("→ %s:%d" % (args.host, args.port))
    print("  数据：%s" % desc)
    print("  负载：%d 点，%.1f KB" % (num_points, len(payload) / 1024.0))

    try:
        times = []
        num_classes = 0
        for i in range(max(1, args.repeat)):
            num_classes, probs, elapsed = one_round(
                args.host, args.port, payload, num_points, args.timeout)
            times.append(elapsed)
            # 逐点 argmax，统计各类点数与平均置信度
            counts = [0] * num_classes
            conf_sum = [0.0] * num_classes
            for p in range(num_points):
                row = probs[p * num_classes:(p + 1) * num_classes]
                best = max(range(num_classes), key=lambda c: row[c])
                counts[best] += 1
                conf_sum[best] += row[best]
            summary = []
            for c in range(num_classes):
                if counts[c]:
                    summary.append("#%d:%d(%.2f)" % (c, counts[c], conf_sum[c] / counts[c]))
            print("  第 %d 次：类数=%d，耗时 %.3fs，逐点分类 %s"
                  % (i + 1, num_classes, elapsed, " ".join(summary)))
        print("  平均耗时 %.3fs —— 服务可用" % (sum(times) / len(times)))
        print("\n提示：随机点的分类结果没有意义，只说明“能算通”。")
        print("      要看“认得像不像”，用 --npz 喂真实训练样本。")
        return 0
    except Exception as exc:  # noqa: BLE001 - 测试脚本，把原因说清即可
        print("\n失败：%s: %s" % (type(exc).__name__, exc))
        print("排查：1) 实例起了吗  python port_manager.py status %d" % args.port)
        print("      2) 端口/防火墙对吗  3) 看日志 logs/inference_<领域>.log")
        return 1


if __name__ == "__main__":
    sys.exit(main())
