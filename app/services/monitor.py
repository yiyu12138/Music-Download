"""歌单监控：轮询、known_ids 同步、批次结算、健康心跳。"""

from __future__ import annotations

import asyncio
import logging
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
        monitored = await self.playlists.monitored(platform)
        if not monitored:
            await self._set_health(platform, error="", failures=0)
            return 0

        now = int(time.time())
        due = [
            playlist
            for playlist in monitored
            if force or now - int(playlist.get("last_check_at") or 0) >= self.interval
        ]
        # 没有到期的歌单就不碰平台接口；账号检查也只在真正要巡检时做
        if not due:
            return 0

        try:
            account = await provider.account()
        except Exception as exc:
            logger.warning("检查 %s 账号失败：%s", platform, exc)
            account = None
        if not account:
            await self._set_health(platform, error="未登录", failures=0)
            return 0

        found_total = 0
        failures = 0
        last_error = ""
        for playlist in due:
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
        """只下载「开始监控之后新加进歌单」的歌，老歌由用户手动一键补齐。

        - 新歌才入队；已有任务（排队/完成/失败）不重复入队，避免每轮轰炸；
        - 本地已有同名同歌手的文件直接跳过；
        - 每轮把歌单当前歌曲写入 known_ids，本地已有和入队失败的新歌也不会反复判断。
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
        task_map = await self.tasks.map_by_keys(platform, list(new_ids))

        candidates: list = []
        for track in detail.tracks:
            if track.id not in new_ids:
                continue
            if index.find(track.display_name):
                continue
            if task_map.get(track.id):
                continue
            candidates.append(track)

        enqueued = 0
        if candidates:
            logger.info("歌单「%s」发现 %s 首新歌", playlist["title"], len(candidates))
            batch_id = await self.batches.create(
                platform=platform,
                playlist_id=playlist["id"],
                title=playlist["title"],
                source="monitor",
                total=0,
            )
            for track in candidates:
                task_id = await self.downloader.enqueue(
                    platform,
                    track,
                    batch_id=batch_id,
                    download_dir=target,
                    playlist_mode=True,
                    date_folder=playlist["date_folder"],
                    title_hint=playlist["title"],
                    playlist_id=playlist["platform_playlist_id"],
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
            logger.info("歌单「%s」%s 首已移除，同步已知列表", playlist["title"], len(removed))
        return enqueued

    async def backfill_playlist(
        self, platform: str, playlist_id: str, playlist_row: dict | None = None
    ) -> dict:
        """手动补齐整个歌单：跳过本地已有与队列中的歌，并同步 known_ids。"""
        provider = self.providers.get(platform)
        detail = await provider.get_playlist(playlist_id)
        row = playlist_row or await self.playlists.get_by_key(platform, playlist_id)
        target = (row or {}).get("download_dir") or self.library.default_playlist_dir(
            detail.playlist.title, playlist_id
        )
        index = await self.library.index(target)
        batch_id = await self.batches.create(
            platform=platform,
            playlist_id=(row or {}).get("id"),
            title=detail.playlist.title,
            source="manual",
            total=0,
        )
        added = skipped = 0
        for track in detail.tracks:
            if index.find(track.display_name):
                skipped += 1
                continue
            task_id = await self.downloader.enqueue(
                platform,
                track,
                batch_id=batch_id,
                download_dir=target,
                playlist_mode=True,
                date_folder=bool((row or {}).get("date_folder")),
                title_hint=detail.playlist.title,
                playlist_id=playlist_id,
            )
            if task_id:
                added += 1
            else:
                skipped += 1
        await self.batches.set_total(batch_id, added)
        if added:
            self.bus.publish(
                "batch.updated",
                {"id": batch_id, "status": "running", "title": detail.playlist.title, "total": added},
            )
        else:
            await self.batches.mark_abandoned(batch_id)
        if row:
            await self.playlists.add_tracks(row["id"], [track.id for track in detail.tracks])
        return {
            "platform": platform,
            "playlist_id": playlist_id,
            "title": detail.playlist.title,
            "added": added,
            "skipped": skipped,
            "dir": target,
            "batch_id": batch_id if added else None,
        }

    async def backfill_all(self, platform: str | None = None) -> dict:
        """一键补齐所有监控歌单（或指定平台）。"""
        rows = await self.playlists.monitored(platform)
        results: list[dict] = []
        for row in rows:
            try:
                item = await self.backfill_playlist(
                    row["platform"], row["platform_playlist_id"], row
                )
            except Exception as exc:
                logger.warning("一键下载「%s」失败：%s", row.get("title"), exc)
                item = {
                    "platform": row["platform"],
                    "playlist_id": row["platform_playlist_id"],
                    "title": row.get("title") or "",
                    "added": 0,
                    "skipped": 0,
                    "error": str(exc),
                    "batch_id": None,
                }
            results.append(item)

        total_added = sum(int(item.get("added") or 0) for item in results)
        total_skipped = sum(int(item.get("skipped") or 0) for item in results)
        failed = [item for item in results if item.get("error")]
        if total_added:
            message = f"已加入 {total_added} 首，跳过 {total_skipped} 首（本地已有或已在队列）"
            if failed:
                message += f"；{len(failed)} 个歌单获取失败"
        elif failed:
            message = "；".join(f"{item['title']}：{item['error']}" for item in failed)
        else:
            message = f"全部已存在，跳过 {total_skipped} 首"
        return {
            "status": "success" if not (failed and not total_added) else "partial",
            "message": message,
            "playlists": results,
            "total_added": total_added,
            "total_skipped": total_skipped,
        }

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
        key = f"monitor.health.{platform}"
        try:
            previous = await self.db.get_state(key, {}) or {}
        except Exception:
            previous = {}
        state = {
            "platform": platform,
            "last_check_at": now,
            # 失败时保留上一次成功时间，避免「上次成功」被清零
            "last_success_at": now if not error else int(previous.get("last_success_at") or 0),
            "consecutive_failures": failures,
            "last_error": error,
        }
        try:
            await self.db.set_state(key, state)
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
