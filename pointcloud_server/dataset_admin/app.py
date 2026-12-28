#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py — GridStar 数据集管理服务（HTTP）

职责：
    给 WebUI 数据集页用的 HTTP 后端：领域 / 分类 / 数据集的增删查。
    与 TCP 数据集仓库服务 dataset_manager_server.py 同根（同一个数据集根目录），
    WebUI 看到的与 GridStar 上传的是同一批文件。

    只认文件系统，不建索引库；样本文件不读进内存。

接口：
    GET    /health                                            → {"ok":true,"root":"..."}
    GET    /domains                                           → 领域注册表快照
    POST   /domains            body={"id","name","desc"?}     → 新建领域，返回新快照
    PATCH  /domains/{id}       body={"name"?,"desc"?,"order"?}→ 改名/描述/排序，返回新快照
    DELETE /domains/{id}                                      → 删除领域（有分类/数据集则 409）
    GET    /datasets/tree                                     → 业务 > 领域 > 分类（含数据集数）
    GET    /classifications?business=&domain=                 → 分类列表
    POST   /classifications?business=&domain=  body={"name"}  → 新建分类
    DELETE /classifications/{business}/{domain}/{name}        → 删除分类（有数据集则 409）
    GET    /datasets?business=&domain=&classification=        → 数据集列表
    POST   /datasets?...       body={"name","desc"?}          → 新建数据集
    GET    /datasets/{business}/{domain}/{classification}/{name}   → 数据集详情
    DELETE /datasets/{business}/{domain}/{classification}/{name}   → 删除数据集（含所有版本）

    错误统一 {"error":"..."}，状态码随错误类型（400/403/404/409/500）。

启动：
    GRIDSTAR_DATASETS_ROOT=/mnt/51T/tangwenzong/datasets \
    python app.py --host 0.0.0.0 --port 9012

依赖：仅 Python 标准库（服务器无网也照跑）。
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import dataset_store
import domain_store
from paths import DATASETS_DIR

MAX_BODY_BYTES = 1 * 1024 * 1024


def log(message):
    print(message, flush=True)


# ---------------------------------------------------------------------------
#  错误
# ---------------------------------------------------------------------------

class BadRequest(Exception):
    """请求体不合法；status 直接透传给 HTTP 层。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class NotFound(Exception):
    def __init__(self):
        super().__init__("接口不存在")
        self.message = "接口不存在"
        self.status = 404


# ---------------------------------------------------------------------------
#  路由：业务逻辑都在 dataset_store / domain_store 里
# ---------------------------------------------------------------------------

def handle_domains(method, seg, body):
    if len(seg) == 1:
        if method == "GET":
            return domain_store.list_domains()
        if method == "POST":
            domain_store.create_domain(body or {})
            return domain_store.list_domains()
    elif len(seg) == 2:
        domain_id = seg[1]
        if method == "PATCH":
            domain_store.update_domain(domain_id, body or {})
            return domain_store.list_domains()
        if method == "DELETE":
            # 服务器侧没有技能，这里只挡分类与数据集
            if dataset_store.count_classifications(domain_id):
                raise domain_store.DomainError("该领域下还有分类，先清空分类再删除", 409)
            if dataset_store.count_datasets(domain_id):
                raise domain_store.DomainError("该领域下还有数据集，先清空数据集再删除", 409)
            domain_store.delete_domain(domain_id)
            return domain_store.list_domains()
    raise NotFound()


def handle_classifications(method, seg, query, body):
    if len(seg) == 1:
        if method == "GET":
            return dataset_store.list_classifications(query("business"), query("domain"))
        if method == "POST":
            return dataset_store.create_classification(
                query("business"), query("domain"), body or {})
    elif len(seg) == 4 and method == "DELETE":
        return dataset_store.delete_classification(seg[1], seg[2], seg[3])
    raise NotFound()


def handle_datasets(method, seg, query, body):
    if seg == ["datasets", "tree"]:
        if method == "GET":
            return dataset_store.tree()
    elif len(seg) == 1:
        if method == "GET":
            return dataset_store.list_datasets(
                query("business"), query("domain"), query("classification"))
        if method == "POST":
            return dataset_store.create_dataset(
                query("business"), query("domain"), query("classification"), body or {})
    elif len(seg) == 5:
        business, domain, classification, name = seg[1], seg[2], seg[3], seg[4]
        if method == "GET":
            return dataset_store.dataset_detail(business, domain, classification, name)
        if method == "DELETE":
            return dataset_store.delete_dataset(business, domain, classification, name)
    raise NotFound()


def dispatch(method, path, read_body):
    parsed = urlparse(path)
    seg = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    params = parse_qs(parsed.query)

    def query(name):
        values = params.get(name)
        return values[0] if values else ""

    if method == "GET" and seg == ["health"]:
        return {"ok": True, "root": str(DATASETS_DIR)}

    body = read_body() if method in ("POST", "PATCH") else None

    if seg and seg[0] == "domains":
        return handle_domains(method, seg, body)
    if seg and seg[0] == "classifications":
        return handle_classifications(method, seg, query, body)
    if seg and seg[0] == "datasets":
        return handle_datasets(method, seg, query, body)

    raise NotFound()


# ---------------------------------------------------------------------------
#  HTTP 处理
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "GridStarDatasetAdmin/1.0"
    protocol_version = "HTTP/1.1"   # 每条响应都必须带准确的 Content-Length

    def log_message(self, fmt, *args):
        log("[admin] %s %s" % (self.address_string(), fmt % args))

    # --- 输出 ---
    def _cors(self):
        # 前端可能在别的源（本机 agent 或浏览器直开），放开跨域
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        requested = self.headers.get("Access-Control-Request-Headers")
        self.send_header("Access-Control-Allow-Headers", requested or "Content-Type")

    def _respond(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    # --- 输入 ---
    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return None
        if length > MAX_BODY_BYTES:
            raise BadRequest("请求体过大")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BadRequest("请求体不是合法 JSON") from None
        return data if isinstance(data, dict) else None

    # --- 分发 ---
    def _serve(self, method):
        try:
            self._respond(dispatch(method, self.path, self._read_body))
        except (dataset_store.DatasetError, domain_store.DomainError,
                BadRequest, NotFound) as exc:
            self._respond({"error": exc.message}, exc.status)
        except Exception as exc:  # noqa: BLE001 - 兜底成 500，别让连接静默断
            log("[admin] 处理 %s %s 失败: %r" % (method, self.path, exc))
            self._respond({"error": "服务内部错误：%s" % exc}, 500)

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")

    def do_PATCH(self):
        self._serve("PATCH")

    def do_DELETE(self):
        self._serve("DELETE")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description="GridStar dataset admin HTTP service")
    parser.add_argument("--host", default="0.0.0.0", help="HTTP 监听地址")
    parser.add_argument("--port", type=int, default=9012, help="HTTP 监听端口")
    args = parser.parse_args()

    log("[admin] dataset admin service")
    log("[admin] dataset root = %s" % DATASETS_DIR)
    log("[admin] listening on %s:%d" % (args.host, args.port))

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("\n[admin] shutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
