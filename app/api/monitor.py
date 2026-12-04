"""监控歌单 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import get_services, require_auth
from app.context import Services

router = APIRouter(prefix="/api/monitor", tags=["monitor"], dependencies=[Depends(require_auth)])


class MonitorSettingsBody(BaseModel):
    download_dir: str | None = None
    date_folder: bool | None = None


class DownloadAllBody(BaseModel):
    platform: str | None = None


@router.get("")
async def list_monitor(
    platform: str = Query(default=""), services: Services = Depends(get_services)
) -> dict:
    rows = await services.playlists.monitored(platform or None)
    health = await services.monitor.health()
    out = []
    for row in rows:
        count = await services.playlists.track_count(row["id"])
        out.append(
            {
                **row,
                "platform_name": services.providers.platform_name(row["platform"]),
                "resolved_dir": row["download_dir"]
                or services.library.default_playlist_dir(row["title"], row["platform_playlist_id"]),
                "track_count": count,
                "health": health.get(row["platform"], {}),
            }
        )
    return {"playlists": out, "health": health}


@router.post("/{platform}/{playlist_id}/toggle")
async def toggle_monitor(
    platform: str, playlist_id: str, services: Services = Depends(get_services)
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    row = await services.playlists.get_by_key(platform, playlist_id)
    if row and row["monitored"]:
        await services.playlists.set_monitored(row["id"], False)
        return {"monitored": False, "message": f"已取消监控「{row['title']}」"}
    try:
        detail = await provider.get_playlist(playlist_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取歌单失败：{exc}")
    row = await services.playlists.upsert(
        platform, playlist_id, detail.playlist.title, detail.playlist.cover_url
    )
    await services.playlists.add_tracks(row["id"], [track.id for track in detail.tracks])
    await services.playlists.set_monitored(row["id"], True)
    await services.playlists.record_check(row["id"], success=True)
    services.monitor.wake_now()
    return {
        "monitored": True,
        "message": f"已开始监控「{detail.playlist.title}」（当前 {len(detail.tracks)} 首），之后新歌会自动下载",
        "playlist": row,
    }


@router.patch("/{playlist_row_id}")
async def update_monitor(
    playlist_row_id: int,
    body: MonitorSettingsBody,
    services: Services = Depends(get_services),
) -> dict:
    row = await services.playlists.get(playlist_row_id)
    if not row:
        raise HTTPException(status_code=404, detail="监控歌单不存在")
    if body.download_dir is not None:
        text = body.download_dir.strip()
        from pathlib import Path as _Path

        if text and not _Path(text).is_absolute():
            raise HTTPException(status_code=422, detail="下载目录请填写绝对路径")
    await services.playlists.update_settings(
        playlist_row_id, download_dir=body.download_dir, date_folder=body.date_folder
    )
    updated = await services.playlists.get(playlist_row_id)
    return {"status": "success", "playlist": updated}


@router.post("/download-all")
async def download_all(
    body: DownloadAllBody | None = None, services: Services = Depends(get_services)
) -> dict:
    """一键补齐所有监控歌单（或指定平台）。"""
    platform = (body.platform if body else None) or None
    return await services.monitor.backfill_all(platform)


@router.post("/check-now")
async def check_now(services: Services = Depends(get_services)) -> dict:
    services.monitor.wake_now()
    return {"status": "success", "message": "已触发检查，稍后可在总览查看结果"}
