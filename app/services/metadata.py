"""元数据审计、刷新与手动编辑。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.paths import is_within
from app.providers.base import Track
from app.providers.registry import ProviderRegistry
from app.repositories.tasks import TaskRepo
from app.services.library import Library, iter_audio_files
from app.services.tagging import write_cover_sidecar_async, write_lrc_async, write_tags

logger = logging.getLogger(__name__)

ISSUE_LABELS = {
    "album_empty": "专辑为空",
    "albumartist_empty": "专辑艺人为空",
    "date_empty": "发行日期为空",
    "track_invalid": "曲目号无效",
    "no_cover": "没有封面",
    "suspect_cover": "可疑占位封面",
}
EMPTY_ALBUM_VALUES = {"", "none", "null", "unknown", "[unknown album]"}


def _first(tags: dict, key: str) -> str:
    value = tags.get(key)
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value)


def _cover_info(data: bytes | None) -> tuple[int, int, str]:
    if not data:
        return 0, 0, ""
    return 1, len(data), hashlib.md5(data).hexdigest()


def read_tags(path: str) -> dict[str, Any]:
    """读取音频标签，统一成审计需要的字段。"""
    ext = os.path.splitext(path)[1].lower()
    info: dict[str, Any] = {
        "title": "",
        "artist": "",
        "album": "",
        "albumartist": "",
        "date": "",
        "tracknumber": "",
        "tracktotal": "",
        "discnumber": "",
        "disctotal": "",
        "cover_count": 0,
        "cover_size": 0,
        "cover_md5": "",
    }
    try:
        if ext == ".flac":
            audio = FLAC(path)
            tags = audio.tags or {}
            for key in ("title", "artist", "album", "albumartist", "date", "tracknumber", "tracktotal", "discnumber", "disctotal"):
                info[key] = _first(tags, key)
            if audio.pictures:
                info["cover_count"], info["cover_size"], info["cover_md5"] = _cover_info(audio.pictures[0].data)
        elif ext == ".mp3":
            audio = ID3(path)

            def frame(name: str) -> str:
                item = audio.get(name)
                text = getattr(item, "text", None)
                return str(text[0]) if text else ""

            info["title"] = frame("TIT2")
            info["artist"] = frame("TPE1")
            info["album"] = frame("TALB")
            info["albumartist"] = frame("TPE2")
            info["date"] = frame("TDRC")
            track = frame("TRCK").split("/")
            info["tracknumber"] = track[0] if track else ""
            info["tracktotal"] = track[1] if len(track) > 1 else ""
            disc = frame("TPOS").split("/")
            info["discnumber"] = disc[0] if disc else ""
            info["disctotal"] = disc[1] if len(disc) > 1 else ""
            covers = audio.getall("APIC")
            if covers:
                info["cover_count"], info["cover_size"], info["cover_md5"] = _cover_info(covers[0].data)
        elif ext in (".m4a", ".mp4", ".m4b"):
            audio = MP4(path)
            tags = audio.tags or {}
            info["title"] = _first(tags, "\xa9nam")
            info["artist"] = _first(tags, "\xa9ART")
            info["album"] = _first(tags, "\xa9alb")
            info["albumartist"] = _first(tags, "aART")
            info["date"] = _first(tags, "\xa9day")
            trkn = tags.get("trkn") or []
            if trkn:
                info["tracknumber"] = str(trkn[0][0] or "")
                info["tracktotal"] = str(trkn[0][1] or "")
            disk = tags.get("disk") or []
            if disk:
                info["discnumber"] = str(disk[0][0] or "")
                info["disctotal"] = str(disk[0][1] or "")
            covers = tags.get("covr") or []
            if covers:
                info["cover_count"], info["cover_size"], info["cover_md5"] = _cover_info(bytes(covers[0]))
        elif ext in (".ogg", ".opus"):
            audio = OggVorbis(path)
            tags = audio.tags or {}
            for key in ("title", "artist", "album", "albumartist", "date", "tracknumber", "tracktotal", "discnumber", "disctotal"):
                info[key] = _first(tags, key)
            encoded = _first(tags, "metadata_block_picture")
            if encoded:
                import base64

                from mutagen.flac import Picture

                try:
                    picture = Picture(base64.b64decode(encoded))
                    info["cover_count"], info["cover_size"], info["cover_md5"] = _cover_info(picture.data)
                except Exception:
                    pass
    except Exception as exc:
        logger.debug("读取标签失败 %s：%s", path, exc)
    return info


def issues_for_info(info: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    album = str(info.get("album") or "").strip()
    if album.lower() in EMPTY_ALBUM_VALUES:
        issues.append("album_empty")
    if not str(info.get("albumartist") or "").strip():
        issues.append("albumartist_empty")
    if not str(info.get("date") or "").strip():
        issues.append("date_empty")
    track = str(info.get("tracknumber") or "").strip()
    if not track.isdigit() or int(track) <= 0:
        issues.append("track_invalid")
    if int(info.get("cover_count") or 0) <= 0:
        issues.append("no_cover")
    elif "album_empty" in issues:
        issues.append("suspect_cover")
    return issues


def issues_for_file(path: str) -> list[str]:
    return issues_for_info(read_tags(path))


def read_song_info(path: str) -> dict[str, Any]:
    """读取完整标签，供手动编辑时原样保留未修改的字段。"""
    ext = os.path.splitext(path)[1].lower()
    info: dict[str, Any] = {
        "name": "",
        "singer": [],
        "album": "",
        "album_artist": "",
        "track": 0,
        "track_total": 0,
        "disc_no": 0,
        "disc_total": 0,
        "release_date": "",
        "year": "",
        "label": "",
        "album_type": "",
        "composer": "",
        "lyricist": "",
        "bpm": 0,
        "comment": "",
        "lyrics": "",
        "lyrics_trans": "",
        "cover_url": "",
    }
    try:
        if ext == ".flac":
            audio = FLAC(path)
            tags = audio.tags or {}
        elif ext in (".ogg", ".opus"):
            audio = OggVorbis(path)
            tags = audio.tags or {}
        else:
            tags = {}
        if tags:
            get = lambda key: _first(tags, key)  # noqa: E731
            info["name"] = get("title")
            artist = get("artist")
            info["singer"] = [part.strip() for part in artist.replace("、", ",").split(",") if part.strip()]
            info["album"] = get("album")
            info["album_artist"] = get("albumartist")
            info["track"] = int(get("tracknumber") or 0) if str(get("tracknumber") or "").isdigit() else 0
            info["track_total"] = int(get("tracktotal") or 0) if str(get("tracktotal") or "").isdigit() else 0
            info["disc_no"] = int(get("discnumber") or 0) if str(get("discnumber") or "").isdigit() else 0
            info["disc_total"] = int(get("disctotal") or 0) if str(get("disctotal") or "").isdigit() else 0
            info["release_date"] = get("date")
            info["year"] = get("date")[:4]
            info["label"] = get("label")
            info["album_type"] = get("releasetype")
            info["composer"] = get("composer")
            info["lyricist"] = get("lyricist")
            info["bpm"] = int(get("bpm") or 0) if str(get("bpm") or "").isdigit() else 0
            info["comment"] = get("comment")
            info["lyrics"] = get("lyrics")
            info["lyrics_trans"] = get("lyrics-trans")
    except Exception as exc:
        logger.debug("读取完整标签失败 %s：%s", path, exc)
    return info


async def save_audit_row(db: Database, path: str, issues: list[str]) -> None:
    if issues:
        await db.execute(
            """
            INSERT INTO metadata_audit(path, issues, checked_at) VALUES(?,?,?)
            ON CONFLICT(path) DO UPDATE SET issues=excluded.issues, checked_at=excluded.checked_at
            """,
            (path, json.dumps(issues, ensure_ascii=False), int(time.time())),
        )
    else:
        await db.execute("DELETE FROM metadata_audit WHERE path=?", (path,))


def _track_info(track: Track, extra: dict, lyrics) -> dict[str, Any]:
    info = {
        "name": track.name,
        "singer": track.artists,
        "album": track.album,
        "track": max(0, int(track.track_no or 0)),
        "year": track.year,
        "cover_url": track.cover_url,
        "album_artist": extra.get("album_artist", "") or track.artist_text,
        "track_total": int(extra.get("track_total") or 0),
        "disc_no": int(extra.get("disc_no") or 0),
        "disc_total": int(extra.get("disc_total") or 0),
        "release_date": extra.get("release_date", ""),
        "label": extra.get("label", ""),
        "album_type": extra.get("album_type", ""),
        "composer": extra.get("composer", ""),
        "lyricist": extra.get("lyricist", ""),
        "bpm": int(extra.get("bpm") or 0),
        "comment": extra.get("subtitle", ""),
    }
    if lyrics:
        info["lyrics"] = lyrics.lyric
        info["lyrics_trans"] = lyrics.trans
        info["lyrics_qrc"] = lyrics.qrc
    return info


class MetadataService:
    def __init__(
        self,
        *,
        config: ConfigManager,
        db: Database,
        tasks: TaskRepo,
        providers: ProviderRegistry,
        library: Library,
    ) -> None:
        self.config = config
        self.db = db
        self.tasks = tasks
        self.providers = providers
        self.library = library

    def _allowed(self, path: str) -> bool:
        if not path:
            return False
        roots = [self.library.downloads_root(), self.library.default_song_dir()]
        return any(root and is_within(Path(path), root) for root in roots)

    async def _task_for_path(self, path: str) -> dict | None:
        row = await self.db.fetchone(
            "SELECT * FROM download_tasks WHERE file_path=? ORDER BY id DESC LIMIT 1", (path,)
        )
        return dict(row) if row else None

    async def audit_file(self, path: str) -> list[str]:
        issues = await asyncio.to_thread(issues_for_file, path)
        await save_audit_row(self.db, path, issues)
        return issues

    async def audit_all(self) -> dict:
        root = self.library.downloads_root()
        paths = await asyncio.to_thread(lambda: list(iter_audio_files(root)))
        rows = await self.db.fetchall(
            "SELECT id, platform, track_id, file_path, album, cover_url FROM download_tasks WHERE file_path IS NOT NULL"
        )
        task_map: dict[str, dict] = {}
        for row in rows:
            task_map.setdefault(row["file_path"], dict(row))

        items: list[dict] = []
        current: set[str] = set()
        for path in paths:
            current.add(path)
            info = await asyncio.to_thread(read_tags, path)
            issues = issues_for_info(info)
            await save_audit_row(self.db, path, issues)
            if not issues:
                continue
            task = task_map.get(path) or {}
            items.append(
                {
                    "path": path,
                    "task_id": task.get("id"),
                    "platform": task.get("platform", ""),
                    "track_id": task.get("track_id", ""),
                    "title": info.get("title") or os.path.splitext(os.path.basename(path))[0],
                    "artist": info.get("artist", ""),
                    "album": info.get("album", ""),
                    "issues": issues,
                    "labels": [ISSUE_LABELS.get(code, code) for code in issues],
                    "fields": {
                        "album": info.get("album", ""),
                        "albumartist": info.get("albumartist", ""),
                        "date": info.get("date", ""),
                        "tracknumber": info.get("tracknumber", ""),
                        "tracktotal": info.get("tracktotal", ""),
                        "cover_url": task.get("cover_url", ""),
                    },
                }
            )

        stale = await self.db.fetchall("SELECT path FROM metadata_audit")
        for row in stale:
            if row["path"] not in current:
                await self.db.execute("DELETE FROM metadata_audit WHERE path=?", (row["path"],))
        items.sort(key=lambda item: (item.get("title") or "", item["path"]))
        return {"count": len(items), "issues": items, "scanned": len(paths), "checked_at": int(time.time())}

    async def _refresh_one(self, path: str) -> dict:
        if not self._allowed(path):
            return {"path": path, "status": "error", "message": "路径不在允许的目录内"}
        if not os.path.exists(path):
            return {"path": path, "status": "error", "message": "文件不存在"}
        task = await self._task_for_path(path)
        if not task:
            return {"path": path, "status": "needs_manual", "message": "没有任务记录，请手动编辑"}
        try:
            provider = self.providers.get(task["platform"])
            track = await provider.get_track(task["track_id"])
            if not track:
                return {"path": path, "status": "needs_manual", "message": "平台没有返回歌曲信息，请手动编辑"}
            extra = await provider.get_tag_metadata(task["track_id"]) or {}
            lyrics = None
            if self.config.get("download.write_lyrics", True):
                try:
                    lyrics = await provider.get_lyrics(task["track_id"])
                except Exception:
                    lyrics = None
        except Exception as exc:
            logger.warning("刷新元数据失败 %s：%s", path, exc)
            return {"path": path, "status": "error", "message": str(exc)}

        album = str(track.album or "").strip()
        cover_url = str(track.cover_url or "").strip()
        if album.lower() in EMPTY_ALBUM_VALUES or not cover_url:
            issues = await self.audit_file(path)
            if not issues:
                # 文件本身已经完整：平台数据不全时保留现有元数据，不覆盖
                return {
                    "path": path,
                    "status": "ok",
                    "issues": [],
                    "message": "平台数据不完整，已保留现有元数据",
                }
            return {
                "path": path,
                "status": "needs_manual",
                "issues": issues,
                "message": "平台没有完整专辑/封面，请手动编辑",
            }

        info = _track_info(track, extra, lyrics)
        success = await asyncio.to_thread(write_tags, path, info)
        if not success:
            return {"path": path, "status": "error", "message": "写入标签失败"}
        if self.config.get("download.lyric_write_lrc", True) and lyrics:
            await write_lrc_async(path, info, str(self.config.get("download.lyrics_dir", "") or "").strip())
        if self.config.get("download.cover_sidecar", False):
            await write_cover_sidecar_async(path)

        update_fields: dict[str, Any] = {"album": album, "cover_url": cover_url}
        try:
            await self.tasks.update(int(task["id"]), **update_fields)
        except Exception:
            logger.debug("更新任务元数据失败", exc_info=True)

        issues = await self.audit_file(path)
        return {
            "path": path,
            "status": "ok" if not issues else "partial",
            "issues": issues,
            "message": "已刷新" if not issues else "已刷新，但仍有字段需要手动处理",
        }

    async def refresh_paths(self, paths: list[str]) -> dict:
        seen: set[str] = set()
        results: list[dict] = []
        for path in paths:
            if path in seen:
                continue
            seen.add(path)
            results.append(await self._refresh_one(path))
        return {
            "count": len(results),
            "ok": sum(1 for item in results if item.get("status") == "ok"),
            "needs_manual": sum(1 for item in results if item.get("status") == "needs_manual"),
            "failed": sum(1 for item in results if item.get("status") == "error"),
            "results": results,
        }

    async def manual_update(self, path: str, fields: dict) -> dict:
        if not self._allowed(path) or not os.path.exists(path):
            return {"status": "error", "message": "文件不存在或路径不允许"}
        song_info = await asyncio.to_thread(read_song_info, path)
        if not song_info.get("name"):
            song_info["name"] = os.path.splitext(os.path.basename(path))[0]

        def pick(key: str, target: str) -> None:
            value = fields.get(key)
            if value is not None:
                song_info[target] = value

        pick("album", "album")
        pick("albumartist", "album_artist")
        pick("date", "release_date")
        pick("tracknumber", "track")
        pick("tracktotal", "track_total")
        song_info["year"] = str(song_info.get("release_date") or "")[:4]

        cover_url = str(fields.get("cover_url") or "").strip()
        song_info["cover_url"] = cover_url
        success = await asyncio.to_thread(write_tags, path, song_info)
        if not success:
            return {"status": "error", "message": "写入标签失败"}
        if cover_url and self.config.get("download.cover_sidecar", False):
            await write_cover_sidecar_async(path)

        task = await self._task_for_path(path)
        if task:
            update_fields = {}
            for key in ("album", "cover_url"):
                if key in fields and fields[key] is not None:
                    update_fields[key] = fields[key]
            if update_fields:
                try:
                    await self.tasks.update(int(task["id"]), **update_fields)
                except Exception:
                    logger.debug("更新任务元数据失败", exc_info=True)

        issues = await self.audit_file(path)
        return {"status": "ok" if not issues else "partial", "issues": issues}
