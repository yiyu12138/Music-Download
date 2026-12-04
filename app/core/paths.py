"""运行时目录与路径工具。"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_UNSAFE_NAME = re.compile(r'[\\/*?:"<>|\x00-\x1f]')


def data_dir() -> Path:
    return Path(os.environ.get("MM_DATA_DIR", "data")).resolve()


def ensure_dir(path: str | os.PathLike) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def sanitize_component(name: str, fallback: str = "未命名") -> str:
    """清洗目录/文件名中的非法字符。"""
    cleaned = _UNSAFE_NAME.sub("", str(name if name is not None else ""))
    cleaned = cleaned.strip().rstrip(". ")
    return cleaned or fallback


def atomic_write(path: str | os.PathLike, data: bytes, *, mode: int | None = None) -> None:
    """同目录 tmp + fsync + os.replace，避免写一半留下坏文件。"""
    target = Path(path)
    ensure_dir(target.parent)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, target)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def atomic_write_text(path: str | os.PathLike, text: str, *, encoding: str = "utf-8") -> None:
    atomic_write(path, text.encode(encoding))


def is_within(child: str | os.PathLike, parent: str | os.PathLike) -> bool:
    """child 是否位于 parent 内（解析符号链接后比较）。"""
    try:
        child_p = Path(child).resolve()
        parent_p = Path(parent).resolve()
        return child_p == parent_p or parent_p in child_p.parents
    except OSError:
        return False


def validate_user_path(path: str, *, must_exist: bool = False) -> Path:
    """校验用户填写的下载目录：绝对路径、无 ..、长度合理。"""
    raw = (path or "").strip()
    if not raw:
        raise ValueError("路径不能为空")
    if "\x00" in raw:
        raise ValueError("路径包含非法字符")
    p = Path(raw)
    if not p.is_absolute():
        raise ValueError("请填写绝对路径")
    if ".." in p.parts:
        raise ValueError("路径不能包含 ..")
    if must_exist and not p.is_dir():
        raise ValueError(f"目录不存在：{raw}")
    return p
