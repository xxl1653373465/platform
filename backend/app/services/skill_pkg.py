"""Skill 技能包文件系统管理服务：多文件/文件夹/ZIP 上传、目录树构建、安全读取与内置包自动关联。

设计边界
--------
- 上传的 Skill 包统一存放在 `DATA_DIR / "skills" / <skill_id>/`，与只读外部安装目录隔离；
- 严防路径穿越与 Zip Slip：所有相对路径统一校验并限制在目标技能目录内；
- 支持自动识别并关联 GridStarAgent / DeepAgent 磁盘中已有的内置 Skill 目录包
  （如 cfd-meshing-workflow、missile-cfd-meshing-workflow），不破坏用户手工改动；
- 同步产出 `steps_json.resources` 列表，确保智能体 `read_skill` / `read_skill_resource`
  与前端目录树浏览器共享同一份权威文件清单。
"""
from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from pathlib import Path

from ..core.config import BASE_DIR, DATA_DIR, GRIDSTAR_AGENT_ROOT, GS_ROOT, PLATFORM_ROOT
from ..core.errors import err
from ..core.security import safe_segment
from ..repo import tool_repo

SKILLS_DATA_DIR = DATA_DIR / "skills"
SKILLS_DATA_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py",
    ".sh", ".bat", ".ps1", ".toml", ".ini", ".cfg", ".xml", ".html", ".css", ".js",
}
MAX_FILES_PER_SKILL = 200
MAX_SINGLE_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_PACKAGE_BYTES = 20 * 1024 * 1024

BUILTIN_SKILL_ROOTS = (
    BASE_DIR / "builtin_skills",
    GRIDSTAR_AGENT_ROOT / "res" / "skills",
    GS_ROOT / "GridStar" / "res" / "skills",
    PLATFORM_ROOT.parent / "DeepAgent" / "skills",
)


def parse_skill_md(text: str) -> tuple[dict, str]:
    """解析 SKILL.md 的 YAML frontmatter（标准库实现，无额外依赖）。"""
    meta: dict = {}
    body = text or ""
    m = re.match(r"^\ufeff?---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", body, re.S)
    if m:
        body = body[m.end():]
        for line in m.group(1).splitlines():
            if ":" not in line or line.startswith(" "):
                continue
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in ("name", "description", "version", "trigger", "domain"):
                meta[k] = v
            elif k in ("tags", "keywords"):
                meta["tags"] = [x.strip() for x in re.split(r"[,，]", v) if x.strip()]
    return meta, body.strip()


def _sanitize_rel_path(raw: str) -> str:
    """把客户端上传的相对路径归一化为安全的 POSIX 相对路径；非法路径直接拒绝。"""
    s = (raw or "").replace("\\", "/").strip().lstrip("/")
    if not s or "\x00" in s or ":" in s:
        raise err("VALIDATION_ERROR", f"非法的文件路径：{raw}")
    parts = [p for p in s.split("/") if p and p != "."]
    if not parts or any(p == ".." or p.startswith(".") or p == "__pycache__" for p in parts):
        raise err("VALIDATION_ERROR", f"不允许的目录或相对路径：{raw}")
    return "/".join(parts)


_RESERVED_SUBDIRS = {"references", "reference", "doc", "docs", "scripts", "assets", "templates", "examples"}


def _strip_common_root(entries: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """仅当上传包带有单一顶层技能根文件夹（如 my-skill/SKILL.md + my-skill/references/a.md）时剥离该外层壳目录。

    不误剥 references/、doc/、scripts/ 等标准子目录，避免追加上传子目录文档时被错误压平到根目录。
    """
    if not entries:
        return entries
    split_parts = [p.split("/") for p, _ in entries]
    if not all(len(ps) >= 2 for ps in split_parts):
        return entries
    first = split_parts[0][0]
    if not all(ps[0] == first for ps in split_parts):
        return entries
    if first.lower() in _RESERVED_SUBDIRS:
        return entries
    has_nested_entry = any(len(ps) == 2 and ps[1] == "SKILL.md" for ps in split_parts)
    if has_nested_entry or len(entries) >= 2:
        return [("/".join(ps[1:]), data) for ps, (_, data) in zip(split_parts, entries)]
    return entries


def find_builtin_skill_md(skill_name: str) -> Path | None:
    """按 Skill 名称在受信任的内置技能根目录中查找对应 SKILL.md。"""
    name = (skill_name or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    for root in BUILTIN_SKILL_ROOTS:
        if not root.exists():
            continue
        direct = root / name / "SKILL.md"
        if direct.is_file():
            return direct
        for p in root.rglob("SKILL.md"):
            if p.parent.name == name:
                return p
    return None


def resolve_skill_dir(skill_id: str, skill_name: str = "", source_path: str = "") -> Path | None:
    """解析某 Skill 对应的磁盘目录（优先 DB source_path → 上传包目录 → 内置目录自动发现）。"""
    if source_path:
        p = Path(source_path)
        d = p.parent if p.suffix else p
        if d.is_dir():
            return d.resolve()
    up_dir = SKILLS_DATA_DIR / safe_segment(skill_id, label="skill_id")
    if up_dir.is_dir():
        return up_dir.resolve()
    if skill_name:
        md = find_builtin_skill_md(skill_name)
        if md:
            return md.parent.resolve()
    return None


def scan_skill_files(skill_dir: Path) -> list[dict]:
    """扫描技能包内全部可读文件，按「SKILL.md 置顶 + 相对路径字典序」返回元信息列表。"""
    if not skill_dir or not skill_dir.is_dir():
        return []
    out: list[dict] = []
    for f in sorted(skill_dir.rglob("*")):
        if not f.is_file():
            continue
        if f.suffix.lower() not in ALLOWED_EXTS:
            continue
        try:
            rel = f.relative_to(skill_dir).as_posix()
        except ValueError:
            continue
        parts = rel.split("/")
        if any(p.startswith(".") or p == "__pycache__" for p in parts):
            continue
        out.append({
            "path": rel,
            "name": f.name,
            "ext": f.suffix.lower(),
            "size": f.stat().st_size,
            "is_entry": rel == "SKILL.md",
        })
        if len(out) >= MAX_FILES_PER_SKILL:
            break
    out.sort(key=lambda x: (0 if x["is_entry"] else 1, x["path"].lower()))
    return out


def build_file_tree(files: list[dict]) -> list[dict]:
    """把平铺文件列表组装为前端可直接渲染的嵌套目录树（SKILL.md 置顶、文件夹优先于同级文件）。"""
    root: dict = {"children": {}, "files": []}
    for f in files:
        parts = f["path"].split("/")
        node = root
        cur_path = ""
        for folder in parts[:-1]:
            cur_path = f"{cur_path}/{folder}" if cur_path else folder
            node = node["children"].setdefault(folder, {"name": folder, "path": cur_path, "children": {}, "files": []})
        node["files"].append(f)

    def _serialize(node: dict, is_root: bool = False) -> list[dict]:
        items: list[dict] = []
        entry_files = [f for f in node["files"] if is_root and f.get("is_entry")]
        other_files = [f for f in node["files"] if not (is_root and f.get("is_entry"))]
        for f in entry_files:
            items.append({"kind": "file", **f})
        for dname in sorted(node["children"].keys(), key=str.lower):
            dnode = node["children"][dname]
            sub = _serialize(dnode, is_root=False)
            cnt = _count_files(sub)
            items.append({
                "kind": "dir",
                "name": dnode["name"],
                "path": dnode["path"],
                "count": cnt,
                "children": sub,
            })
        for f in sorted(other_files, key=lambda x: x["name"].lower()):
            items.append({"kind": "file", **f})
        return items

    def _count_files(nodes: list[dict]) -> int:
        n = 0
        for it in nodes:
            n += 1 if it["kind"] == "file" else _count_files(it.get("children") or [])
        return n

    return _serialize(root, is_root=True)


def list_resource_paths(skill_dir: Path) -> list[str]:
    """返回除 SKILL.md 外的资源相对路径列表（兼容智能体 read_skill_resource 渐进披露契约）。"""
    return [f["path"] for f in scan_skill_files(skill_dir) if not f["is_entry"]]


def _unpack_uploads(raw_files: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """解包上传条目：自动展开 .zip 压缩包并校验扩展名、单文件/总大小与安全路径。"""
    entries: list[tuple[str, bytes]] = []
    total_bytes = 0
    for raw_path, data in raw_files:
        if not raw_path:
            continue
        low = raw_path.lower()
        if low.endswith(".zip"):
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except Exception as exc:
                raise err("VALIDATION_ERROR", f"无法解析 ZIP 压缩包：{exc}") from None
            with zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    # 跳过 macOS 元数据与隐藏目录
                    norm = info.filename.replace("\\", "/")
                    parts = [p for p in norm.split("/") if p]
                    if not parts or any(p.startswith(".") or p in ("__MACOSX", "__pycache__") for p in parts):
                        continue
                    ext = Path(info.filename).suffix.lower()
                    if ext not in ALLOWED_EXTS:
                        continue
                    if info.file_size > MAX_SINGLE_FILE_BYTES:
                        raise err("VALIDATION_ERROR", f"包内文件过大（>2MB）：{info.filename}")
                    rel = _sanitize_rel_path(norm)
                    content = zf.read(info)
                    total_bytes += len(content)
                    if total_bytes > MAX_TOTAL_PACKAGE_BYTES:
                        raise err("VALIDATION_ERROR", "Skill 包总大小超过 20 MB 上限")
                    entries.append((rel, content))
        else:
            rel = _sanitize_rel_path(raw_path)
            ext = Path(rel).suffix.lower()
            if ext not in ALLOWED_EXTS:
                raise err("VALIDATION_ERROR", f"不支持的 Skill 文件类型（{ext or '无扩展名'}）：{rel}")
            if len(data) > MAX_SINGLE_FILE_BYTES:
                raise err("VALIDATION_ERROR", f"单文件超过 2 MB 上限：{rel}")
            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_PACKAGE_BYTES:
                raise err("VALIDATION_ERROR", "Skill 包总大小超过 20 MB 上限")
            entries.append((rel, data))
        if len(entries) > MAX_FILES_PER_SKILL:
            raise err("VALIDATION_ERROR", f"单 Skill 最多包含 {MAX_FILES_PER_SKILL} 个文件")
    if not entries:
        raise err("VALIDATION_ERROR", "未检测到可入库的 Skill 文本/文档文件（支持 .md/.txt/.json/.yaml/.py 等或 .zip）")
    return _strip_common_root(entries)


def write_skill_package(skill_id: str, raw_files: list[tuple[str, bytes]],
                        merge_existing_dir: Path | None = None) -> dict:
    """将上传的多文件/文件夹/ZIP 写入 `DATA_DIR/skills/<skill_id>/` 并提取入口 SKILL.md 元数据。"""
    entries = _unpack_uploads(raw_files)
    target_dir = (SKILLS_DATA_DIR / safe_segment(skill_id, label="skill_id")).resolve()
    if not target_dir.is_relative_to(SKILLS_DATA_DIR.resolve()):
        raise err("SCOPE_FORBIDDEN", "非法 Skill 存储目录")
    target_dir.mkdir(parents=True, exist_ok=True)
    # 若原 Skill 指向外部只读目录且正在追加文件，先完整拷贝到托管目录，绝不改动外部安装文件
    if merge_existing_dir and merge_existing_dir.is_dir() and merge_existing_dir.resolve() != target_dir:
        for f in scan_skill_files(merge_existing_dir):
            src = merge_existing_dir / f["path"]
            dst = target_dir / f["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.copy2(src, dst)

    for rel, data in entries:
        dst = (target_dir / rel).resolve()
        if not dst.is_relative_to(target_dir):
            raise err("SCOPE_FORBIDDEN", f"文件路径越出 Skill 目录：{rel}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)

    # 定位主入口文件：优先 SKILL.md，否则用第一个上传的 .md/.txt 作为主正文并生成 SKILL.md
    entry_md = target_dir / "SKILL.md"
    meta: dict = {}
    body = ""
    if entry_md.is_file():
        text = entry_md.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_skill_md(text)
    else:
        first_rel, first_bytes = entries[0]
        text = first_bytes.decode("utf-8", errors="replace")
        meta, body = parse_skill_md(text)
        if not meta.get("name"):
            meta["name"] = Path(first_rel).stem
        # 若只上传了普通文档但没有 SKILL.md，把第一份文档路径记为 source_path（不强造冗余文件）
        entry_md = target_dir / first_rel

    files = scan_skill_files(target_dir)
    resources = [f["path"] for f in files if not f["is_entry"]]
    return {
        "skill_dir": target_dir,
        "source_path": str(entry_md),
        "meta": meta,
        "content": body,
        "files": files,
        "resources": resources,
        "tree": build_file_tree(files),
        "uploaded_count": len(entries),
    }


def read_package_file(skill_id: str, rel_path: str, skill_row: dict | None = None) -> dict:
    """安全读取 Skill 目录包内任意文件（含主入口 SKILL.md 与子目录资源）。"""
    row = skill_row or tool_repo.get_skill(skill_id)
    if not row:
        raise err("NOT_FOUND", "Skill 不存在")
    base = resolve_skill_dir(skill_id, row.get("name", ""), row.get("source_path") or "")
    rel = (rel_path or "").replace("\\", "/").strip()
    if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel or "\x00" in rel:
        raise err("VALIDATION_ERROR", "非法的资源路径")
    # 兜底：无磁盘目录的手工 Skill 允许按 SKILL.md 读取其数据库正文
    if not base:
        if rel == "SKILL.md":
            content = row.get("content") or row.get("description") or ""
            return {
                "skill_id": skill_id, "path": "SKILL.md", "name": "SKILL.md",
                "ext": ".md", "size": len(content.encode("utf-8")),
                "lines": content.count("\n") + (1 if content else 0),
                "content": content,
            }
        raise err("NOT_FOUND", "该 Skill 无关联文件目录")
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise err("SCOPE_FORBIDDEN", "资源路径越出 Skill 目录") from None
    if not target.exists() or not target.is_file():
        raise err("NOT_FOUND", f"资源不存在：{rel}")
    size = target.stat().st_size
    if size > MAX_SINGLE_FILE_BYTES:
        raise err("VALIDATION_ERROR", "资源文件过大（>2MB）")
    content = target.read_text(encoding="utf-8", errors="replace")
    return {
        "skill_id": skill_id,
        "path": rel,
        "name": target.name,
        "ext": target.suffix.lower(),
        "size": size,
        "lines": content.count("\n") + (1 if content else 0),
        "content": content,
    }


def _sync_skill_db_after_fs(skill_id: str, row: dict, target_dir: Path, edited_rel: str = "") -> dict:
    """磁盘文件变更后同步回写 skill 表的 source_path / steps_json.resources / content。"""
    files = scan_skill_files(target_dir)
    resources = [f["path"] for f in files if not f["is_entry"]]
    entry_md = target_dir / "SKILL.md"
    if not entry_md.is_file() and files:
        entry_md = target_dir / files[0]["path"]
    old_steps: list = []
    try:
        parsed = json.loads(row.get("steps_json") or "[]")
        old_steps = parsed.get("steps", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    except Exception:
        old_steps = []
    steps_json = (
        json.dumps({"steps": old_steps, "resources": resources}, ensure_ascii=False)
        if resources else json.dumps(old_steps, ensure_ascii=False)
    )
    fields: dict = {
        "source_path": str(entry_md) if entry_md.is_file() else "",
        "steps_json": steps_json,
    }
    if row.get("source") == "manual":
        fields["source"] = "upload"
    if entry_md.is_file() and (not edited_rel or edited_rel == "SKILL.md" or entry_md.name == Path(edited_rel).name):
        text = entry_md.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_skill_md(text)
        if body or edited_rel == "SKILL.md":
            fields["content"] = body
        if meta.get("description") and edited_rel == "SKILL.md":
            fields["description"] = meta["description"]
        if meta.get("trigger") and edited_rel == "SKILL.md":
            fields["trigger"] = meta["trigger"]
    tool_repo.update_skill(skill_id, fields)
    return {
        "files": files,
        "resources": resources,
        "tree": build_file_tree(files),
        "source_path": str(target_dir),
    }


def _ensure_writable_dir(skill_id: str, row: dict) -> Path:
    """确保 Skill 在 DATA_DIR/skills/<skill_id>/ 拥有可写托管目录（内置/外部目录写时复制，绝不改动原目录）。"""
    target_dir = (SKILLS_DATA_DIR / safe_segment(skill_id, label="skill_id")).resolve()
    if not target_dir.is_relative_to(SKILLS_DATA_DIR.resolve()):
        raise err("SCOPE_FORBIDDEN", "非法 Skill 存储目录")
    target_dir.mkdir(parents=True, exist_ok=True)
    existing = resolve_skill_dir(skill_id, row.get("name", ""), row.get("source_path") or "")
    if existing and existing.is_dir() and existing.resolve() != target_dir:
        for f in scan_skill_files(existing):
            src = existing / f["path"]
            dst = target_dir / f["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.copy2(src, dst)
    elif not existing:
        # 纯手工 Skill 首次编辑文件时把 DB 正文物化为 SKILL.md
        entry = target_dir / "SKILL.md"
        if not entry.exists():
            entry.write_text(row.get("content") or row.get("description") or "", encoding="utf-8")
    return target_dir


def save_package_file(skill_id: str, rel_path: str, content: str, skill_row: dict | None = None) -> dict:
    """新建或编辑 Skill 包内指定文件并同步 DB；对外部内置目录执行写时复制。"""
    row = skill_row or tool_repo.get_skill(skill_id)
    if not row:
        raise err("NOT_FOUND", "Skill 不存在")
    rel = _sanitize_rel_path(rel_path)
    ext = Path(rel).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise err("VALIDATION_ERROR", f"不支持的 Skill 文件类型（{ext or '无扩展名'}）：{rel}")
    raw = (content or "").encode("utf-8")
    if len(raw) > MAX_SINGLE_FILE_BYTES:
        raise err("VALIDATION_ERROR", f"单文件超过 2 MB 上限：{rel}")
    target_dir = _ensure_writable_dir(skill_id, row)
    dst = (target_dir / rel).resolve()
    if not dst.is_relative_to(target_dir):
        raise err("SCOPE_FORBIDDEN", f"文件路径越出 Skill 目录：{rel}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(raw)
    synced = _sync_skill_db_after_fs(skill_id, row, target_dir, edited_rel=rel)
    text = content or ""
    return {
        "ok": True,
        "skill_id": skill_id,
        "file": {
            "skill_id": skill_id,
            "path": rel,
            "name": dst.name,
            "ext": ext,
            "size": len(raw),
            "lines": text.count("\n") + (1 if text else 0),
            "content": text,
        },
        "total_files": len(synced["files"]),
        **synced,
    }


def delete_package_file(skill_id: str, rel_path: str, skill_row: dict | None = None) -> dict:
    """删除 Skill 包内单个文件（禁止删除主文件 SKILL.md 或最后一个文件），并清理空子目录。"""
    row = skill_row or tool_repo.get_skill(skill_id)
    if not row:
        raise err("NOT_FOUND", "Skill 不存在")
    rel = _sanitize_rel_path(rel_path)
    if rel == "SKILL.md":
        raise err("VALIDATION_ERROR", "主文件 SKILL.md 不可删除；如需移除整个 Skill 请在卡片上点击删除")
    target_dir = _ensure_writable_dir(skill_id, row)
    dst = (target_dir / rel).resolve()
    if not dst.is_relative_to(target_dir):
        raise err("SCOPE_FORBIDDEN", f"文件路径越出 Skill 目录：{rel}")
    if not dst.exists() or not dst.is_file():
        raise err("NOT_FOUND", f"文件不存在：{rel}")
    cur_files = scan_skill_files(target_dir)
    if len(cur_files) <= 1:
        raise err("VALIDATION_ERROR", "Skill 包至少保留一个文件；如需移除整个 Skill 请在卡片上点击删除")
    dst.unlink()
    # 清理变空的父子目录（绝不删除 target_dir 自身）
    parent = dst.parent
    while parent != target_dir and parent.is_relative_to(target_dir):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent
    synced = _sync_skill_db_after_fs(skill_id, row, target_dir)
    return {
        "ok": True,
        "skill_id": skill_id,
        "deleted": rel,
        "total_files": len(synced["files"]),
        **synced,
    }


def cleanup_uploaded_dir(source_path: str | None) -> None:
    """删除托管上传的 Skill 目录（严格限定仅清理 DATA_DIR/skills 下目录，绝不碰外部目录）。"""
    if not source_path:
        return
    try:
        base = SKILLS_DATA_DIR.resolve()
        d = Path(source_path).resolve().parent
        if d != base and d.is_relative_to(base) and d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass


def sync_builtin_skill_packages() -> int:
    """启动时幂等关联内置 Skill 的真实磁盘目录（如 cfd-meshing-workflow / missile-cfd-meshing-workflow）。

    仅在 source_path 为空时补挂，并同步资源清单；已有正文不覆盖，仅正文为空时补填。
    """
    rows = tool_repo.discover_skills("", only_enabled=False)
    bound = 0
    for r in rows:
        if r.get("source_path") and Path(r["source_path"]).exists():
            continue
        md = find_builtin_skill_md(r.get("name") or "")
        if not md:
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
            meta, body = parse_skill_md(text)
            resources = list_resource_paths(md.parent)
            # 保留既有 steps
            existing_steps = []
            try:
                parsed = json.loads(r.get("steps_json") or "[]")
                existing_steps = parsed.get("steps", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
            except Exception:
                existing_steps = []
            steps_payload = {"steps": existing_steps or meta.get("steps") or [], "resources": resources}
            fields: dict = {
                "source_path": str(md),
                "source": "file",
                "steps_json": json.dumps(steps_payload, ensure_ascii=False),
            }
            if not (r.get("content") or "").strip() and body:
                fields["content"] = body
            if not (r.get("description") or "").strip() and meta.get("description"):
                fields["description"] = meta["description"]
            tool_repo.update_skill(r["skill_id"], fields)
            bound += 1
        except Exception:
            continue
    return bound
