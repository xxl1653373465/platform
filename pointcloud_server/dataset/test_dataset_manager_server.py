#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dataset_manager_server.py 自测（真实端口 + 标准库 socket）。

起一个临时数据集根（造出「业务方向 / 领域 / 分类」三层），验证：
  - list 返回分类的完整相对路径；散落在业务层的杂文件不进列表
  - upload 用多级 category 能落对位置
  - 单层 category（业务目录名）、路径穿越、不存在的分类，一律被拒
  - convert 对不存在的分类被拒

不依赖任何第三方包。

用法：
    python test_dataset_manager_server.py
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = 19010
ROOT = Path(tempfile.mkdtemp(prefix="gs-tcp-server-"))
CLASSIFICATION = "part-recognition/aircraft/\u6d4b\u8bd5"

proc = None
_passed = 0
_failed = 0


def check(name, got, want):
    global _passed, _failed
    if got == want:
        _passed += 1
        print("  [ok]   %s" % name)
    else:
        _failed += 1
        print("  [FAIL] %s  期望=%r 实际=%r" % (name, want, got))


def wait_port():
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.3).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def send(payload, blob=b""):
    sock = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    sock.sendall(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n" + blob)
    buffer = b""
    while not buffer.endswith(b"\n"):
        chunk = sock.recv(65536)
        if not chunk:
            break
        buffer += chunk
    sock.close()
    return json.loads(buffer.decode("utf-8"))


def main():
    global proc
    # 造结构：一个合法分类、一个空领域、一个散落在业务层的杂文件
    (ROOT / "part-recognition" / "aircraft" / "\u6d4b\u8bd5").mkdir(parents=True)
    (ROOT / "part-recognition" / "aerospace").mkdir(parents=True)
    (ROOT / "part-recognition" / "junk.pgd").write_bytes(b"junk")

    proc = subprocess.Popen(
        [sys.executable, str(HERE / "dataset_manager_server.py"),
         "--root", str(ROOT), "--port", str(PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    if not wait_port():
        out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
        raise SystemExit("服务未起来：\n%s" % out)

    print("数据集根：%s" % ROOT)
    print("=" * 64)

    print("\n[1] list：分类的完整相对路径")
    result = send({"cmd": "list"})
    check("list 返回三层相对路径", result["categories"], [CLASSIFICATION])
    check("业务层的杂文件不进列表", "part-recognition/junk.pgd" in result["categories"], False)
    check("空领域（无分类）不列出", "part-recognition/aerospace" in result["categories"], False)

    print("\n[2] upload：多级 category 落对位置")
    result = send({"cmd": "upload", "category": CLASSIFICATION,
                   "filename": "a.pgd", "size": 3}, b"abc")
    check("上传成功", result.get("ok"), True)
    check("saved 是完整相对路径", result.get("saved"), CLASSIFICATION + "/a.pgd")
    check("文件真的落在分类目录里",
          (ROOT / "part-recognition" / "aircraft" / "\u6d4b\u8bd5" / "a.pgd").is_file(), True)

    print("\n[3] 拒绝：不许落到错层 / 越界 / 不存在的分类")
    check("单层 category（业务目录名）被拒",
          send({"cmd": "upload", "category": "part-recognition",
                "filename": "b.pgd", "size": 3}, b"abc").get("ok"), False)
    check("路径穿越被拒",
          send({"cmd": "upload", "category": "../evil",
                "filename": "c.pgd", "size": 3}, b"abc").get("ok"), False)
    check("不存在的分类被拒",
          send({"cmd": "upload", "category": "part-recognition/aircraft/nope",
                "filename": "d.pgd", "size": 3}, b"abc").get("ok"), False)
    check("convert 对不存在的分类被拒",
          send({"cmd": "convert", "category": "part-recognition/aircraft/nope"}).get("ok"), False)

    print("\n" + "=" * 64)
    print("通过 %d / 失败 %d" % (_passed, _failed))
    return 0 if _failed == 0 else 1


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(ROOT, ignore_errors=True)
        print("临时根已清理：%s" % ROOT)
    sys.exit(code)
