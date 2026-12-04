"""总览聚合 API。"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends

from app.api.accounts import _account_dict
from app.api.deps import get_services, require_auth, task_public
from app.context import Services

router = APIRouter(prefix="/api", tags=["dashboard"], dependencies=[Depends(require_auth)])


@router.get("/dashboard")
async def dashboard(services: Services = Depends(get_services)) -> dict:
    rows = await services.accounts.all()

    async def one(platform):
        provider = services.providers.get(platform)
        try:
            acc = await asyncio.wait_for(provider.account(), timeout=8)
        except Exception:
            acc = None
        return platform, _account_dict(acc, rows.get(platform))

    accounts = {platform: data for platform, data in await asyncio.gather(*(one(p) for p in services.providers.providers))}

    monitored = await services.playlists.monitored()
    playlists = []
    for row in monitored[:8]:
        playlists.append(
            {
                **row,
                "platform_name": services.providers.platform_name(row["platform"]),
                "resolved_dir": row["download_dir"]
                or services.library.default_playlist_dir(row["title"], row["platform_playlist_id"]),
                "track_count": await services.playlists.track_count(row["id"]),
            }
        )
    counts = await services.tasks.counts()
    active = await services.tasks.progress_summary()
    recent_tasks = [task_public(t) for t in await services.tasks.recent(8)]
    batches = await services.batches.recent(5)
    health = await services.monitor.health()
    library_count = 0
    try:
        library_count = await services.library.count_library()
    except Exception:
        pass
    return {
        "accounts": accounts,
        "monitor": {"health": health, "playlists": playlists, "count": len(monitored)},
        "tasks": {
            "counts": counts,
            "active": active,
            "recent": recent_tasks,
            "completed_total": counts.get("completed", 0) + counts.get("local_exists", 0),
        },
        "batches": batches,
        "library_count": library_count,
        "supervisor": services.supervisor.snapshot(),
        "server_time": int(time.time()),
        "version": __import__("app").__version__,
    }
