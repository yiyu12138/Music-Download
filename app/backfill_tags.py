"""一次性标签回填：按下载任务重新拉取平台元数据，重写现有音频标签。

用法（容器内）：
    python -m app.backfill_tags --data-dir /data

- 只处理 download_tasks 里 completed / local_exists 且文件存在的记录；
- 不重新下载音频，只改标签，保留内嵌歌词；
- 封面会按平台专辑封面重新抓取替换；
- 运行前会把原标签快照写到 data/tag_backup_*.json。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from pathlib import Path

from app.core.config import ConfigManager
from app.core.db import Database
from app.providers.registry import ProviderRegistry
from app.services.tagging import write_tags

logger = logging.getLogger("backfill")


def _snapshot_tags(path: str) -> dict:
    """保存原标签快照（不含歌词和封面，回填不会动它们）。"""
    try:
        if path.lower().endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(path)
            return {
                key: [str(item) for item in value]
                for key, value in (audio.tags or {}).items()
                if key not in ("lyrics", "lyrics-trans")
            }
    except Exception as exc:
        logger.debug("读取原标签失败 %s：%s", path, exc)
    return {}


def _build_info(track, extra: dict) -> dict:
    album = str(track.album or "").strip()
    if album.lower() in ("none", "null"):
        album = ""
    artist_text = ", ".join(name for name in track.artists if name)
    return {
        "name": track.name,
        "singer": track.artists,
        "album": album,
        "track": max(0, int(track.track_no or 0)),
        "year": track.year,
        "cover_url": track.cover_url,
        "album_artist": extra.get("album_artist", "") or artist_text,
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


async def run(
    data_dir: Path,
    *,
    dry_run: bool = False,
    limit: int = 0,
    concurrency: int = 2,
    match: str = "",
) -> dict:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = ConfigManager(data_dir)
    db = Database(data_dir / "music.db")
    await db.connect()
    providers = ProviderRegistry(config, data_dir)
    await providers.restore_all()

    rows = await db.fetchall(
        """
        SELECT id, platform, track_id, song_name, file_path
        FROM download_tasks
        WHERE status IN ('completed', 'local_exists')
          AND file_path IS NOT NULL AND file_path != ''
        ORDER BY id
        """
    )
    if match:
        rows = [
            row
            for row in rows
            if match in (row["song_name"] or "") or match in (row["file_path"] or "")
        ]
    if limit:
        rows = rows[:limit]
    logger.info("待回填 %s 首", len(rows))

    backup: dict[str, dict] = {}
    ok = skipped = failed = 0
    lock = asyncio.Lock()
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(task) -> None:
        nonlocal ok, skipped, failed
        path = task["file_path"]
        if not os.path.exists(path):
            logger.warning("跳过（文件不存在）：%s", task["song_name"])
            async with lock:
                skipped += 1
            return
        async with sem:
            try:
                provider = providers.get(task["platform"])
                track = await provider.get_track(task["track_id"])
                if not track:
                    raise RuntimeError("平台未返回歌曲信息")
                extra = await provider.get_tag_metadata(task["track_id"]) or {}
                info = _build_info(track, extra)
                if dry_run:
                    logger.info(
                        "[dry-run] %s | albumartist=%s date=%s total=%s disc=%s label=%s composer=%s",
                        task["song_name"],
                        info["album_artist"],
                        info["release_date"],
                        info["track_total"],
                        info["disc_no"],
                        info["label"],
                        info["composer"],
                    )
                    async with lock:
                        ok += 1
                    return
                async with lock:
                    backup[path] = _snapshot_tags(path)
                success = await asyncio.to_thread(write_tags, path, info)
                async with lock:
                    if success:
                        ok += 1
                    else:
                        failed += 1
                        logger.warning("写标签失败：%s", task["song_name"])
                await asyncio.sleep(0.1)
            except Exception as exc:
                logger.warning("回填失败 %s：%s", task["song_name"], exc)
                async with lock:
                    failed += 1

    await asyncio.gather(*(one(task) for task in rows))
    await db.close()

    backup_path = ""
    if backup and not dry_run:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_path = str(data_dir / f"tag_backup_{stamp}.json")
        Path(backup_path).write_text(
            json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    result = {"ok": ok, "skipped": skipped, "failed": failed, "backup": backup_path}
    logger.info("回填完成：%s", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="按平台元数据回填现有音频标签")
    parser.add_argument("--data-dir", default=os.environ.get("MM_DATA_DIR", "/data"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--match", default="", help="只处理歌名或路径包含该关键词的记录")
    args = parser.parse_args()
    asyncio.run(
        run(
            Path(args.data_dir),
            dry_run=args.dry_run,
            limit=args.limit,
            concurrency=args.concurrency,
            match=args.match,
        )
    )


if __name__ == "__main__":
    main()
