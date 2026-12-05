"""SQLite（WAL）访问层与 schema 迁移。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
  platform TEXT PRIMARY KEY,
  display_name TEXT,
  avatar_url TEXT,
  logged_in INTEGER NOT NULL DEFAULT 0,
  checked_at INTEGER,
  cooldown_until INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);

CREATE TABLE IF NOT EXISTS playlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  platform_playlist_id TEXT NOT NULL,
  title TEXT NOT NULL,
  cover_url TEXT,
  monitored INTEGER NOT NULL DEFAULT 0,
  download_dir TEXT NOT NULL DEFAULT '',
  date_folder INTEGER NOT NULL DEFAULT 0,
  last_check_at INTEGER,
  last_success_at INTEGER,
  last_error TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(platform, platform_playlist_id)
);

CREATE TABLE IF NOT EXISTS playlist_tracks (
  playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
  track_id TEXT NOT NULL,
  first_seen_at INTEGER NOT NULL,
  last_seen_at INTEGER NOT NULL,
  PRIMARY KEY (playlist_id, track_id)
);

CREATE TABLE IF NOT EXISTS batches (
  id TEXT PRIMARY KEY,
  playlist_id INTEGER REFERENCES playlists(id) ON DELETE SET NULL,
  platform TEXT NOT NULL,
  title TEXT NOT NULL,
  source TEXT NOT NULL,
  total INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'running',
  stats_json TEXT,
  created_at INTEGER NOT NULL,
  finished_at INTEGER
);

CREATE TABLE IF NOT EXISTS download_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  track_id TEXT NOT NULL,
  batch_id TEXT REFERENCES batches(id) ON DELETE SET NULL,
  song_name TEXT NOT NULL,
  artist TEXT,
  album TEXT,
  cover_url TEXT,
  duration INTEGER,
  status TEXT NOT NULL,
  quality TEXT,
  progress INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  download_dir TEXT NOT NULL DEFAULT '',
  date_folder INTEGER NOT NULL DEFAULT 0,
  playlist_mode INTEGER NOT NULL DEFAULT 0,
  force INTEGER NOT NULL DEFAULT 0,
  file_path TEXT,
  file_size INTEGER,
  retry_at INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(platform, track_id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_updated ON download_tasks(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_tasks_batch ON download_tasks(batch_id);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON download_tasks(created_at DESC);

CREATE TABLE IF NOT EXISTS metadata_audit (
  path TEXT PRIMARY KEY,
  issues TEXT NOT NULL,
  checked_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metadata_audit_checked ON metadata_audit(checked_at);

CREATE TABLE IF NOT EXISTS notification_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id TEXT,
  channel TEXT NOT NULL,
  ok INTEGER NOT NULL,
  error TEXT,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notification_created ON notification_log(created_at DESC);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("数据库尚未连接")
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.commit()
        await self._migrate()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _migrate(self) -> None:
        await self.conn.executescript(SCHEMA)
        rows = await self.fetchall("SELECT version FROM schema_migrations")
        applied = {int(r["version"]) for r in rows}
        if SCHEMA_VERSION not in applied:
            await self.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES(?, strftime('%s','now'))",
                (SCHEMA_VERSION,),
            )
        await self.conn.commit()
        logger.info("数据库就绪：%s", self.path)

    # ---------- 查询 ----------
    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, params) as cur:
            return await cur.fetchone()

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, params) as cur:
            return list(await cur.fetchall())

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        async with self._lock:
            cur = await self.conn.execute(sql, params)
            await self.conn.commit()
            return cur.lastrowid or 0

    async def executemany(self, sql: str, params: Iterable[Sequence[Any]]) -> None:
        async with self._lock:
            await self.conn.executemany(sql, list(params))
            await self.conn.commit()

    async def transaction(self, statements: Iterable[tuple[str, Sequence[Any]]]) -> None:
        async with self._lock:
            try:
                for sql, params in statements:
                    await self.conn.execute(sql, params)
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise

    async def health(self) -> bool:
        try:
            row = await self.fetchone("SELECT 1 AS ok")
            return bool(row and row["ok"] == 1)
        except Exception:
            return False

    # ---------- app_state ----------
    async def get_state(self, key: str, default: Any = None) -> Any:
        import json

        row = await self.fetchone("SELECT value FROM app_state WHERE key=?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    async def set_state(self, key: str, value: Any) -> None:
        import json

        await self.execute(
            "INSERT INTO app_state(key, value, updated_at) VALUES(?, ?, strftime('%s','now')) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False)),
        )
