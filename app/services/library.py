"""本地曲库：目录索引、去重、音质识别、路径规则。"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass

from app.core.config import ConfigManager
from app.core.paths import sanitize_component

AUDIO_EXTENSIONS = {
    ".flac",
    ".mp3",
    ".m4a",
    ".ogg",
    ".acc",
    ".aac",
    ".wav",
    ".ape",
    ".wma",
    ".mp4",
    ".mka",
}

QUALITY_FILENAME_KEYWORDS = {
    "MASTER": "臻品母带",
    "ATMOS": "臻品全景声",
    "FLAC": "SQ无损音质",
    "OGG_640": "极高音质",
    "OGG_320": "HQ高品音质",
    "MP3_320": "HQ较高音质",
    "ACC_192": "较高音质",
    "OGG_192": "标准音质",
    "MP3_128": "标准音质",
    "ACC_96": "流畅音质",
    "OGG_96": "流畅音质",
    "ACC_48": "超低音质",
    "SQ": "SQ无损音质",
    "HQ": "HQ高品音质",
}
EXT_QUALITY_HINT = {
    ".flac": "无损 (FLAC)",
    ".mp3": "MP3 格式",
    ".m4a": "ACC/M4A 格式",
    ".ogg": "OGG 格式",
    ".wav": "WAV 格式",
    ".ape": "APE 格式",
}
UNKNOWN_QUALITY = "未知音质"


def human_size(num_bytes) -> str:
    try:
        size = float(num_bytes)
    except (TypeError, ValueError):
        return "未知大小"
    if size < 0:
        return "未知大小"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _clean(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "", str(name if name is not None else "")).rstrip()


def _norm(name: str) -> str:
    """NFKC + 去空白/常用分隔符，避免全角字符、空格差异导致漏匹配。"""
    text = unicodedata.normalize("NFKC", str(name if name is not None else ""))
    text = _clean(text).lower()
    return re.sub(r"[\s,，、&＆;；/\\|·・_]+", "", text)


# 「歌名 - 歌手」的分隔符：ASCII 连字符要求两侧有空格，避免拆坏 Dum-Dum 这类歌名；
# 全角/长短破折号不常见于歌名，可以直接作为分隔。
_NAME_SPLIT = re.compile(r"\s+[-–—－]\s+|\s*[–—－]\s*")
_ARTIST_SPLIT = re.compile(r"[,，、&＆/;；+]|\s(?:feat\.?|ft\.?|with|vs\.?|x)\s", re.IGNORECASE)
_BRACKETS = re.compile(r"[\(（\[【].*?[\)）\]】]")


@dataclass(frozen=True)
class SongKey:
    title: str
    artists: frozenset[str]
    full: str


def parse_song_name(value: str) -> SongKey:
    """把「歌名 - 歌手1、歌手2」拆成结构化 key；没有歌手时 artists 为空。"""
    raw = str(value if value is not None else "").strip()
    match = _NAME_SPLIT.search(raw)
    if match:
        title_raw, artist_raw = raw[: match.start()], raw[match.end():]
    else:
        title_raw, artist_raw = raw, ""
    artists = frozenset(
        key
        for key in (_norm(part) for part in _ARTIST_SPLIT.split(_BRACKETS.sub(" ", artist_raw)))
        if key
    )
    return SongKey(title=_norm(title_raw), artists=artists, full=_norm(raw))


def _title_of(name: str) -> str:
    return parse_song_name(name).title


def same_song_name(a: str, b: str) -> bool:
    """同一首歌判定（用于替换旧文件）：全名相同，或歌名相同且歌手有交集。

    任何一方缺少歌手信息时不做删除判定，宁可留重复文件，也不误删另一位歌手的歌。
    """
    left, right = parse_song_name(a), parse_song_name(b)
    if left.full and left.full == right.full:
        return True
    if not left.title or left.title != right.title:
        return False
    return bool(left.artists and right.artists and left.artists & right.artists)


def quality_from_filename(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0].upper()
    for keyword, quality in QUALITY_FILENAME_KEYWORDS.items():
        if keyword in stem:
            return quality
    return UNKNOWN_QUALITY


def quality_for_file(path: str) -> str:
    quality = quality_from_filename(path)
    if quality != UNKNOWN_QUALITY:
        return quality
    return EXT_QUALITY_HINT.get(os.path.splitext(path)[1].lower(), UNKNOWN_QUALITY)


def describe_file(path: str) -> dict:
    basename = os.path.basename(path)
    stem, ext = os.path.splitext(basename)
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    return {
        "filename": basename,
        "basename": stem,
        "path": path,
        "size": size,
        "extension": ext.lstrip("."),
        "quality": quality_for_file(path),
    }


def iter_audio_files(directory: str, recursive: bool = True) -> Iterator[str]:
    if not directory or not os.path.isdir(directory):
        return
    if recursive:
        for root, dirs, files in os.walk(directory):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for filename in files:
                if filename.startswith("."):
                    continue
                if os.path.splitext(filename)[1].lower() in AUDIO_EXTENSIONS:
                    yield os.path.join(root, filename)
    else:
        for filename in os.listdir(directory):
            if filename.startswith("."):
                continue
            if os.path.splitext(filename)[1].lower() in AUDIO_EXTENSIONS:
                yield os.path.join(directory, filename)


class DirIndex:
    def __init__(self, directory: str, recursive: bool = True):
        self.directory = directory
        self.by_norm: dict[str, str] = {}
        self.by_title: dict[str, list[tuple[str, frozenset[str]]]] = {}
        for path in iter_audio_files(directory, recursive=recursive):
            stem = os.path.splitext(os.path.basename(path))[0]
            key = parse_song_name(stem)
            if key.full and key.full not in self.by_norm:
                self.by_norm[key.full] = path
            if key.title:
                self.by_title.setdefault(key.title, []).append((path, key.artists))

    def __len__(self) -> int:
        return len(self.by_norm)

    def find(self, display_name: str) -> str | None:
        """查找本地文件：先全名精确，再歌名 + 歌手交集，最后才允许唯一歌名兜底。"""
        if not display_name:
            return None
        key = parse_song_name(display_name)
        if key.full and key.full in self.by_norm:
            return self.by_norm[key.full]
        candidates = self.by_title.get(key.title) or []
        if not candidates:
            return None
        if key.artists:
            for path, artists in candidates:
                if artists and artists & key.artists:
                    return path
            # 老文件只写了歌名、没有歌手信息：只有目录里唯一一首同名歌时才敢认
            anonymous = [path for path, artists in candidates if not artists]
            if len(candidates) == 1 and anonymous:
                return anonymous[0]
            return None
        # 查询本身没有歌手信息（例如只按歌名搜本地）：多个同名候选时不做猜测
        if len(candidates) == 1:
            return candidates[0][0]
        return None


class Library:
    """目录索引带 30s 缓存；扫描在 worker 线程执行，不阻塞事件循环。"""

    def __init__(self, config: ConfigManager) -> None:
        self.config = config
        self._cache: dict[str, tuple[float, DirIndex]] = {}
        self._lock = threading.Lock()
        self._ttl = 30.0

    def invalidate(self, directory: str | None = None) -> None:
        with self._lock:
            if directory:
                self._cache.pop(os.path.normpath(directory), None)
            else:
                self._cache.clear()

    def _index_sync(self, directory: str) -> DirIndex:
        key = os.path.normpath(directory)
        now = time.time()
        with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] < self._ttl:
                return cached[1]
        index = DirIndex(directory)
        with self._lock:
            self._cache[key] = (now, index)
        return index

    async def index(self, directory: str) -> DirIndex:
        return await asyncio.to_thread(self._index_sync, directory)

    async def find(self, directory: str, display_name: str) -> dict | None:
        if not directory or not display_name or not os.path.isdir(directory):
            return None
        index = await self.index(directory)
        path = await asyncio.to_thread(index.find, display_name)
        return describe_file(path) if path else None

    async def count(self, directory: str) -> int:
        if not directory or not os.path.isdir(directory):
            return 0
        index = await self.index(directory)
        return len(index)

    # ---------- 目录规则 ----------
    def downloads_root(self) -> str:
        root = self.config.get("download.downloads_root", "")
        if not root:
            default_dir = self.config.get("download.default_dir", "")
            root = os.path.dirname(default_dir) if default_dir else "downloads"
        return root

    def default_song_dir(self) -> str:
        return self.config.get("download.default_dir", "") or "downloads/save"

    def playlist_subfolder(self) -> bool:
        return bool(self.config.get("download.playlist_subfolder", True))

    def default_playlist_dir(self, title: str, playlist_id: str = "") -> str:
        if not self.playlist_subfolder():
            return self.downloads_root()
        name = sanitize_component(title) if title else f"歌单 {playlist_id}"
        return os.path.join(self.downloads_root(), name)

    def playlist_date_folder_enabled(self) -> bool:
        return bool(self.config.get("download.playlist_date_folder", False))

    @staticmethod
    def date_folder_name(ts: float | None = None) -> str:
        return time.strftime("%y%m%d", time.localtime(ts))

    def resolve_target_dir(
        self,
        base_dir: str = "",
        playlist_mode: bool = False,
        date_folder: bool | None = None,
        ts: float | None = None,
    ) -> str:
        base_dir = base_dir or self.default_song_dir()
        if not playlist_mode:
            return base_dir
        enabled = self.playlist_date_folder_enabled() if date_folder is None else bool(date_folder)
        if enabled:
            return os.path.join(base_dir, self.date_folder_name(ts))
        return base_dir

    def resolve_scan_dir(self, base_dir: str = "", target_dir: str = "", playlist_mode: bool = False) -> str:
        if playlist_mode and base_dir:
            return base_dir
        return target_dir or base_dir or self.default_song_dir()

    async def count_library(self) -> int:
        return await self.count(self.downloads_root())
