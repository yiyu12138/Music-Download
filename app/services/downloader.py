"""统一下载器：队列、并发、原子落盘、取消/重试、标签歌词。"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import aiofiles
import httpx

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.events import EventBus
from app.providers.base import LoginRequired, StreamInfo, Track
from app.providers.registry import ProviderRegistry
from app.repositories.state import AccountRepo, BatchRepo
from app.repositories.tasks import TaskRepo
from app.services.library import Library, human_size, same_song_name
from app.services.lxsource import SourceManager, download_channel, use_official
from app.services.notifier import Notifier

logger = logging.getLogger(__name__)

PROGRESS_MIN_INTERVAL = 1.5


class UserCancelled(Exception):
    """用户主动取消（与 asyncio.CancelledError 区分）。"""


class Worker:
    __slots__ = ("task", "idle", "stopping")

    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.idle = True
        self.stopping = False


class WorkerPool:
    def __init__(self, name: str, queue: asyncio.Queue, process) -> None:
        self.name = name
        self.queue = queue
        self.process = process
        self.target = 0
        self._workers: set[Worker] = set()

    def _active(self) -> list[Worker]:
        return [w for w in self._workers if not w.stopping]

    @property
    def size(self) -> int:
        return len(self._active())

    async def _run(self, me: Worker) -> None:
        try:
            while True:
                if len(self._active()) > self.target:
                    me.stopping = True
                    break
                me.idle = True
                item = await self.queue.get()
                me.idle = False
                try:
                    await self.process(item)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("[%s] 工作者处理任务失败：%s", self.name, exc)
                finally:
                    self.queue.task_done()
        finally:
            self._workers.discard(me)

    def resize(self, n: int) -> int:
        n = max(1, min(20, int(n or 3)))
        old = self.size
        self.target = n
        while self.size < n:
            worker = Worker()
            self._workers.add(worker)
            worker.task = asyncio.create_task(self._run(worker), name=f"{self.name}.worker")
        excess = self.size - n
        for worker in list(self._active()):
            if excess <= 0:
                break
            if worker.idle:
                worker.stopping = True
                if worker.task:
                    worker.task.cancel()
                excess -= 1
        if old != n:
            logger.info("[%s] 并发下载数：%s → %s", self.name, old, n)
        return n

    async def stop(self) -> None:
        tasks = [w.task for w in list(self._workers) if w.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._workers.clear()


class Downloader:
    def __init__(
        self,
        *,
        config: ConfigManager,
        db: Database,
        tasks: TaskRepo,
        accounts: AccountRepo,
        batches: BatchRepo,
        providers: ProviderRegistry,
        lx: SourceManager,
        library: Library,
        notifier: Notifier,
        bus: EventBus,
        data_dir: Path,
    ) -> None:
        self.config = config
        self.db = db
        self.tasks = tasks
        self.accounts = accounts
        self.batches = batches
        self.providers = providers
        self.lx = lx
        self.library = library
        self.notifier = notifier
        self.bus = bus
        self.data_dir = Path(data_dir)
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.pool = WorkerPool("下载", self.queue, self._process)
        self._cancelled: set[int] = set()
        self._notify_tasks: set[asyncio.Task] = set()
        self._http: httpx.AsyncClient | None = None
        self._closing = False

    # ---------- 生命周期 ----------
    async def start(self) -> None:
        reset = await self.tasks.reset_interrupted()
        if reset:
            logger.warning("已将 %s 个中断任务标记为失败", reset)
        await self._cleanup_orphan_parts()
        proxy = str(self.config.get("proxy.url", "") or "").strip()
        kwargs: dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(30.0, read=300.0),
            "limits": httpx.Limits(max_connections=32, max_keepalive_connections=16),
            "http2": True,
            "trust_env": False,
        }
        if proxy:
            kwargs["proxy"] = proxy
        self._http = httpx.AsyncClient(**kwargs)
        self.resize(self.config.get("download.max_concurrent", 3))
        queued = await self.tasks.list(status="queued", limit=5000)
        for task in queued:
            await self.queue.put(int(task["id"]))
        if queued:
            logger.info("恢复 %s 个排队任务", len(queued))

    def _notify_bg(self, coro) -> None:
        """通知走后台任务，避免网络慢的通知拖住下载工作线程。"""
        task = asyncio.create_task(coro)
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

    async def stop(self) -> None:
        self._closing = True
        try:
            await asyncio.wait_for(self.pool.stop(), timeout=10)
        except TimeoutError:
            logger.error("下载工作者 10 秒内未退出，继续关闭")
        if self._notify_tasks:
            await asyncio.wait(list(self._notify_tasks), timeout=5)
        if self._http:
            await self._http.aclose()
            self._http = None

    def resize(self, n: int | None = None) -> int:
        return self.pool.resize(n or self.config.get("download.max_concurrent", 3))

    async def _cleanup_orphan_parts(self) -> None:
        roots = {self.library.default_song_dir(), self.library.downloads_root()}
        cutoff = time.time() - 24 * 3600
        removed = 0

        def scan() -> int:
            count = 0
            for root in roots:
                if not root or not os.path.isdir(root):
                    continue
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                    for name in filenames:
                        if not name.endswith(".part"):
                            continue
                        path = os.path.join(dirpath, name)
                        try:
                            if os.path.getmtime(path) < cutoff:
                                os.remove(path)
                                count += 1
                        except OSError:
                            pass
            return count

        try:
            removed = await asyncio.to_thread(scan)
        except Exception as exc:
            logger.warning("清理孤儿 .part 失败：%s", exc)
        if removed:
            logger.info("已清理 %s 个超过 24 小时的 .part 文件", removed)

    # ---------- 入队 ----------
    async def enqueue(
        self,
        platform: str,
        track: Track | dict,
        *,
        batch_id: str | None = None,
        download_dir: str = "",
        playlist_mode: bool = False,
        date_folder: bool | None = None,
        force: bool = False,
        title_hint: str = "",
        playlist_id: str = "",
    ) -> int | None:
        if isinstance(track, Track):
            track_id = track.id
            song_name = track.display_name
            artist = track.artist_text
            album = track.album
            cover = track.cover_url
            duration = track.duration
        else:
            track_id = str(track.get("id") or track.get("mid") or "")
            song_name = track.get("display_name") or track.get("song_name") or track.get("name") or ""
            artist = track.get("artist") or ""
            album = track.get("album") or ""
            cover = track.get("cover") or ""
            duration = int(track.get("duration") or 0)
        if not track_id or not song_name:
            raise ValueError("缺少歌曲 id 或歌名")

        existing = await self.tasks.get_by_key(platform, track_id)
        if existing and not force:
            if existing["status"] in ("queued", "downloading", "completed"):
                return None

        if playlist_mode and not download_dir:
            download_dir = self.library.default_playlist_dir(title_hint, playlist_id)
        if date_folder is None:
            date_folder = False

        task_id = await self.tasks.create(
            platform=platform,
            track_id=track_id,
            song_name=song_name,
            artist=artist,
            album=album,
            cover_url=cover,
            duration=duration,
            batch_id=batch_id,
            download_dir=download_dir,
            date_folder=date_folder,
            playlist_mode=playlist_mode,
            force=force,
        )
        self._cancelled.discard(task_id)
        self.publish_task(task_id, "queued")
        await self.queue.put(task_id)
        return task_id

    async def enqueue_existing(self, task_id: int, *, force: bool = False) -> None:
        task = await self.tasks.get(task_id)
        if not task:
            return
        await self.tasks.update(task_id, status="queued", progress=0, error=None, retry_at=None, force=1 if force else task["force"])
        self._cancelled.discard(task_id)
        self.publish_task(task_id, "queued")
        await self.queue.put(task_id)

    # ---------- 事件 ----------
    def publish_task(self, task_id: int, status: str, **extra: Any) -> None:
        self.bus.publish(
            "task.updated",
            {"id": task_id, "status": status, "updated_at": int(time.time()), **extra},
        )

    # ---------- 取消/重试 ----------
    async def cancel(self, task_id: int) -> bool:
        task = await self.tasks.get(task_id)
        if not task or task["status"] not in ("queued", "downloading"):
            return False
        self._cancelled.add(task_id)
        await self.tasks.set_status(task_id, "cancelled", error="用户手动取消")
        self.publish_task(task_id, "cancelled")
        return True

    async def retry(self, task_id: int) -> bool:
        task = await self.tasks.get(task_id)
        if not task or task["status"] not in ("failed", "cancelled", "waiting_for_retry"):
            return False
        await self.enqueue_existing(task_id)
        return True

    async def retry_failed(self) -> int:
        rows = await self.tasks.list(status="failed", limit=2000)
        for task in rows:
            await self.enqueue_existing(task["id"])
        return len(rows)

    async def remove(self, task_id: int, delete_file: bool = False) -> bool:
        task = await self.tasks.get(task_id)
        if not task:
            return False
        if task["status"] == "downloading":
            await self.cancel(task_id)
        if delete_file and task.get("file_path"):
            try:
                from app.core.paths import is_within

                path = Path(task["file_path"])
                roots = [self.library.downloads_root(), self.library.default_song_dir()]
                if path.exists() and any(root and is_within(path, root) for root in roots):
                    path.unlink()
                    lrc = path.with_suffix(".lrc")
                    if lrc.exists():
                        lrc.unlink()
            except OSError as exc:
                logger.warning("删除文件失败：%s", exc)
        await self.tasks.delete(task_id)
        return True

    async def clear_finished(self, kind: str = "finished") -> int:
        return await self.tasks.clear_finished(kind)

    async def retry_waiting(self) -> int:
        due = await self.tasks.waiting_due()
        for task in due:
            await self.enqueue_existing(task["id"])
        if due:
            logger.info("重新入队 %s 个到期重试任务", len(due))
        return len(due)

    # ---------- 执行 ----------
    async def _process(self, task_id: int) -> None:
        task = await self.tasks.get(task_id)
        if not task or task["status"] != "queued":
            return
        if task_id in self._cancelled:
            await self.tasks.set_status(task_id, "cancelled", error="用户手动取消")
            return
        try:
            await self._download(task)
        except asyncio.CancelledError:
            raise

    async def _download(self, task: dict) -> None:
        task_id = int(task["id"])
        platform = task["platform"]
        base_dir = task.get("download_dir") or self.library.default_song_dir()
        target_dir = self.library.resolve_target_dir(
            base_dir, bool(task.get("playlist_mode")), bool(task.get("date_folder"))
        )
        scan_dir = self.library.resolve_scan_dir(base_dir, target_dir, bool(task.get("playlist_mode")))
        force = bool(task.get("force"))

        if not force:
            existing = await self.library.find(scan_dir, task["song_name"])
            if existing:
                await self.tasks.set_status(
                    task_id,
                    "local_exists",
                    progress=100,
                    quality=existing["quality"],
                    file_size=existing["size"],
                    file_path=existing["path"],
                    error="本地已存在，已跳过下载",
                )
                self.publish_task(task_id, "local_exists", progress=100)
                return

        os.makedirs(target_dir, exist_ok=True)
        try:
            info, error = await asyncio.wait_for(self._resolve_link(platform, task), timeout=90)
        except TimeoutError:
            message = "解析下载链接超时（平台无响应）"
            await self.tasks.set_status(task_id, "failed", error=message)
            self.publish_task(task_id, "failed", error=message)
            logger.warning("下载失败 %s：%s", task["song_name"], message)
            if not task.get("batch_id") and not task.get("playlist_mode"):
                self._notify_bg(self.notifier.download_failed(task["song_name"], message))
            return
        except LoginRequired as exc:
            await self.tasks.set_status(task_id, "failed", error=str(exc))
            self.publish_task(task_id, "failed", error=str(exc))
            await self._notify_login_expired(platform, str(exc))
            return
        except Exception as exc:
            logger.exception("解析下载链接异常：%s", exc)
            await self.tasks.set_status(task_id, "failed", error=str(exc))
            self.publish_task(task_id, "failed", error=str(exc))
            if not task.get("batch_id") and not task.get("playlist_mode"):
                self._notify_bg(self.notifier.download_failed(task["song_name"], str(exc)))
            return

        if not info:
            if platform == "qq" and use_official(self.config):
                retry_at = int(time.time()) + int(self.config.get("download.retry_interval_seconds", 86400))
                await self.accounts.set_cooldown("qq", retry_at)
                await self.tasks.set_status(
                    task_id,
                    "waiting_for_retry",
                    error=error or "账号超出下载限制，等待冷却后重试",
                    retry_at=retry_at,
                )
                self.publish_task(task_id, "waiting_for_retry", retry_at=retry_at)
                return
            await self.tasks.set_status(task_id, "failed", error=error or "无法获取下载链接")
            self.publish_task(task_id, "failed", error=error)
            if not task.get("batch_id") and not task.get("playlist_mode"):
                self._notify_bg(self.notifier.download_failed(task["song_name"], error or "无法获取下载链接"))
            return

        safe_name = re.sub(r'[\\/*?:"<>|]', "", task["song_name"]).strip().rstrip(". ")
        file_path = os.path.join(target_dir, f"{safe_name}{info.extension}")
        tmp_path = file_path + ".part"

        if force:
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                await asyncio.to_thread(
                    self._cleanup_old_files, target_dir, scan_dir, bool(task.get("playlist_mode")), safe_name, file_path
                )
            except OSError as exc:
                logger.warning("清理旧文件失败：%s", exc)

        await self.tasks.update(task_id, status="downloading", quality=info.quality, progress=0)
        self.publish_task(task_id, "downloading", progress=0, quality=info.quality)
        try:
            await self._stream_to_file(task, info, tmp_path)
            os.replace(tmp_path, file_path)
            try:
                os.chmod(file_path, 0o644)
            except OSError:
                pass
            size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
            self.library.invalidate()
            await self.tasks.update(
                task_id,
                status="completed",
                progress=100,
                file_path=file_path,
                file_size=size,
                error=None,
                force=0,
            )
            self.publish_task(task_id, "completed", progress=100, file_size=size, file_path=file_path)
            logger.info("下载完成：%s（%s，%s）", task["song_name"], info.quality, human_size(size))
        except UserCancelled:
            self._remove_quiet(tmp_path)
            await self.tasks.set_status(task_id, "cancelled", error="用户手动取消")
            self.publish_task(task_id, "cancelled")
            return
        except asyncio.CancelledError:
            self._remove_quiet(tmp_path)
            raise
        except Exception as exc:
            self._remove_quiet(tmp_path)
            logger.exception("下载失败详情：%s", task.get("song_name"))
            message = str(exc) or "下载失败"
            await self.tasks.set_status(task_id, "failed", error=message)
            self.publish_task(task_id, "failed", error=message)
            logger.warning("下载失败 %s：%s", task["song_name"], exc)
            if not task.get("batch_id") and not task.get("playlist_mode"):
                self._notify_bg(self.notifier.download_failed(task["song_name"], str(exc)))
            return

        await self._write_metadata(task, file_path)
        await self._audit_metadata(file_path)
        if not task.get("batch_id") and not task.get("playlist_mode"):
            self._notify_bg(self.notifier.download_complete(task["song_name"], info.quality, size, os.path.dirname(file_path)))

    async def _resolve_link(self, platform: str, task: dict) -> tuple[StreamInfo | None, str]:
        channel = download_channel(self.config)
        errors: list[str] = []
        login_error = ""
        info: StreamInfo | None = None
        provider = self.providers.get(platform)

        if channel in ("official", "both"):
            try:
                candidate = await asyncio.wait_for(
                    provider.get_download_url(task["track_id"]), timeout=45
                )
                if candidate and candidate.trial:
                    errors.append("官方仅提供试听片段")
                elif candidate and candidate.url:
                    info = candidate
                else:
                    errors.append("官方渠道未取到下载链接")
            except LoginRequired as exc:
                login_error = str(exc)
                errors.append(str(exc))
            except TimeoutError:
                logger.warning("官方渠道解析超时 %s", task["song_name"])
                errors.append("官方渠道解析超时")
            except Exception as exc:
                logger.warning("官方渠道解析失败 %s：%s", task["song_name"], exc)
                errors.append(f"官方渠道失败：{exc}")

        if info is None and channel in ("source", "both"):
            music_info = {
                "songmid": task["track_id"],
                "name": task["song_name"].split(" - ")[0],
                "singer": task.get("artist") or "",
                "albumName": task.get("album") or "",
                "img": task.get("cover_url") or "",
                "interval": task.get("duration") or 0,
                "source": "tx" if platform == "qq" else "wy",
            }
            try:
                resolved = await asyncio.wait_for(self.lx.resolve(platform, music_info), timeout=45)
                if resolved:
                    info = StreamInfo(
                        url=resolved["url"],
                        quality=resolved.get("quality", ""),
                        extension=resolved.get("extension", ".mp3"),
                        source=resolved.get("source", "source"),
                        level=resolved.get("level", ""),
                    )
            except TimeoutError:
                logger.warning("下载源解析超时 %s", task["song_name"])
                errors.append("下载源解析超时")
            except Exception as exc:
                logger.warning("下载源解析失败 %s：%s", task["song_name"], exc)
                errors.append(f"下载源失败：{exc}")

        if info:
            return info, ""
        if login_error and channel != "source":
            raise LoginRequired(login_error)
        if channel == "source":
            return None, "下载源未取到链接（当前设置为只用下载源）"
        if channel == "official":
            return None, errors[-1] if errors else "官方渠道未取到下载链接"
        return None, "；".join(errors[-2:]) or "官方渠道与下载源均未取到链接"

    async def _stream_to_file(self, task: dict, info: StreamInfo, tmp_path: str) -> None:
        task_id = int(task["id"])
        if not self._http:
            raise RuntimeError("HTTP 客户端未初始化")
        last_persist = 0.0
        async with self._http.stream("GET", info.url, headers={"User-Agent": "Mozilla/5.0"}) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length", 0) or 0)
            done = 0
            async with aiofiles.open(tmp_path, "wb") as handle:
                async for chunk in response.aiter_bytes(256 * 1024):
                    if task_id in self._cancelled:
                        raise UserCancelled()
                    await handle.write(chunk)
                    done += len(chunk)
                    if total:
                        progress = min(99, int(done * 100 / total))
                        now = time.time()
                        if now - last_persist >= PROGRESS_MIN_INTERVAL:
                            last_persist = now
                            await self.tasks.update(task_id, progress=progress)
                            self.publish_task(task_id, "downloading", progress=progress)
                await handle.flush()
                try:
                    await asyncio.to_thread(os.fsync, handle.fileno())
                except (OSError, AttributeError, ValueError):
                    pass
        if total and done < total * 0.98:
            raise RuntimeError(f"下载不完整（{done}/{total} 字节）")

    def _cleanup_old_files(
        self, target_dir: str, scan_dir: str, playlist_mode: bool, safe_song_name: str, keep_path: str
    ) -> None:
        from app.services.library import iter_audio_files

        root = scan_dir if playlist_mode else target_dir
        keep = os.path.normpath(keep_path)
        for old_path in list(iter_audio_files(root, recursive=playlist_mode)):
            if os.path.normpath(old_path) == keep:
                continue
            old_base = os.path.splitext(os.path.basename(old_path))[0]
            if same_song_name(old_base, safe_song_name):
                try:
                    os.remove(old_path)
                    logger.info("已删除同一首歌的旧文件：%s", old_path)
                except OSError as exc:
                    logger.warning("删除旧文件失败：%s", exc)

    @staticmethod
    def _remove_quiet(path: str) -> None:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    async def _write_metadata(self, task: dict, file_path: str) -> None:
        cfg = self.config
        if not (cfg.get("download.write_tags", True) or cfg.get("download.write_lyrics", True)):
            return
        try:
            provider = self.providers.get(task["platform"])
            track = await provider.get_track(task["track_id"])
            if not track:
                return
            lyrics = await provider.get_lyrics(task["track_id"]) if cfg.get("download.write_lyrics", True) else None
            extra: dict = {}
            try:
                extra = await provider.get_tag_metadata(task["track_id"]) or {}
            except Exception as exc:
                logger.warning("获取扩展元数据失败 %s：%s", task["song_name"], exc)
            song_info = {
                "name": track.name,
                "singer": track.artists,
                "album": track.album,
                "track": max(0, int(track.track_no or 0)),
                "year": track.year,
                "cover_url": track.cover_url if cfg.get("download.write_cover", True) else "",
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
                if cfg.get("download.lyric_include_normal", True):
                    song_info["lyrics"] = lyrics.lyric
                if cfg.get("download.lyric_include_qrc", False):
                    song_info["lyrics_qrc"] = lyrics.qrc
                if cfg.get("download.lyric_include_trans", True):
                    song_info["lyrics_trans"] = lyrics.trans
            if cfg.get("download.write_tags", True):
                from app.services.tagging import write_tags_async

                tag_info = dict(song_info)
                if not cfg.get("download.lyric_write_tag", True):
                    tag_info.pop("lyrics", None)
                    tag_info.pop("lyrics_qrc", None)
                    tag_info.pop("lyrics_trans", None)
                await write_tags_async(file_path, tag_info)
            if cfg.get("download.lyric_write_lrc", True) and lyrics:
                from app.services.tagging import write_lrc_async

                lyrics_dir = str(cfg.get("download.lyrics_dir", "") or "").strip()
                await write_lrc_async(file_path, song_info, lyrics_dir)
            if cfg.get("download.cover_sidecar", False):
                from app.services.tagging import write_cover_sidecar_async

                await write_cover_sidecar_async(file_path)
        except Exception as exc:
            logger.warning("写入标签/歌词失败 %s：%s", task["song_name"], exc)

    async def _audit_metadata(self, file_path: str) -> None:
        try:
            from app.services.metadata import issues_for_file, save_audit_row

            issues = await asyncio.to_thread(issues_for_file, file_path)
            await save_audit_row(self.db, file_path, issues)
            if issues:
                logger.warning("元数据不完整 %s：%s", os.path.basename(file_path), issues)
        except Exception as exc:
            logger.debug("元数据审计失败 %s：%s", file_path, exc)

    async def _notify_login_expired(self, platform: str, message: str) -> None:
        key = f"notify.login_expired.{platform}"
        last = await self.db.get_state(key, 0) or 0
        if time.time() - float(last) < 6 * 3600:
            return
        await self.db.set_state(key, time.time())
        self._notify_bg(self.notifier.login_expired(self.providers.platform_name(platform), message))
