"""歌单监控：轮询、known_ids 同步、批次结算、健康心跳。"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.events import EventBus
from app.providers.base import LoginRequired
from app.providers.registry import ProviderRegistry
from app.repositories.playlists import PlaylistRepo
from app.repositories.state import AccountRepo, BatchRepo
from app.repositories.tasks import TaskRepo
from app.services.downloader import Downloader
from app.services.library import Library
from app.services.notifier import Notifier

logger = logging.getLogger(__name__)


class MonitorService:
    def __init__(
        self,
        *,
        config: ConfigManager,
        db: Database,
        playlists: PlaylistRepo,
        tasks: TaskRepo,
        batches: BatchRepo,
        accounts: AccountRepo,
        providers: ProviderRegistry,
        downloader: Downloader,
        library: Library,
        notifier: Notifier,
        bus: EventBus,
    ) -> None:
        self.config = config
        self.db = db
        self.playlists = playlists
        self.tasks = tasks
        self.batches = batches
        self.accounts = accounts
        self.providers = providers
        self.downloader = downloader
        self.library = library
        self.notifier = notifier
        self.bus = bus
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()

    def wake_now(self) -> None:
        self._wake.set()

    @property
    def interval(self) -> int:
        return max(60, int(self.config.get("monitor.check_interval_seconds", 1800)))

    async def tick(self) -> None:
        """Supervisor 每 30 秒调用一次：只检查到期的歌单，并结算批次。"""
        if self._lock.locked():
            return
        async with self._lock:
            woke = self._wake.is_set()
            self._wake.clear()
            for platform in self.providers.providers:
                try:
                    await self._check_platform(platform, force=woke)
                except Exception as exc:
                    logger.exception("监控平台 %s 单轮失败", platform)
                    await self._record_health_failure(platform, str(exc))
            await self.settle_batches()

    async def _check_platform(self, platform: str, *, force: bool = False) -> int:
        provider = self.providers.get(platform)
        try:
            account = await provider.account()
        except Exception as exc:
            logger.warning("检查 %s 账号失败：%s", platform, exc)
            account = None
        if not account:
            await self._set_health(platform, error="未登录", failures=0)
            return 0

        monitored = await self.playlists.monitored(platform)
        if not monitored:
            await self._set_health(platform, error="", failures=0)
            return 0

        now = int(time.time())
        found_total = 0
        failures = 0
        last_error = ""
        for playlist in monitored:
            last = playlist.get("last_check_at") or 0
            if not force and now - last < self.interval:
                continue
            try:
                discovered = await self._check_playlist(platform, playlist)
                found_total += discovered
                await self.playlists.record_check(playlist["id"], success=True)
            except LoginRequired as exc:
                await self.playlists.record_check(playlist["id"], success=False, error=str(exc))
                await self._set_health(platform, error=str(exc), failures=1)
                return found_total
            except Exception as exc:
                logger.warning("检查监控歌单「%s」失败：%s", playlist.get("title"), exc)
                await self.playlists.record_check(playlist["id"], success=False, error=str(exc))
                failures += 1
                last_error = str(exc)
        if failures:
            await self._record_health_failure(platform, last_error)
        else:
            await self.db.set_state(f"monitor.failures.{platform}", 0)
            await self._set_health(platform, error="", failures=0)
        return found_total

    async def _check_playlist(self, platform: str, playlist: dict) -> int:
        """检查歌单并把「歌单里有、目标目录里没有」的歌曲补齐。

        - 新歌：正常入队；
        - 已知但本地缺失（包括启用监控前就存在的歌）：补入队；
        - 已失败/已取消/等待重试/进行中的任务不重复入队，避免每轮轰炸；
        - 记录为 completed/local_exists 但文件被删的，force 重新下载。
        """
        provider = self.providers.get(platform)
        detail = await provider.get_playlist(playlist["platform_playlist_id"])
        current = {track.id for track in detail.tracks}
        known = await self.playlists.known_ids(playlist["id"])
        new_ids = current - known

        target = playlist["download_dir"] or self.library.default_playlist_dir(
            playlist["title"], playlist["platform_playlist_id"]
        )
        index = await self.library.index(target)
        task_map = await self.tasks.map_by_keys(platform, list(current))

        candidates: list[tuple] = []
        for track in detail.tracks:
            if index.find(track.display_name):
                continue
            task = task_map.get(track.id) or {}
            status = task.get("status")
            if status in ("queued", "downloading", "waiting_for_retry", "failed", "cancelled"):
                continue
            force = False
            if status in ("completed", "local_exists"):
                # 索引可能因 30s 缓存/下载进行中而落后；任务记录的文件确实存在就不重下
                path = task.get("file_path") or ""
                if path and os.path.exists(path):
                    continue
                force = True
            candidates.append((track, force))

        if not candidates:
            removed = known - current
            if removed:
                await self.playlists.remove_tracks(playlist["id"], list(removed))
                logger.info("歌单「%s」%s 首已移除，同步已知列表", playlist["title"], len(removed))
            return 0

        if new_ids:
            logger.info("歌单「%s」发现 %s 首新歌", playlist["title"], len(new_ids))
        logger.info(
            "歌单「%s」需要补齐 %s 首（本地缺失）", playlist["title"], len(candidates)
        )
        batch_id = await self.batches.create(
            platform=platform,
            playlist_id=playlist["id"],
            title=playlist["title"],
            source="monitor",
            total=0,
        )
        enqueued = 0
        for track, force in candidates:
            task_id = await self.downloader.enqueue(
                platform,
                track,
                batch_id=batch_id,
                download_dir=target,
                playlist_mode=True,
                date_folder=playlist["date_folder"],
                title_hint=playlist["title"],
                playlist_id=playlist["platform_playlist_id"],
                force=force,
            )
            if task_id:
                enqueued += 1
        await self.batches.set_total(batch_id, enqueued)
        if enqueued:
            self.bus.publish(
                "batch.updated",
                {"id": batch_id, "status": "running", "title": playlist["title"], "total": enqueued},
            )
        else:
            await self.batches.mark_abandoned(batch_id)
        await self.playlists.add_tracks(playlist["id"], list(current))
        removed = known - current
        if removed:
            await self.playlists.remove_tracks(playlist["id"], list(removed))
        return enqueued

    async def settle_batches(self) -> None:
        running = await self.batches.running()
        now = int(time.time())
        settle_timeout = int(self.config.get("monitor.settle_timeout_seconds", 1800))
        for batch in running:
            try:
                tasks = await self.tasks.batch_tasks(batch["id"])
                if not tasks:
                    await self.batches.mark_abandoned(batch["id"])
                    continue
                running_tasks = [t for t in tasks if t["status"] in ("queued", "downloading")]
                elapsed = now - int(batch["created_at"])
                if running_tasks and elapsed < settle_timeout:
                    continue
                entries = self._entries(tasks)
                stats = {}
                for entry in entries:
                    stats[entry["status"]] = stats.get(entry["status"], 0) + 1
                platform_name = self.providers.platform_name(batch["platform"])
                await self.notifier.batch_report(
                    batch["title"],
                    entries,
                    batch_count=int(batch.get("total") or len(tasks)),
                    still_running=len(running_tasks),
                    platform_name=platform_name,
                )
                await self.batches.finish(batch["id"], stats)
                self.bus.publish(
                    "batch.updated",
                    {
                        "id": batch["id"],
                        "status": "reported",
                        "title": batch["title"],
                        "stats": stats,
                        "finished_at": int(time.time()),
                    },
                )
                logger.info("批次汇报完成：%s（%s）", batch["title"], stats)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("批次 %s 汇报失败，已标记放弃：%s", batch["id"], exc)
                try:
                    await self.batches.mark_abandoned(batch["id"])
                except Exception:
                    pass

    @staticmethod
    def _entries(tasks: list[dict]) -> list[dict]:
        entries = []
        for task in tasks:
            status = task.get("status")
            if status == "completed":
                kind, detail = "completed", task.get("quality") or ""
            elif status == "local_exists":
                kind, detail = "local_exists", task.get("quality") or ""
            elif status == "failed":
                kind, detail = "failed", task.get("error") or "未知错误"
            elif status == "waiting_for_retry":
                kind, detail = "waiting", task.get("error") or "等待重试"
            elif status in ("queued", "downloading"):
                kind, detail = "pending", f"{task.get('progress', 0)}%"
            elif status == "cancelled":
                kind, detail = "cancelled", ""
            else:
                kind, detail = "unknown", ""
            entries.append({"label": task.get("song_name", ""), "status": kind, "detail": detail})
        return entries

    async def _set_health(self, platform: str, *, error: str, failures: int) -> None:
        now = int(time.time())
        state = {
            "platform": platform,
            "last_check_at": now,
            "last_success_at": 0 if error else now,
            "consecutive_failures": failures,
            "last_error": error,
        }
        try:
            await self.db.set_state(f"monitor.health.{platform}", state)
        except Exception:
            logger.debug("写监控心跳失败", exc_info=True)
        self.bus.publish("monitor.health", state)

    async def _record_health_failure(self, platform: str, error: str) -> None:
        key = f"monitor.failures.{platform}"
        failures = int(await self.db.get_state(key, 0) or 0) + 1
        await self.db.set_state(key, failures)
        await self._set_health(platform, error=error, failures=failures)
        if failures >= 3:
            notify_key = f"notify.monitor_failing.{platform}"
            last = float(await self.db.get_state(notify_key, 0) or 0)
            if time.time() - last > 6 * 3600:
                await self.db.set_state(notify_key, time.time())
                await self.notifier.monitor_failing(
                    self.providers.platform_name(platform), error, failures
                )

    async def health(self) -> dict[str, Any]:
        out = {}
        for platform in self.providers.providers:
            state = await self.db.get_state(f"monitor.health.{platform}", {}) or {}
            out[platform] = state
        return out
