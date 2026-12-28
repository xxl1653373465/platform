#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dataset_manager_server.py — GridStar 数据集仓库服务（TCP）

职责：
    在服务器上管理一个「数据集根目录」。分类是【三层相对路径】：

        <业务方向>/<领域>/<分类>

    与 WebUI（dataset_admin）的目录约定一致——WebUI 建好分类，GridStar 就能在
    下拉框里选到，并把几何文件传进同一个目录。GridStar 客户端只能
    【列举分类】与【上传文件到指定分类】，不能增删分类。

协议（文本行 + 裸字节，不依赖大小端细节）：
    请求 = 一行 UTF-8 JSON（以 '\n' 结尾）
           上传时，紧随其后的是 size 字节的原始文件内容
    响应 = 一行 UTF-8 JSON（以 '\n' 结尾）

    命令：
      {"cmd":"ping"}
          → {"ok":true}
      {"cmd":"list"}
          → {"ok":true,"root":"...","categories":["part-recognition/aircraft/机翼",...]}
      {"cmd":"upload","category":"part-recognition/aircraft/机翼","filename":"a.pgd","size":123}
          → {"ok":true,"saved":"part-recognition/aircraft/机翼/a.pgd","size":123}
      {"cmd":"convert","category":"part-recognition/aircraft/机翼","out":"/data/samples/plane"}
          → {"ok":true,"out":"...","stdout":"...","returncode":0}
          （把该分类目录下的 .pgd 批量转成 coord/normal/segment/instance 训练样本）

    category 是【相对数据集根的路径】（业务方向/领域/分类）；校验时会解析并确保
    落在根目录内、且该分类目录已存在。

    任何错误统一返回 {"ok":false,"error":"..."}

启动：
    python dataset_manager_server.py --root /data/gridstar_datasets --port 9010

依赖：仅 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import traceback
from pathlib import Path

MAX_HEADER_BYTES = 64 * 1024
MAX_UPLOAD_BYTES = 512 * 1024 * 1024
RECV_CHUNK = 64 * 1024

# 分类的层级约定：<业务方向>/<领域>/<分类>，固定三层（与 WebUI 一致）
CLASSIFICATION_DEPTH = 3


def parse_args():
    parser = argparse.ArgumentParser(description="GridStar dataset repository TCP server")
    parser.add_argument("--root", type=Path, required=True,
                        help="数据集根目录（一级子目录即分类）")
    parser.add_argument("--host", default="0.0.0.0", help="TCP 监听地址")
    parser.add_argument("--port", type=int, default=9010, help="TCP 监听端口")
    parser.add_argument("--max-bytes", type=int, default=MAX_UPLOAD_BYTES,
                        help="单次上传大小上限（字节）")
    return parser.parse_args()


# ---------------------------------------------------------------------------
#  目录与文件工具
# ---------------------------------------------------------------------------

def sorted_subdirs(parent: Path):
    """父目录下的非隐藏子目录，按名称排序。"""
    if not parent.is_dir():
        return []
    return sorted(
        (entry for entry in parent.iterdir()
         if entry.is_dir() and not entry.name.startswith(".")),
        key=lambda entry: entry.name,
    )


def list_classifications(root: Path):
    """返回所有分类的完整相对路径（业务方向/领域/分类），按名称排序。

    结构约定与 WebUI 一致：分类落在第三层。只认目录结构，不依赖元数据文件。
    """
    names = []
    for business in sorted_subdirs(root):
        for domain in sorted_subdirs(business):
            for classification in sorted_subdirs(domain):
                names.append("/".join((business.name, domain.name, classification.name)))
    names.sort()
    return names


def resolve_classification(root: Path, category: str):
    """把相对分类路径解析成 root 内的目录；越界、不存在或非法返回 None。

    必须恰好 CLASSIFICATION_DEPTH 层（业务方向/领域/分类）——单层的业务目录名
    不算分类，否则文件会落到错层（WebUI 就翻不到了）。
    """
    if not category:
        return None
    parts = [part for part in category.replace("\\", "/").split("/")
             if part not in ("", ".")]
    if len(parts) != CLASSIFICATION_DEPTH or any(part == ".." for part in parts):
        return None
    try:
        resolved = root.joinpath(*parts).resolve()
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_dir() else None


def safe_filename(name: str) -> str:
    """清洗上传文件名：只保留最后一段，拒绝路径穿越与空名。"""
    if not name:
        return ""
    # 统一分隔符后取 basename，杜绝 ..\..\ 之类
    normalized = name.replace("\\", "/")
    base = os.path.basename(normalized).strip()
    if base in ("", ".", ".."):
        return ""
    if "/" in base or "\\" in base:
        return ""
    return base


def unique_path(target: Path) -> Path:
    """目标已存在时追加 _1、_2 ... 避免覆盖。"""
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    index = 1
    while True:
        candidate = target.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


# ---------------------------------------------------------------------------
#  收发工具
# ---------------------------------------------------------------------------

def recv_line(conn, limit=MAX_HEADER_BYTES):
    """
    读到 '\n' 为止。返回 (line_bytes, leftover_bytes)；
    连接提前关闭且无数据时返回 (None, b"")。
    """
    buffer = bytearray()
    while True:
        chunk = conn.recv(RECV_CHUNK)
        if not chunk:
            if not buffer:
                return None, b""
            return bytes(buffer), b""
        newline = chunk.find(b"\n")
        if newline != -1:
            buffer.extend(chunk[:newline])
            return bytes(buffer), chunk[newline + 1:]
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise ValueError("header too long")


def drain_payload(conn, leftover, size, sink):
    """
    把 size 字节的负载读走：leftover 中剩余的先用掉，其余从 socket 读。
    sink 为 None 时丢弃，否则写入可写对象。
    """
    remaining = int(size)
    if leftover:
        take = leftover[:remaining]
        if sink is not None:
            sink.write(take)
        remaining -= len(take)
    while remaining > 0:
        chunk = conn.recv(min(RECV_CHUNK, remaining))
        if not chunk:
            raise ValueError("connection closed before payload complete")
        if sink is not None:
            sink.write(chunk)
        remaining -= len(chunk)


def send_json(conn, payload: dict):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    conn.sendall(data)


# ---------------------------------------------------------------------------
#  命令处理
# ---------------------------------------------------------------------------

def handle_upload(conn, req, leftover, root: Path, max_bytes: int):
    category = str(req.get("category", ""))
    filename = str(req.get("filename", ""))
    try:
        size = int(req.get("size", -1))
    except (TypeError, ValueError):
        size = -1

    # 分类必须已存在，且路径必须落在根目录内（GridStar 侧无创建权限）
    classification_dir = resolve_classification(root, category)
    if classification_dir is None:
        # 为让客户端能稳定读到错误响应，先把负载丢弃
        if 0 <= size <= max_bytes:
            try:
                drain_payload(conn, leftover, size, None)
            except Exception:
                pass
        send_json(conn, {"ok": False, "error": f"unknown category: {category!r}"})
        return

    name = safe_filename(filename)
    if not name:
        if 0 <= size <= max_bytes:
            try:
                drain_payload(conn, leftover, size, None)
            except Exception:
                pass
        send_json(conn, {"ok": False, "error": "invalid filename"})
        return

    if size < 0 or size > max_bytes:
        send_json(conn, {"ok": False, "error": f"invalid size: {size}"})
        return

    target = unique_path(classification_dir / name)
    with open(target, "wb") as handle:
        drain_payload(conn, leftover, size, handle)

    print(f"[server] saved {target} ({size} bytes)", flush=True)
    send_json(conn, {
        "ok": True,
        "saved": f"{category}/{target.name}",
        "size": size,
    })


def handle_convert(conn, req, root: Path):
    """把某分类目录下的 .pgd 批量转成训练样本（调 pgd_to_training_sample.py）。"""
    category = str(req.get("category", ""))
    classification_dir = resolve_classification(root, category)
    if classification_dir is None:
        send_json(conn, {"ok": False, "error": f"unknown category: {category!r}"})
        return

    script = Path(__file__).resolve().parent / "pgd_to_training_sample.py"
    if not script.is_file():
        send_json(conn, {"ok": False, "error": f"converter not found: {script.name}"})
        return

    out_root = str(req.get("out", "")).strip() or str(root / "_samples" / category)
    label_map = str(req.get("label_map", "")).strip()

    cmd = [sys.executable, str(script), "--pgd", str(classification_dir), "--out", out_root]
    if label_map:
        cmd += ["--label-map", label_map]
    if req.get("recursive"):
        cmd.append("--recursive")

    print(f"[server] convert {category} -> {out_root}", flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    send_json(conn, {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "out": out_root,
        "stdout": proc.stdout[-8000:],
        "stderr": proc.stderr[-4000:],
    })


def handle_client(conn, addr, root: Path, max_bytes: int):
    print(f"[server] connection from {addr}", flush=True)
    try:
        line, leftover = recv_line(conn)
        if line is None:
            return
        try:
            req = json.loads(line.decode("utf-8"))
        except Exception:
            send_json(conn, {"ok": False, "error": "invalid json header"})
            return
        if not isinstance(req, dict):
            send_json(conn, {"ok": False, "error": "header must be a json object"})
            return

        cmd = str(req.get("cmd", "")).lower()
        if cmd == "ping":
            send_json(conn, {"ok": True})
        elif cmd == "list":
            send_json(conn, {
                "ok": True,
                "root": str(root),
                "categories": list_classifications(root),
            })
        elif cmd == "upload":
            handle_upload(conn, req, leftover, root, max_bytes)
        elif cmd == "convert":
            handle_convert(conn, req, root)
        else:
            send_json(conn, {"ok": False, "error": f"unknown cmd: {cmd!r}"})
    except Exception as exc:
        print(f"[server] error handling {addr}: {type(exc).__name__}: {exc}", flush=True)
        traceback.print_exc()
        try:
            send_json(conn, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass
    finally:
        conn.close()


def main():
    args = parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        # 数据集根是明确的配置项，不存在就自动创建（建一个空目录无害，省去部署时手动 mkdir）
        try:
            root.mkdir(parents=True, exist_ok=True)
            print(f"[server] dataset root created: {root}", flush=True)
        except OSError as exc:
            raise SystemExit(
                f"[server] dataset root not found and cannot create: {root} ({exc})") from exc

    print(f"[server] dataset root = {root}", flush=True)
    print(f"[server] classifications = {list_classifications(root)}", flush=True)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(16)
    print(f"[server] listening on {args.host}:{args.port}", flush=True)

    try:
        while True:
            conn, addr = server.accept()
            worker = threading.Thread(
                target=handle_client,
                args=(conn, addr, root, args.max_bytes),
                daemon=True,
            )
            worker.start()
    except KeyboardInterrupt:
        print("\n[server] shutting down", flush=True)
    finally:
        server.close()


if __name__ == "__main__":
    main()
