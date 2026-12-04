"""v1.3.10 数据迁移：legacy JSON → v2 SQLite/config。

用法：
  python -m app.migrate --legacy-data <旧 data 目录> [--data-dir <新 data 目录>] [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from app.core.config import ConfigManager
from app.core.db import Database
from app.repositories.playlists import PlaylistRepo

logger = logging.getLogger(__name__)

ACTIVE = {"queued", "downloading"}


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.error("读取 %s 失败：%s", path, exc)
        return {}


def _task_status(status: str) -> str:
    if status in ACTIVE:
        return "failed"
    mapping = {
        "completed": "completed",
        "local_exists": "local_exists",
        "failed": "failed",
        "cancelled": "cancelled",
        "waiting_for_retry": "waiting_for_retry",
    }
    return mapping.get(status, "failed")


async def migrate(legacy_data: Path, data_dir: Path, dry_run: bool = False) -> dict:
    legacy_data = Path(legacy_data).resolve()
    data_dir = Path(data_dir).resolve()
    if not legacy_data.is_dir():
        raise SystemExit(f"旧数据目录不存在：{legacy_data}")
    stats: dict[str, Any] = {
        "config": False,
        "playlists": 0,
        "tracks": 0,
        "tasks_qq": 0,
        "tasks_netease": 0,
        "credentials": [],
        "sources": 0,
        "dry_run": dry_run,
    }

    # ---------- 配置 ----------
    legacy_config = _read(legacy_data / "config.json")
    cfg = ConfigManager(data_dir)
    if legacy_config:
        patch = {k: v for k, v in legacy_config.items() if k in ("app", "download", "monitor", "notification")}
        # 旧版没有 security；notification 结构兼容
        if not dry_run:
            try:
                cfg.update(patch)
                stats["config"] = True
            except Exception as exc:
                logger.error("迁移配置失败：%s", exc)
        else:
            stats["config"] = True

    # ---------- 凭证 ----------
    cred_dir = data_dir / "credentials"
    cred_dir.mkdir(parents=True, exist_ok=True)
    for old, new in (
        ("qq_cookie.json", "qq.json"),
        ("ncm_cookie.json", "netease.json"),
        ("device.json", "device.json"),
        ("device.cache.json", "device.cache.json"),
    ):
        src = legacy_data / old
        if not src.exists():
            continue
        dst = cred_dir / new if new != "device.json" else data_dir / "device.json"
        stats["credentials"].append(new)
        if not dry_run:
            try:
                shutil.copy2(src, dst)
                if new in ("qq.json", "netease.json"):
                    dst.chmod(0o600)
            except OSError as exc:
                logger.warning("复制凭证 %s 失败：%s", src, exc)

    # ---------- 下载源 ----------
    legacy_sources = legacy_data / "sources"
    if legacy_sources.is_dir():
        dst_sources = data_dir / "sources"
        stats["sources"] = len(list(legacy_sources.glob("*.js")))
        if not dry_run:
            dst_sources.mkdir(parents=True, exist_ok=True)
            for src in legacy_sources.glob("*.js"):
                shutil.copy2(src, dst_sources / src.name)
            index = legacy_sources / "sources.json"
            if index.exists():
                shutil.copy2(index, dst_sources / "sources.json")

    if dry_run:
        # dry-run 只统计，不建库
        stats["playlists"] = len(_read(legacy_data / "monitored_playlists.json")) + len(
            _read(legacy_data / "ncm_monitored.json")
        )
        stats["tasks_qq"] = len(_read(legacy_data / "download_tasks.json"))
        stats["tasks_netease"] = len(_read(legacy_data / "ncm_tasks.json"))
        return stats

    # ---------- 数据库 ----------
    db = Database(data_dir / "music.db")
    await db.connect()
    playlists = PlaylistRepo(db)
    try:
        # QQ 监控歌单
        for pid, info in _read(legacy_data / "monitored_playlists.json").items():
            if not isinstance(info, dict):
                continue
            title = info.get("title") or f"歌单 {pid}"
            row = await playlists.upsert("qq", str(pid), title)
            await playlists.set_monitored(row["id"], True)
            await playlists.update_settings(
                row["id"],
                download_dir=str(info.get("download_dir", "") or ""),
                date_folder=bool(info.get("date_folder", False)),
            )
            known = info.get("known_song_mids") or []
            await playlists.add_tracks(row["id"], [str(x) for x in known])
            stats["playlists"] += 1
            stats["tracks"] += len(known)

        # 网易云监控歌单
        for pid, info in _read(legacy_data / "ncm_monitored.json").items():
            if not isinstance(info, dict):
                continue
            title = info.get("title") or f"歌单 {pid}"
            row = await playlists.upsert("netease", str(pid), title, info.get("cover", "") or "")
            await playlists.set_monitored(row["id"], True)
            await playlists.update_settings(
                row["id"],
                download_dir=str(info.get("download_dir", "") or ""),
                date_folder=bool(info.get("date_folder", False)),
            )
            known = info.get("known_ids") or []
            await playlists.add_tracks(row["id"], [str(x) for x in known])
            stats["playlists"] += 1
            stats["tracks"] += len(known)

        # QQ 任务
        for mid, task in _read(legacy_data / "download_tasks.json").items():
            if not isinstance(task, dict):
                continue
            await _insert_task(
                db,
                platform="qq",
                track_id=str(mid),
                song_name=task.get("song_name") or "未知歌曲",
                artist="",
                album="",
                cover="",
                task=task,
            )
            stats["tasks_qq"] += 1

        # 网易云任务
        for sid, task in _read(legacy_data / "ncm_tasks.json").items():
            if not isinstance(task, dict):
                continue
            song = task.get("song") or {}
            await _insert_task(
                db,
                platform="netease",
                track_id=str(sid),
                song_name=task.get("song_name") or song.get("name") or "未知歌曲",
                artist=", ".join(a.get("name", "") for a in song.get("singer", []) or []),
                album=song.get("album", ""),
                cover=song.get("cover", ""),
                task=task,
            )
            stats["tasks_netease"] += 1

        await db.set_state("migrated_from_v1", {"at": int(time.time()), "legacy": str(legacy_data), "stats": stats})
    finally:
        await db.close()

    return stats


async def _insert_task(
    db: Database,
    *,
    platform: str,
    track_id: str,
    song_name: str,
    artist: str,
    album: str,
    cover: str,
    task: dict,
) -> None:
    now = int(time.time())
    status = _task_status(str(task.get("status") or ""))
    progress = 100 if status in ("completed", "local_exists") else int(task.get("progress") or 0)
    await db.execute(
        """
        INSERT INTO download_tasks(
          platform, track_id, song_name, artist, album, cover_url, duration, status, quality, progress,
          error, download_dir, date_folder, playlist_mode, force, file_path, file_size, retry_at, created_at, updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(platform, track_id) DO UPDATE SET
          song_name=excluded.song_name, artist=excluded.artist, album=excluded.album,
          cover_url=excluded.cover_url, status=excluded.status, quality=excluded.quality,
          progress=excluded.progress, error=excluded.error, download_dir=excluded.download_dir,
          date_folder=excluded.date_folder, playlist_mode=excluded.playlist_mode,
          force=excluded.force, file_path=excluded.file_path, file_size=excluded.file_size,
          retry_at=excluded.retry_at, updated_at=excluded.updated_at
        """,
        (
            platform,
            str(track_id),
            song_name,
            artist,
            album,
            cover,
            int(task.get("duration") or 0),
            status,
            task.get("quality") or "",
            progress,
            task.get("error") or ("程序重启导致中断" if str(task.get("status")) in ACTIVE else None),
            task.get("download_dir") or "",
            1 if task.get("date_folder") else 0,
            1 if task.get("playlist_mode") else 0,
            1 if task.get("force") else 0,
            task.get("file_path"),
            task.get("file_size"),
            task.get("retry_at"),
            now,
            now,
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Music Monitor v1 → v2 数据迁移")
    parser.add_argument("--legacy-data", required=True, help="旧 data 目录（含 config.json 等）")
    parser.add_argument("--data-dir", default="data", help="新数据目录，默认 ./data")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写任何文件")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    stats = asyncio.run(migrate(Path(args.legacy_data), Path(args.data_dir), args.dry_run))
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
