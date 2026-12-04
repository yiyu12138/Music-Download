"""日志：环形缓冲 + 滚动文件 + stdout/stderr 接管。"""

from __future__ import annotations

import collections
import logging
import logging.handlers
import re
import sys
import threading
import time
from pathlib import Path

MAX_RECORDS = 5000

_records: collections.deque[dict] = collections.deque(maxlen=MAX_RECORDS)
_lock = threading.Lock()
_seq = 0
_installed = False
_orig_stdout = sys.stdout
_orig_stderr = sys.stderr


_TOKEN_RE = re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+")


class RedactFilter(logging.Filter):
    """把 Telegram bot token 之类的 URL 凭证替换成 ***。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            redacted = _TOKEN_RE.sub("/bot***", message)
            if redacted != message:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def _add(message: str, level: str = "INFO", source: str = "app") -> None:
    global _seq
    message = (message or "").rstrip("\n")
    if not message.strip():
        return
    with _lock:
        _seq += 1
        _records.append(
            {
                "seq": _seq,
                "ts": time.time(),
                "level": level.upper(),
                "source": source,
                "message": message,
            }
        )


class _TeeStream:
    def __init__(self, stream, level: str, source: str):
        self._stream = stream
        self._level = level
        self._source = source
        self._buf = ""
        self._buf_lock = threading.Lock()

    def write(self, data):
        if not data:
            return 0
        try:
            self._stream.write(data)
        except Exception:
            pass
        with self._buf_lock:
            self._buf += data
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                _add(line, self._level, self._source)
        return len(data)

    def flush(self):
        try:
            self._stream.flush()
        except Exception:
            pass
        with self._buf_lock:
            if self._buf:
                _add(self._buf, self._level, self._source)
                self._buf = ""

    def __getattr__(self, name):
        return getattr(self._stream, name)


class RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            _add(self.format(record), record.levelname, record.name)
        except Exception:
            pass


def install(stdout_tee: bool = True) -> None:
    global _installed
    if _installed:
        return
    _installed = True
    if stdout_tee:
        sys.stdout = _TeeStream(_orig_stdout, "INFO", "stdout")
        sys.stderr = _TeeStream(_orig_stderr, "ERROR", "stderr")
    _add("日志采集已启动", "INFO", "logging")


def setup(data_dir: Path, level: str = "INFO") -> None:
    install()
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    # 避免重复添加
    if any(isinstance(h, RingHandler) for h in root.handlers):
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    redact = RedactFilter()
    ring = RingHandler()
    ring.setFormatter(fmt)
    ring.addFilter(redact)
    root.addHandler(ring)
    console = logging.StreamHandler(_orig_stdout)
    console.setFormatter(fmt)
    console.addFilter(redact)
    root.addHandler(console)
    log_dir = Path(data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "app.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    file_handler.addFilter(redact)
    root.addHandler(file_handler)
    # 避免 httpx 在 INFO 级别打印带 token 的 Telegram URL
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get_logs(after: int = 0, limit: int = 500, level: str = "") -> dict:
    with _lock:
        items = [r for r in _records if (not after or r["seq"] > after)]
        if level:
            wanted = {x.upper() for x in level.split(",") if x}
            items = [r for r in items if r["level"] in wanted or (("WARN" in wanted) and r["level"] == "WARNING")]
        if limit and limit > 0:
            items = items[-limit:]
        return {
            "logs": items,
            "last_seq": _records[-1]["seq"] if _records else 0,
            "first_seq": _records[0]["seq"] if _records else 0,
            "kept": len(_records),
            "max_records": MAX_RECORDS,
        }


def clear() -> int:
    with _lock:
        count = len(_records)
        _records.clear()
    return count
