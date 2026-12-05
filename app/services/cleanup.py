"""每日维护：清理过期任务记录与封面缓存。"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from app.core.db import Database
from app.repositories.tasks import TaskRepo

logger = logging.getLogger(__name__)


class DailyCleanup:
    def __init__(self, db: Database, tasks: TaskRepo, data_dir: Path, metadata=None) -> None:
        self.db = db
        self.tasks = tasks
        self.data_dir = Path(data_dir)
        self.metadata = metadata

    async def tick(self) -> None:
        today = time.strftime("%Y-%m-%d")
        if await self.db.get_state("cleanup.last_date", "") == today:
            return
        removed_tasks = await self.tasks.clear_finished("finished", older_than_days=7)
        from app.api.covers import cleanup_cover_cache

        removed_covers = cleanup_cover_cache(self.data_dir, days=7)
        if self.metadata is not None:
            try:
                await self.metadata.audit_all()
            except Exception as exc:
                logger.warning("每日元数据审计失败：%s", exc)
        await self.db.set_state("cleanup.last_date", today)
        if removed_tasks or removed_covers:
            logger.info("每日清理：任务 %s 条，封面缓存 %s 个", removed_tasks, removed_covers)
