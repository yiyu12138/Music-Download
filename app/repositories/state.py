"""批次、账号状态、通知记录。"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app.core.db import Database


class BatchRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self, *, platform: str, title: str, source: str, total: int, playlist_id: int | None = None
    ) -> str:
        batch_id = uuid.uuid4().hex
        await self.db.execute(
            "INSERT INTO batches(id, playlist_id, platform, title, source, total, status, created_at) "
            "VALUES(?,?,?,?,?,?, 'running', ?)",
            (batch_id, playlist_id, platform, title, source, total, int(time.time())),
        )
        return batch_id

    async def get(self, batch_id: str) -> dict | None:
        row = await self.db.fetchone("SELECT * FROM batches WHERE id=?", (batch_id,))
        if not row:
            return None
        data = dict(row)
        try:
            data["stats"] = json.loads(data.pop("stats_json") or "{}")
        except Exception:
            data["stats"] = {}
        return data

    async def running(self) -> list[dict]:
        rows = await self.db.fetchall("SELECT * FROM batches WHERE status='running' ORDER BY created_at")
        return [dict(r) for r in rows]

    async def finish(self, batch_id: str, stats: dict[str, Any]) -> None:
        await self.db.execute(
            "UPDATE batches SET status='reported', stats_json=?, finished_at=? WHERE id=?",
            (json.dumps(stats, ensure_ascii=False), int(time.time()), batch_id),
        )

    async def mark_abandoned(self, batch_id: str) -> None:
        await self.db.execute("UPDATE batches SET status='abandoned' WHERE id=?", (batch_id,))

    async def set_total(self, batch_id: str, total: int) -> None:
        await self.db.execute("UPDATE batches SET total=? WHERE id=?", (max(0, int(total)), batch_id))

    async def recent(self, limit: int = 20) -> list[dict]:
        rows = await self.db.fetchall("SELECT * FROM batches ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]


class AccountRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(
        self,
        platform: str,
        *,
        display_name: str = "",
        avatar_url: str = "",
        logged_in: bool = False,
        cooldown_until: int = 0,
        last_error: str = "",
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO accounts(platform, display_name, avatar_url, logged_in, checked_at, cooldown_until, last_error)
            VALUES(?,?,?,?,strftime('%s','now'),?,?)
            ON CONFLICT(platform) DO UPDATE SET
              display_name=excluded.display_name,
              avatar_url=excluded.avatar_url,
              logged_in=excluded.logged_in,
              checked_at=strftime('%s','now'),
              cooldown_until=excluded.cooldown_until,
              last_error=excluded.last_error
            """,
            (platform, display_name, avatar_url, 1 if logged_in else 0, cooldown_until, last_error),
        )

    async def get(self, platform: str) -> dict | None:
        row = await self.db.fetchone("SELECT * FROM accounts WHERE platform=?", (platform,))
        return dict(row) if row else None

    async def all(self) -> dict[str, dict]:
        rows = await self.db.fetchall("SELECT * FROM accounts")
        return {r["platform"]: dict(r) for r in rows}

    async def set_cooldown(self, platform: str, until: int) -> None:
        await self.db.execute(
            "INSERT INTO accounts(platform, cooldown_until, checked_at) VALUES(?,?,strftime('%s','now')) "
            "ON CONFLICT(platform) DO UPDATE SET cooldown_until=excluded.cooldown_until",
            (platform, until),
        )

    async def get_cooldown(self, platform: str) -> int:
        row = await self.db.fetchone("SELECT cooldown_until FROM accounts WHERE platform=?", (platform,))
        return int(row["cooldown_until"]) if row else 0


class NotificationRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def log(self, channel: str, ok: bool, error: str = "", batch_id: str | None = None) -> None:
        await self.db.execute(
            "INSERT INTO notification_log(batch_id, channel, ok, error, created_at) VALUES(?,?,?,?,?)",
            (batch_id, channel, 1 if ok else 0, error[:500], int(time.time())),
        )

    async def recent(self, limit: int = 50) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT * FROM notification_log ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in rows]
