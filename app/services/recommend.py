"""MusicRadar 推荐：本地收听种子 + 平台相似歌曲 / 每日推荐。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.core.config import ConfigManager
from app.core.db import Database
from app.providers.base import Track
from app.providers.registry import ProviderRegistry
from app.repositories.tasks import TaskRepo
from app.services.library import Library

logger = logging.getLogger(__name__)

CACHE_TTL = 300
SEED_LIMIT = 6
SEED_STATUS = ("completed", "local_exists")


class Recommender:
    def __init__(
        self,
        *,
        config: ConfigManager,
        db: Database,
        providers: ProviderRegistry,
        tasks: TaskRepo,
        library: Library,
    ) -> None:
        self.config = config
        self.db = db
        self.providers = providers
        self.tasks = tasks
        self.library = library
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = asyncio.Lock()

    async def feed(self, platform: str = "", limit: int = 30, refresh: bool = False) -> dict:
        limit = max(1, min(int(limit or 30), 60))
        key = f"{platform or 'all'}:{limit}"
        async with self._lock:
            cached = self._cache.get(key)
            if cached and not refresh and time.time() - cached[0] < CACHE_TTL:
                return cached[1]
        result = await self._build(platform, limit)
        async with self._lock:
            self._cache[key] = (time.time(), result)
        return result

    async def _build(self, platform: str, limit: int) -> dict:
        platforms = [platform] if platform else list(self.providers.providers)
        seeds_by_platform = await self._seeds(platforms)
        candidates: dict[tuple[str, str], dict[str, Any]] = {}
        daily_by_platform: dict[str, dict[str, Track]] = {name: {} for name in platforms}

        def add(platform_name: str, track: Track, score: float, reason: str) -> None:
            if not track.id or not track.name:
                return
            key = (platform_name, track.id)
            entry = candidates.get(key)
            if entry:
                entry["score"] += score
                if reason and reason not in entry["reason"]:
                    entry["reason"] = reason
            else:
                candidates[key] = {
                    "platform": platform_name,
                    "track": track,
                    "score": score,
                    "reason": reason,
                }

        async def one_platform(name: str) -> None:
            provider = self.providers.get(name)
            try:
                account = await provider.account()
            except Exception:
                account = None
            if not account:
                return
            try:
                daily = await asyncio.wait_for(provider.get_recommendations(20), timeout=20)
            except Exception as exc:
                logger.debug("%s 推荐失败：%s", name, exc)
                daily = []
            for rank, track in enumerate(daily):
                add(name, track, 2.0 + max(0.0, 1.0 - rank / 40), "每日推荐")
                if track.id and track.name:
                    daily_by_platform[name][track.id] = track

            seeds = seeds_by_platform.get(name, [])[:SEED_LIMIT]
            semaphore = asyncio.Semaphore(3)

            async def similar(seed: dict) -> None:
                async with semaphore:
                    try:
                        tracks = await asyncio.wait_for(
                            provider.get_similar_tracks(seed["track_id"], 8), timeout=20
                        )
                    except Exception as exc:
                        logger.debug("%s 相似歌曲失败（%s）：%s", name, seed.get("song_name"), exc)
                        return
                for rank, track in enumerate(tracks):
                    add(name, track, 3.0 + max(0.0, 1.0 - rank / 20), f"因为你听了「{seed['song_name']}」")

            await asyncio.gather(*(similar(seed) for seed in seeds))

        await asyncio.gather(*(one_platform(name) for name in platforms))

        # 过滤已入库 / 已在任务列表中的歌
        by_platform: dict[str, list[dict]] = {}
        for entry in candidates.values():
            by_platform.setdefault(entry["platform"], []).append(entry)
        filtered: list[dict] = []
        root = self.library.downloads_root()
        try:
            # 大曲库首次扫描可能很慢：最多等 5 秒，超时就先不按本地文件过滤
            index = await asyncio.wait_for(self.library.index(root), timeout=5)
        except Exception:
            index = None
        for name, entries in by_platform.items():
            task_map = await self.tasks.map_by_keys(name, [e["track"].id for e in entries])
            for entry in entries:
                track = entry["track"]
                if track.id in task_map:
                    continue
                if index and index.find(track.display_name):
                    continue
                filtered.append(entry)

        # 同名歌曲跨平台去重，保留得分更高的一条
        dedup: dict[str, dict] = {}
        for entry in filtered:
            key = entry["track"].display_name.lower()
            old = dedup.get(key)
            if not old or entry["score"] > old["score"]:
                dedup[key] = entry
        items = sorted(dedup.values(), key=lambda e: (-e["score"], e["track"].name))
        items = items[:limit]

        playlists: list[dict[str, Any]] = []
        for name in platforms:
            daily_tracks = list(daily_by_platform.get(name, {}).values())
            if not daily_tracks:
                continue
            task_map = await self.tasks.map_by_keys(name, [t.id for t in daily_tracks])
            public_tracks = []
            new_count = 0
            for track in daily_tracks:
                status = str((task_map.get(track.id) or {}).get("status") or "")
                local = bool(index and index.find(track.display_name))
                if local:
                    status = "local_exists"
                if not local and status not in ("queued", "downloading", "completed", "local_exists"):
                    new_count += 1
                public_tracks.append({**track.to_public(), "status": status, "local": local})
            playlists.append(
                {
                    "id": f"{name}-daily",
                    "platform": name,
                    "platform_name": self.providers.platform_name(name),
                    "title": "每日推荐",
                    "subtitle": self.providers.platform_name(name),
                    "cover": daily_tracks[0].cover_url,
                    "track_count": len(public_tracks),
                    "new_count": new_count,
                    "tracks": public_tracks,
                }
            )

        return {
            "items": [
                {
                    "platform": entry["platform"],
                    "platform_name": self.providers.platform_name(entry["platform"]),
                    "reason": entry["reason"],
                    "score": round(float(entry["score"]), 2),
                    "track": entry["track"].to_public(),
                }
                for entry in items
            ],
            "playlists": playlists,
            "generated_at": int(time.time()),
            "seed_count": sum(len(v) for v in seeds_by_platform.values()),
            "platforms": platforms,
        }

    async def _seeds(self, platforms: list[str]) -> dict[str, list[dict]]:
        rows = await self.tasks.recent(200)
        out: dict[str, list[dict]] = {name: [] for name in platforms}
        seen: dict[str, set[str]] = {name: set() for name in platforms}
        for row in rows:
            platform = row["platform"]
            if platform not in out or row["status"] not in SEED_STATUS:
                continue
            if len(out[platform]) >= SEED_LIMIT:
                continue
            track_id = str(row["track_id"])
            if track_id in seen[platform]:
                continue
            seen[platform].add(track_id)
            out[platform].append({"track_id": track_id, "song_name": row["song_name"]})
        return out
