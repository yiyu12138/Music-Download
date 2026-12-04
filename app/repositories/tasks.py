"""下载任务仓库：状态机与增量查询。"""

from __future__ import annotations

import time
from typing import Any

from app.core.db import Database

ACTIVE = ("queued", "downloading")
TERMINAL = ("completed", "local_exists", "failed", "cancelled")
ALL_STATUS = ("queued", "downloading", "completed", "local_exists", "failed", "waiting_for_retry", "cancelled")

FIELDS = (
    "id",
    "platform",
    "track_id",
    "batch_id",
    "song_name",
    "artist",
    "album",
    "cover_url",
    "duration",
    "status",
    "quality",
    "progress",
    "error",
    "download_dir",
    "date_folder",
    "playlist_mode",
    "force",
    "file_path",
    "file_size",
    "retry_at",
    "created_at",
    "updated_at",
)


def row_to_dict(row) -> dict[str, Any]:
    return {key: row[key] for key in FIELDS if key in row.keys()}


class TaskRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, task_id: int) -> dict | None:
        row = await self.db.fetchone("SELECT * FROM download_tasks WHERE id=?", (task_id,))
        return row_to_dict(row) if row else None

    async def get_by_key(self, platform: str, track_id: str) -> dict | None:
        row = await self.db.fetchone(
            "SELECT * FROM download_tasks WHERE platform=? AND track_id=?", (platform, str(track_id))
        )
        return row_to_dict(row) if row else None

    async def create(
        self,
        *,
        platform: str,
        track_id: str,
        song_name: str,
        artist: str = "",
        album: str = "",
        cover_url: str = "",
        duration: int = 0,
        batch_id: str | None = None,
        download_dir: str = "",
        date_folder: bool = False,
        playlist_mode: bool = False,
        force: bool = False,
    ) -> int:
        now = int(time.time())
        await self.db.execute(
            """
            INSERT INTO download_tasks(
              platform, track_id, batch_id, song_name, artist, album, cover_url, duration,
              status, progress, download_dir, date_folder, playlist_mode, force, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?, 'queued', 0, ?,?,?,?,?,?)
            ON CONFLICT(platform, track_id) DO UPDATE SET
              batch_id=COALESCE(excluded.batch_id, download_tasks.batch_id),
              song_name=excluded.song_name,
              artist=excluded.artist,
              album=excluded.album,
              cover_url=excluded.cover_url,
              duration=excluded.duration,
              status='queued',
              progress=0,
              error=NULL,
              download_dir=excluded.download_dir,
              date_folder=excluded.date_folder,
              playlist_mode=excluded.playlist_mode,
              force=excluded.force,
              retry_at=NULL,
              updated_at=excluded.updated_at
            """,
            (
                platform,
                str(track_id),
                batch_id,
                song_name,
                artist,
                album,
                cover_url,
                duration,
                download_dir,
                1 if date_folder else 0,
                1 if playlist_mode else 0,
                1 if force else 0,
                now,
                now,
            ),
        )
        # SQLite 的 lastrowid 在 ON CONFLICT DO UPDATE 时不可靠（可能返回上一次插入的 id），
        # 必须按唯一键回查真实任务 id，否则会把别的任务放进下载队列。
        row = await self.db.fetchone(
            "SELECT id FROM download_tasks WHERE platform=? AND track_id=?", (platform, str(track_id))
        )
        return int(row["id"]) if row else 0

    async def update(self, task_id: int, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in FIELDS and k not in ("id", "created_at")}
        if not allowed:
            return
        allowed["updated_at"] = int(time.time())
        sets = ", ".join(f"{key}=?" for key in allowed)
        await self.db.execute(
            f"UPDATE download_tasks SET {sets} WHERE id=?", (*allowed.values(), task_id)
        )

    async def set_status(self, task_id: int, status: str, **fields: Any) -> None:
        if status not in ALL_STATUS:
            raise ValueError(f"未知任务状态：{status}")
        await self.update(task_id, status=status, **fields)

    async def list(
        self,
        *,
        status: str | None = None,
        platform: str | None = None,
        since: int = 0,
        limit: int = 500,
    ) -> list[dict]:
        sql = "SELECT * FROM download_tasks WHERE 1=1"
        params: list[Any] = []
        if status == "active":
            sql += " AND status IN ('queued','downloading')"
        elif status == "finished":
            sql += " AND status IN ('completed','local_exists')"
        elif status and status in ALL_STATUS:
            sql += " AND status=?"
            params.append(status)
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        if since:
            sql += " AND updated_at>?"
            params.append(int(since))
        sql += " ORDER BY CASE status WHEN 'downloading' THEN 0 WHEN 'queued' THEN 1 WHEN 'waiting_for_retry' THEN 2"
        sql += " WHEN 'failed' THEN 3 ELSE 4 END, updated_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 2000)))
        rows = await self.db.fetchall(sql, params)
        return [row_to_dict(r) for r in rows]

    async def counts(self) -> dict[str, int]:
        rows = await self.db.fetchall("SELECT status, COUNT(*) AS n FROM download_tasks GROUP BY status")
        return {r["status"]: int(r["n"]) for r in rows}

    async def waiting_due(self, now: int | None = None) -> list[dict]:
        now = now or int(time.time())
        rows = await self.db.fetchall(
            "SELECT * FROM download_tasks WHERE status='waiting_for_retry' AND COALESCE(retry_at,0)<=?",
            (now,),
        )
        return [row_to_dict(r) for r in rows]

    async def reset_interrupted(self) -> int:
        rows = await self.db.fetchall(
            "SELECT id FROM download_tasks WHERE status IN ('queued','downloading')"
        )
        for row in rows:
            await self.update(
                int(row["id"]), status="failed", error="程序重启导致中断", progress=0
            )
        return len(rows)

    async def delete(self, task_id: int) -> None:
        await self.db.execute("DELETE FROM download_tasks WHERE id=?", (task_id,))

    async def clear_finished(self, kind: str = "finished") -> int:
        if kind == "all":
            row = await self.db.fetchone(
                "SELECT COUNT(*) AS n FROM download_tasks WHERE status IN ('completed','local_exists','failed','cancelled')"
            )
            await self.db.execute(
                "DELETE FROM download_tasks WHERE status IN ('completed','local_exists','failed','cancelled')"
            )
        else:
            row = await self.db.fetchone(
                "SELECT COUNT(*) AS n FROM download_tasks WHERE status IN ('completed','local_exists')"
            )
            await self.db.execute("DELETE FROM download_tasks WHERE status IN ('completed','local_exists')")
        return int(row["n"]) if row else 0

    async def batch_tasks(self, batch_id: str) -> list[dict]:
        rows = await self.db.fetchall("SELECT * FROM download_tasks WHERE batch_id=?", (batch_id,))
        return [row_to_dict(r) for r in rows]

    async def map_by_keys(self, platform: str, track_ids: list[str]) -> dict[str, dict]:
        """按 track_id 批量取任务，供歌单页标注状态。"""
        if not track_ids:
            return {}
        out: dict[str, dict] = {}
        ids = [str(x) for x in track_ids]
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = await self.db.fetchall(
                f"SELECT * FROM download_tasks WHERE platform=? AND track_id IN ({placeholders})",
                (platform, *chunk),
            )
            for row in rows:
                out[str(row["track_id"])] = row_to_dict(row)
        return out

    async def progress_summary(self) -> dict[str, int]:
        rows = await self.db.fetchall(
            "SELECT status, COUNT(*) AS n FROM download_tasks WHERE status IN ('queued','downloading') GROUP BY status"
        )
        data = {r["status"]: int(r["n"]) for r in rows}
        return {"queued": data.get("queued", 0), "downloading": data.get("downloading", 0)}

    async def recent(self, limit: int = 8) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT * FROM download_tasks ORDER BY updated_at DESC LIMIT ?", (max(1, limit),)
        )
        return [row_to_dict(r) for r in rows]
