#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dataset_admin 服务自测（真实端口 + urllib，纯标准库）。

起一个 app.py 子进程（临时数据集根当根），用 urllib 打一遍
「领域 -> 分类 -> 数据集 -> 目录树」的闭环，含正反用例与删除保护。

不依赖任何第三方包：测试与被测服务一样，只用标准库。

用法：
    python test_dataset_admin.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(tempfile.mkdtemp(prefix="gridstar-datasets-"))
BASE = ""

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


def section(title):
    print("\n%s" % title)


def enc(text):
    """路径段编码（分类名可能是中文）。"""
    return urllib.parse.quote(str(text), safe="")


def query(**kwargs):
    pairs = [(k, v) for k, v in kwargs.items() if v != ""]
    return ("?" + urllib.parse.urlencode(pairs)) if pairs else ""


def call(method, path, body=None):
    """返回 (status, payload)；4xx/5xx 不抛，便于断言。"""
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, (json.loads(raw) if raw else None)


def preflight(path):
    request = urllib.request.Request(BASE + path, method="OPTIONS")
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers)


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def start_service(port):
    env = dict(os.environ)
    env["GRIDSTAR_DATASETS_ROOT"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, str(HERE / "app.py"), "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(HERE), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    for _ in range(60):
        if proc.poll() is not None:
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            raise SystemExit("服务启动即退出：\n%s" % out)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return proc
        except OSError:
            time.sleep(0.1)
    proc.terminate()
    raise SystemExit("服务未能在 6 秒内起来")


def main():
    global BASE
    port = free_port()
    BASE = "http://127.0.0.1:%d" % port
    proc = start_service(port)
    try:
        print("数据集根：%s" % ROOT)
        print("服务地址：%s" % BASE)
        print("=" * 64)

        section("[1] 健康检查 / 同根自证")
        status, payload = call("GET", "/health")
        check("health 200", status, 200)
        check("health.root 指向本次临时根", payload.get("root"), str(ROOT))

        section("[1b] CORS（前端跨域直连要靠它）")
        status, headers = preflight("/domains")
        check("预检 204", status, 204)
        check("放开来源 *", headers.get("Access-Control-Allow-Origin"), "*")

        section("[2] 领域注册表：首次访问播种内置四领域")
        status, payload = call("GET", "/domains")
        check("domains 200", status, 200)
        check("播种 4 个内置领域",
              [d["id"] for d in payload["domains"]],
              ["aircraft", "aerospace", "missile", "common"])

        section("[3] 新建领域")
        status, payload = call("POST", "/domains", {"id": "engine", "name": "发动机", "desc": "自测"})
        check("create domain 200", status, 200)
        check("返回含新领域", "engine" in [d["id"] for d in payload["domains"]], True)

        section("[4] 领域反例")
        check("重复 id -> 409", call("POST", "/domains", {"id": "engine", "name": "x"})[0], 409)
        check("非法 id -> 400", call("POST", "/domains", {"id": "Bad ID", "name": "x"})[0], 400)
        check("缺名称 -> 400", call("POST", "/domains", {"id": "okid"})[0], 400)
        check("改名 200", call("PATCH", "/domains/engine", {"name": "发动机改"})[0], 200)
        check("改不存在 -> 404", call("PATCH", "/domains/nope", {"name": "x"})[0], 404)
        check("坏 JSON -> 400", call("POST", "/domains", None)[0], 400)

        section("[5] 目录树：业务 -> 领域 -> 分类")
        _, tree = call("GET", "/datasets/tree")
        check("3 个业务方向",
              [b["id"] for b in tree["businesses"]],
              ["part-recognition", "mesh-optimization", "topology-partition"])
        first = tree["businesses"][0]
        check("part-recognition 带 5 个领域（含新建）", len(first["domains"]), 5)
        check("领域无数据也展示（count=0）", first["domains"][0]["classification_count"], 0)

        section("[6] 分类")
        air = query(business="part-recognition", domain="aircraft")
        check("未开放业务建分类 -> 403",
              call("POST", "/classifications" + query(business="mesh-optimization", domain="aircraft"),
                   {"name": "x"})[0], 403)
        check("不存在领域 -> 404",
              call("POST", "/classifications" + query(business="part-recognition", domain="nope"),
                   {"name": "x"})[0], 404)
        status, payload = call("POST", "/classifications" + air, {"name": "机翼"})
        check("建分类 200", status, 200)
        check("返回分类名", payload.get("name"), "机翼")
        check("同名分类 -> 409", call("POST", "/classifications" + air, {"name": "机翼"})[0], 409)
        check("含斜杠非法名 -> 400", call("POST", "/classifications" + air, {"name": "a/b"})[0], 400)
        check("上跳名 .. -> 400", call("POST", "/classifications" + air, {"name": ".."})[0], 400)
        # 放一个原始几何文件，验证「几何文件」计数
        (ROOT / "part-recognition" / "aircraft" / "机翼" / "raw_1.pgd").write_bytes(b"pgd")
        status, payload = call("GET", "/classifications" + air)
        check("列分类 200", status, 200)
        check("分类数为 1", len(payload["classifications"]), 1)
        check("几何文件数为 1", payload["classifications"][0].get("geometry_count"), 1)
        check("不存在分类下列数据集 -> 404",
              call("GET", "/datasets" + query(business="part-recognition", domain="aircraft",
                                              classification="nope"))[0], 404)

        section("[7] 数据集")
        wing = query(business="part-recognition", domain="aircraft", classification="机翼")
        detail_url = "/datasets/part-recognition/aircraft/%s/ds1" % enc("机翼")
        check("分类不存在建数据集 -> 404",
              call("POST", "/datasets" + query(business="part-recognition", domain="aircraft",
                                               classification="nope"), {"name": "d"})[0], 404)
        status, payload = call("POST", "/datasets" + wing, {"name": "ds1", "desc": "首批样本"})
        check("建数据集 200", status, 200)
        check("版本为 v1", payload.get("version"), "v1")
        check("状态 draft", payload.get("status"), "draft")
        check("同名数据集 -> 409", call("POST", "/datasets" + wing, {"name": "ds1"})[0], 409)
        status, payload = call("GET", "/datasets" + wing)
        check("列数据集 200", status, 200)
        check("数据集数为 1", len(payload["datasets"]), 1)
        status, payload = call("GET", detail_url)
        check("数据集详情 200", status, 200)
        check("详情含 1 个版本", len(payload["versions"]), 1)
        check("删不存在数据集 -> 404",
              call("DELETE", "/datasets/part-recognition/aircraft/%s/nope" % enc("机翼"))[0], 404)

        section("[8] 删除保护")
        check("分类有数据集 -> 删分类 409",
              call("DELETE", "/classifications/part-recognition/aircraft/%s" % enc("机翼"))[0], 409)
        check("领域有分类 -> 删领域 409", call("DELETE", "/domains/aircraft")[0], 409)

        section("[9] 删除闭链：数据集 -> 文件 -> 分类 -> 领域")
        check("删数据集 200", call("DELETE", detail_url)[0], 200)
        check("再删同个 -> 404", call("DELETE", detail_url)[0], 404)
        _, payload = call("GET", "/datasets" + wing)
        check("删后数据集数为 0", len(payload["datasets"]), 0)
        check("分类下还有几何文件 -> 删分类 409",
              call("DELETE", "/classifications/part-recognition/aircraft/%s" % enc("机翼"))[0], 409)
        (ROOT / "part-recognition" / "aircraft" / "机翼" / "raw_1.pgd").unlink()
        check("清空后删分类 200",
              call("DELETE", "/classifications/part-recognition/aircraft/%s" % enc("机翼"))[0], 200)
        check("删无引用领域 200", call("DELETE", "/domains/engine")[0], 200)
        check("删不存在分类 -> 404",
              call("DELETE", "/classifications/part-recognition/aircraft/nope")[0], 404)

        print("\n" + "=" * 64)
        print("通过 %d / 失败 %d" % (_passed, _failed))
        return 0 if _failed == 0 else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
        print("临时根已清理：%s" % ROOT)
    sys.exit(code)
