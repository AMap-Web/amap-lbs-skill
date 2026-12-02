"""Private local state and structured, credential-free errors."""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path


class SkillError(Exception):
    def __init__(self, code, message, *, details=None, retryable=False):
        super().__init__(message)
        self.code, self.message = str(code), str(message)
        self.details, self.retryable = details, retryable

    def as_dict(self):
        result = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.details is not None:
            result["details"] = self.details
        return result


def redact(value, secret=""):
    """Remove the known credential, without changing legitimate business fields."""
    if isinstance(value, dict):
        return {redact(k, secret): redact(v, secret) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secret) for v in value]
    if isinstance(value, str) and secret:
        return value.replace(secret, "[redacted]")
    return value


def contains_secret(value, secret):
    if not secret:
        return False
    if isinstance(value, dict):
        return any(contains_secret(k, secret) or contains_secret(v, secret) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(contains_secret(v, secret) for v in value)
    return isinstance(value, str) and secret in value


def read_json(path):
    def unique(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError("JSON 包含重复字段：" + key)
            data[key] = value
        return data
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("JSON 不接受 NaN/Infinity")))
    except (OSError, ValueError) as exc:
        raise SkillError("INVALID_FILE", "无法读取有效 JSON 文件", details={"path": str(path)}) from exc


def private_dir(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def write_json(path, data):
    path = Path(path)
    private_dir(path.parent)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_request_id(value):
    if not isinstance(value, str) or not 1 <= len(value.encode("utf-16-le")) // 2 <= 128:
        raise SkillError("INVALID_REQUEST_ID", "requestId 须为 1–128 个 UTF-16 字符")
    if any(c.isspace() or ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
        raise SkillError("INVALID_REQUEST_ID", "requestId 不得包含空白或控制字符")
    return value


@contextlib.contextmanager
def operation_lock(directory):
    """OS lock is released even if the process dies; no stale lock-file deletion."""
    private_dir(directory)
    path = Path(directory) / ".lock"
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            os.write(fd, b"0")
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise SkillError("OPERATION_BUSY", "该操作正在其他进程中执行") from exc
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SkillError("OPERATION_BUSY", "该操作正在其他进程中执行") from exc
        yield
    finally:
        os.close(fd)


def operation_directory(root, operation_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", operation_id):
        raise SkillError("INVALID_OPERATION", "无效的 operation_id")
    return Path(root).expanduser().resolve() / operation_id
