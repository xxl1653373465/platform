#!/usr/bin/env python3
"""
pointcloud_inference_server_7class.py — PTv3 点云部件分割推理服务器（7 类版）

监听 TCP 端口，接收 C++ 客户端（SuperFacePointCloudProcessor）发来的
归一化点云 (points_2048 + normals_2048)，运行 PTv3 推理，
返回逐点概率 (numPoints × numClasses float32)。

【7 类版本 2026-09-02】
在 6 类 (nose/fuselage/vertical_tail/horizontal_tail/main_wing/engine) 基础上
新增第 7 类 tail（机尾/后段机身，label id=6）。相对 6 类版仅改两处：
  1. LABEL_NAMES 末尾追加 "tail" —— 响应头 numClasses 自动变为 7，
     概率矩阵自动变为 numPoints × 7，协议格式不变；
  2. MODEL_CFG num_classes=6 -> 7 —— 匹配 7 类训练权重 (seg_head 为 7 行)。
C++ 客户端注意：按响应头里的 numClasses（=7）解析概率矩阵；
第 7 列 (列索引 6) = tail。0~5 列的含义与 6 类版完全一致。

类别顺序（与训练 label_id_map.txt 一致）：
  0=nose 1=fuselage 2=vertical_tail 3=horizontal_tail 4=main_wing 5=engine 6=tail

协议（小端二进制）：
  请求：4字节 magic "PCL1" + 4字节 numPoints + numPoints×24字节 (x,y,z,nx,ny,nz float32)
  响应：4字节 magic "PCL1" + 4字节 numPoints + 4字节 numClasses + numPoints×numClasses×4字节

启动方式：
  python pointcloud_inference_server_7class.py \
      --model /path/to/model_best_7class.pth \
      --pointcept-root /path/to/Pointcept \
      --port 9008 \
      --device auto

依赖环境：infer conda 环境 (torch + pointcept)，与 6 类版相同
"""

from __future__ import annotations

import argparse
import copy
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np

MAGIC = b"PCL1"
LABEL_NAMES = (
    "nose",
    "fuselage",
    "vertical_tail",
    "horizontal_tail",
    "main_wing",
    "engine",
    "tail",
)

MODEL_CFG = dict(
    type="DefaultSegmentorV2",
    num_classes=7,
    backbone_out_channels=64,
    backbone=dict(
        type="PT-v3m2",
        in_channels=6,
        order=("z", "z-trans", "hilbert", "hilbert-trans"),
        stride=(2, 2, 2, 2),
        enc_depths=(3, 3, 3, 12, 3),
        enc_channels=(48, 96, 192, 384, 512),
        enc_num_head=(3, 6, 12, 24, 32),
        enc_patch_size=(1024, 1024, 1024, 1024, 1024),
        dec_depths=(2, 2, 2, 2),
        dec_channels=(64, 96, 192, 384),
        dec_num_head=(4, 6, 12, 24),
        dec_patch_size=(1024, 1024, 1024, 1024),
        mlp_ratio=4,
        qkv_bias=True,
        qk_scale=None,
        attn_drop=0.0,
        proj_drop=0.0,
        drop_path=0.3,
        shuffle_orders=True,
        pre_norm=True,
        enable_rpe=False,
        enable_flash=False,
        upcast_attention=False,
        upcast_softmax=False,
        traceable=False,
        mask_token=False,
        enc_mode=False,
        freeze_encoder=False,
    ),
    criteria=[
        dict(type="CrossEntropyLoss", loss_weight=1.0, ignore_index=-1),
        dict(type="LovaszLoss", mode="multiclass", loss_weight=1.0, ignore_index=-1),
    ],
    freeze_backbone=False,
)


def parse_args():
    parser = argparse.ArgumentParser(description="PTv3 point cloud inference TCP server (7-class)")
    parser.add_argument("--model", type=Path, required=True, help="Model checkpoint path (7-class)")
    parser.add_argument("--pointcept-root", type=Path, required=True, help="Pointcept code root")
    parser.add_argument("--port", type=int, default=9008, help="TCP listen port")
    parser.add_argument("--host", default="0.0.0.0", help="TCP listen host")
    parser.add_argument("--device", default="auto", help="auto, cuda, cuda:0, or cpu")
    parser.add_argument("--seed", type=int, default=20260715, help="Random seed for reproducibility")
    return parser.parse_args()


def load_model(args):
    """加载 PTv3 模型, 返回 (model, device, num_classes)"""
    import torch
    from pointcept.models import build_model

    if args.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(args.device)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but not available")

    model = build_model(copy.deepcopy(MODEL_CFG)).to(device)
    checkpoint = torch.load(Path(args.model).resolve(), map_location=device, weights_only=False)
    state_dict = checkpoint.get("state_dict", checkpoint)
    weights = {}
    for key, value in state_dict.items():
        weights[key[7:] if key.startswith("module.") else key] = value

    # 7 类守卫: checkpoint 的 seg_head 必须与 LABEL_NAMES 一致,
    # 防止误把 6 类旧权重传给本服务 (strict=True 会报形状不匹配, 这里给出更直白的提示)
    head_key = next((k for k in weights if k.endswith("seg_head.weight")), None)
    if head_key is not None and weights[head_key].shape[0] != len(LABEL_NAMES):
        raise RuntimeError(
            f"checkpoint seg_head has {weights[head_key].shape[0]} classes but this server "
            f"expects {len(LABEL_NAMES)} ({', '.join(LABEL_NAMES)}). "
            f"Point --model at the 7-class checkpoint (trained on segment_new.npy), "
            f"or use the 6-class server for the old model_best.pth."
        )

    model.load_state_dict(weights, strict=True)
    model.eval()

    torch.manual_seed(int(args.seed))
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(int(args.seed))

    num_classes = len(LABEL_NAMES)
    print(f"[server] model loaded on {device}, num_classes={num_classes}", flush=True)
    return model, device, num_classes


def run_inference(model, device, num_classes, points, normals):
    """
    对一组归一化点云运行 PTv3 推理。
    points:  (N, 3) float32 — 归一化坐标
    normals: (N, 3) float32 — 法向量
    返回: (N, num_classes) float32 概率
    """
    import torch
    import torch.nn.functional as functional
    from pointcept.datasets.transform import Collect, GridSample, NormalizeCoord, ToTensor

    n = len(points)
    if n == 0:
        return np.empty((0, num_classes), dtype=np.float32)

    normalize_coord = NormalizeCoord()
    normalized = normalize_coord({"coord": points.copy(), "normal": normals.copy()})

    voxelize = GridSample(
        grid_size=0.0005,
        hash_type="fnv",
        mode="test",
        return_grid_coord=True,
    )
    fragments = voxelize(normalized)
    to_tensor = ToTensor()
    collect = Collect(
        keys=("coord", "grid_coord", "index"),
        feat_keys=("coord", "normal"),
    )

    prob_sum = torch.zeros((n, num_classes), dtype=torch.float32, device=device)
    visit_count = torch.zeros((n, 1), dtype=torch.float32, device=device)

    with torch.no_grad():
        for fragment in fragments:
            input_dict = collect(to_tensor(fragment))
            for key, value in list(input_dict.items()):
                if isinstance(value, torch.Tensor):
                    input_dict[key] = value.to(device, non_blocking=True)
            index = input_dict["index"].long()
            logits = model(input_dict)["seg_logits"]
            probabilities = functional.softmax(logits.float(), dim=-1)
            prob_sum[index] += probabilities
            visit_count[index] += 1.0

    if torch.any(visit_count == 0):
        missing = int(torch.sum(visit_count == 0).item())
        print(f"[server] WARNING: {missing} points not covered by GridSample", flush=True)
        visit_count[visit_count == 0] = 1.0

    predicted_prob = (prob_sum / visit_count).detach().cpu().numpy().astype(np.float32)
    return predicted_prob


def recv_exact(conn, n):
    """从 socket 精确接收 n 字节"""
    data = bytearray()
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def handle_client(conn, addr, model, device, num_classes):
    """处理一个客户端连接"""
    print(f"[server] connection from {addr}", flush=True)
    try:
        # 读取头部: magic(4) + numPoints(4)
        header = recv_exact(conn, 8)
        if header is None or header[:4] != MAGIC:
            print(f"[server] invalid header from {addr}", flush=True)
            return

        num_points = struct.unpack("<i", header[4:8])[0]
        if num_points <= 0 or num_points > 100000:
            print(f"[server] invalid num_points={num_points} from {addr}", flush=True)
            return

        # 读取点云数据: numPoints × 6 × 4 字节
        body_size = num_points * 6 * 4
        body = recv_exact(conn, body_size)
        if body is None:
            print(f"[server] failed to receive body from {addr}", flush=True)
            return

        # 解析为 numpy 数组
        data = np.frombuffer(body, dtype=np.float32).reshape(num_points, 6)
        points = data[:, :3].copy()
        normals = data[:, 3:].copy()

        print(f"[server] received {num_points} points from {addr}", flush=True)

        # 推理
        t0 = time.perf_counter()
        probs = run_inference(model, device, num_classes, points, normals)
        elapsed = time.perf_counter() - t0
        print(f"[server] inference done in {elapsed:.3f}s for {addr}", flush=True)

        # 构建响应
        resp_header = MAGIC + struct.pack("<ii", num_points, num_classes)
        conn.sendall(resp_header)

        probs_bytes = probs.astype(np.float32).tobytes()
        conn.sendall(probs_bytes)

        print(f"[server] response sent to {addr}", flush=True)

    except Exception as exc:
        print(f"[server] error handling {addr}: {type(exc).__name__}: {exc}", flush=True)
    finally:
        conn.close()


def main():
    args = parse_args()

    # 将 Pointcept 加入 sys.path
    pointcept_root = Path(args.pointcept_root).resolve()
    for p in (pointcept_root, pointcept_root / "libs"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    # 加载模型
    model, device, num_classes = load_model(args)

    # 启动 TCP 服务器
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(5)
    print(f"[server] listening on {args.host}:{args.port}", flush=True)

    try:
        while True:
            conn, addr = server.accept()
            # 单线程处理（推理时 GPU 不适合并发）
            handle_client(conn, addr, model, device, num_classes)
    except KeyboardInterrupt:
        print("\n[server] shutting down", flush=True)
    finally:
        server.close()


if __name__ == "__main__":
    main()
