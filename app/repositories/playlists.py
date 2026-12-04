"""监控歌单与已知曲目集合。"""

from __future__ import annotations

import time
from typing import Any

from app.core.db import Database


def row_to_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "platform": row["platform"],
        "platform_playlist_id": row["platform_playlist_id"],
        "title": row["title"],
        "cover_url": row["cover_url"] or "",
        "monitored": bool(row["monitored"]),
        "download_dir": row["download_dir"] or "",
        "date_folder": bool(row["date_folder"]),
        "last_check_at": row["last_check_at"],
        "last_success_at": row["last_success_at"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class PlaylistRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(
        self, platform: str, playlist_id: str, title: str, cover_url: str = ""
    ) -> dict:
        now = int(time.time())
        await self.db.execute(
            """
            INSERT INTO playlists(platform, platform_playlist_id, title, cover_url, created_at, updated_at)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(platform, platform_playlist_id) DO UPDATE SET
              title=excluded.title,
              cover_url=CASE WHEN excluded.cover_url<>'' THEN excluded.cover_url ELSE playlists.cover_url END,
              updated_at=excluded.updated_at
            """,
            (platform, str(playlist_id), title, cover_url, now, now),
        )
        row = await self.db.fetchone(
            "SELECT * FROM playlists WHERE platform=? AND platform_playlist_id=?",
            (platform, str(playlist_id)),
        )
        return row_to_dict(row)

    async def get(self, playlist_row_id: int) -> dict | None:
        row = await self.db.fetchone("SELECT * FROM playlists WHERE id=?", (playlist_row_id,))
        return row_to_dict(row) if row else None

    async def get_by_key(self, platform: str, playlist_id: str) -> dict | None:
        row = await self.db.fetchone(
            "SELECT * FROM playlists WHERE platform=? AND platform_playlist_id=?",
            (platform, str(playlist_id)),
        )
        return row_to_dict(row) if row else None

    async def monitored(self, platform: str | None = None) -> list[dict]:
        sql = "SELECT * FROM playlists WHERE monitored=1"
        params: list[Any] = []
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        sql += " ORDER BY updated_at DESC"
        rows = await self.db.fetchall(sql, params)
        return [row_to_dict(r) for r in rows]

    async def all(self) -> list[dict]:
        rows = await self.db.fetchall("SELECT * FROM playlists ORDER BY monitored DESC, updated_at DESC")
        return [row_to_dict(r) for r in rows]

    async def set_monitored(self, playlist_row_id: int, monitored: bool) -> None:
        await self.db.execute(
            "UPDATE playlists SET monitored=?, updated_at=strftime('%s','now') WHERE id=?",
            (1 if monitored else 0, playlist_row_id),
        )

    async def update_settings(
        self, playlist_row_id: int, download_dir: str | None = None, date_folder: bool | None = None
    ) -> None:
        fields = ["updated_at=strftime('%s','now')"]
        params: list[Any] = []
        if download_dir is not None:
            fields.append("download_dir=?")
            params.append(download_dir.strip())
        if date_folder is not None:
            fields.append("date_folder=?")
            params.append(1 if date_folder else 0)
        params.append(playlist_row_id)
        await self.db.execute(f"UPDATE playlists SET {', '.join(fields)} WHERE id=?", params)

    async def record_check(self, playlist_row_id: int, *, success: bool, error: str = "") -> None:
        now = int(time.time())
        if success:
            await self.db.execute(
                "UPDATE playlists SET last_check_at=?, last_success_at=?, last_error=NULL, updated_at=? WHERE id=?",
                (now, now, now, playlist_row_id),
            )
        else:
            await self.db.execute(
                "UPDATE playlists SET last_check_at=?, last_error=?, updated_at=? WHERE id=?",
                (now, error[:500], now, playlist_row_id),
            )

    # ---------- known tracks ----------
    async def known_ids(self, playlist_row_id: int) -> set[str]:
        rows = await self.db.fetchall(
            "SELECT track_id FROM playlist_tracks WHERE playlist_id=?", (playlist_row_id,)
        )
        return {str(r["track_id"]) for r in rows}

    async def add_tracks(self, playlist_row_id: int, track_ids: list[str]) -> None:
        if not track_ids:
            return
        now = int(time.time())
        await self.db.executemany(
            "INSERT INTO playlist_tracks(playlist_id, track_id, first_seen_at, last_seen_at) VALUES(?,?,?,?) "
            "ON CONFLICT(playlist_id, track_id) DO UPDATE SET last_seen_at=excluded.last_seen_at",
            [(playlist_row_id, str(tid), now, now) for tid in track_ids],
        )

    async def remove_tracks(self, playlist_row_id: int, track_ids: list[str]) -> None:
        if not track_ids:
            return
        await self.db.executemany(
            "DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?",
            [(playlist_row_id, str(tid)) for tid in track_ids],
        )

    async def track_count(self, playlist_row_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM playlist_tracks WHERE playlist_id=?", (playlist_row_id,)
        )
        return int(row["n"]) if row else 0
