"""通用工具：原子写文件。

从 agent 的 session.py 里抽出这一条依赖（只保留 atomic_write 与其所需的
_open_exclusive），让数据集管理服务不必拖进整个 session 模块。
"""
import os


def _open_exclusive(directory: str):
    for index in range(10000):
        candidate = os.path.join(directory, ".tmp-%d-%d" % (os.getpid(), index))
        try:
            return os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY), candidate
        except FileExistsError:
            continue
    raise OSError("无法在 %s 内创建临时文件（文件名连续冲突）" % directory)


def atomic_write(path: str, data: str):
    """先写同目录临时文件，再 os.replace 覆盖——要么全是旧内容，要么全是新内容。"""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = _open_exclusive(directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
