"""任务中心与单曲下载 API。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.api.deps import get_services, require_auth, task_public
from app.context import Services
from app.providers.base import Track
from app.services.library import human_size

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["downloads"], dependencies=[Depends(require_auth)])


class TrackDownloadBody(BaseModel):
    force: bool = False
    playlist_id: str = ""
    playlist_name: str = ""
    track: dict[str, Any] | None = None


class RemoveBody(BaseModel):
    delete_file: bool = False


class LikeBody(BaseModel):
    track: dict[str, Any] | None = None


@router.get("/tasks")
async def list_tasks(
    status: str = Query(default=""),
    platform: str = Query(default=""),
    since: int = Query(default=0),
    limit: int = Query(default=500, ge=1, le=2000),
    services: Services = Depends(get_services),
) -> dict:
    tasks = await services.tasks.list(
        status=status or None, platform=platform or None, since=since, limit=limit
    )
    counts = await services.tasks.counts()
    active = await services.tasks.progress_summary()
    return {
        "tasks": [task_public(t) for t in tasks],
        "counts": counts,
        "active": active,
        "server_time": int(__import__("time").time()),
    }


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: int, services: Services = Depends(get_services)) -> dict:
    if not await services.downloader.cancel(task_id):
        raise HTTPException(status_code=400, detail="当前状态无法取消")
    return {"status": "success", "message": "任务已取消"}


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: int, services: Services = Depends(get_services)) -> dict:
    if not await services.downloader.retry(task_id):
        raise HTTPException(status_code=400, detail="当前状态无法重试")
    return {"status": "success", "message": "已重新加入队列"}


@router.delete("/tasks/{task_id}")
async def remove_task(
    task_id: int, body: RemoveBody = Body(default=RemoveBody()), services: Services = Depends(get_services)
) -> dict:
    if not await services.downloader.remove(task_id, body.delete_file):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"status": "success", "message": "任务已移除"}


@router.post("/tasks/retry-failed")
async def retry_failed(services: Services = Depends(get_services)) -> dict:
    count = await services.downloader.retry_failed()
    return {"status": "success", "message": f"已重新加入 {count} 个失败任务", "count": count}


@router.post("/tasks/clear")
async def clear_tasks(
    kind: str = Query(default="finished"), services: Services = Depends(get_services)
) -> dict:
    count = await services.downloader.clear_finished(kind)
    return {"status": "success", "message": f"已清理 {count} 条任务记录", "count": count}


@router.post("/tracks/{platform}/{track_id}/download")
async def download_track(
    platform: str,
    track_id: str,
    body: TrackDownloadBody,
    services: Services = Depends(get_services),
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    playlist_row = None
    if body.playlist_id:
        playlist_row = await services.playlists.get_by_key(platform, body.playlist_id)
    target = (
        (playlist_row or {}).get("download_dir")
        or (
            services.library.default_playlist_dir(body.playlist_name or (playlist_row or {}).get("title", ""), body.playlist_id)
            if body.playlist_id
            else services.library.default_song_dir()
        )
    )
    if not body.force:
        existing = await services.library.find(target, body.track.get("display_name", "") if body.track else "")
        if existing:
            return {
                "status": "local_exists",
                "message": f"本地已存在，已跳过下载。\n音质: {existing['quality']}\n大小: {human_size(existing['size'])}\n文件: {existing['path']}",
                "local_info": existing,
            }
    if body.track:
        track = Track(
            id=str(body.track.get("id") or track_id),
            name=body.track.get("name", ""),
            artists=list(body.track.get("artists") or []),
            album=body.track.get("album", ""),
            cover_url=body.track.get("cover", ""),
            duration=int(body.track.get("duration") or 0),
            year=body.track.get("year", ""),
            track_no=int(body.track.get("track_no") or 0),
        )
    else:
        try:
            track = await provider.get_track(track_id)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"获取歌曲信息失败：{exc}")
        if not track:
            raise HTTPException(status_code=404, detail="歌曲不存在")
    task_id = await services.downloader.enqueue(
        platform,
        track,
        download_dir=target,
        playlist_mode=bool(body.playlist_id),
        date_folder=bool((playlist_row or {}).get("date_folder")),
        force=body.force,
        title_hint=body.playlist_name,
        playlist_id=body.playlist_id,
    )
    if not task_id:
        return {"status": "skipped", "message": "任务已在队列中或已完成"}
    return {"status": "queued", "message": "已加入下载队列", "task_id": task_id}


@router.post("/tracks/{platform}/{track_id}/like")
async def like_track(
    platform: str,
    track_id: str,
    body: LikeBody,
    services: Services = Depends(get_services),
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        ok = await provider.add_to_favorites(track_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"收藏失败：{exc}")
    if not ok:
        raise HTTPException(status_code=502, detail="平台没有确认收藏成功")

    track = None
    if body.track:
        track = Track(
            id=str(body.track.get("id") or track_id),
            name=body.track.get("name", ""),
            artists=list(body.track.get("artists") or []),
            album=body.track.get("album", ""),
            cover_url=body.track.get("cover", ""),
            duration=int(body.track.get("duration") or 0),
            year=body.track.get("year", ""),
            track_no=int(body.track.get("track_no") or 0),
        )
    else:
        try:
            track = await provider.get_track(track_id)
        except Exception as exc:
            logger.warning("收藏后获取歌曲信息失败：%s", exc)
            track = None

    if not track:
        return {
            "status": "success",
            "liked": True,
            "download_status": "skipped",
            "message": "已收藏到平台「我喜欢」；未能获取歌曲信息，未加入下载",
        }

    favorites_id = await provider.get_favorites_playlist_id()
    row = await services.playlists.get_by_key(platform, favorites_id) if favorites_id else None
    if row and row.get("monitored"):
        target = row.get("download_dir") or services.library.default_playlist_dir(
            row.get("title") or "我喜欢", favorites_id
        )
        playlist_mode = True
        date_folder = bool(row.get("date_folder"))
        title_hint = row.get("title") or "我喜欢"
    else:
        target = services.library.default_song_dir()
        playlist_mode = False
        date_folder = False
        title_hint = ""

    existing = await services.library.find(target, track.display_name)
    if existing:
        services.monitor.wake_now()
        return {
            "status": "success",
            "liked": True,
            "download_status": "local_exists",
            "message": "已收藏到平台「我喜欢」；本地已存在，未重复下载",
            "local_info": existing,
        }

    task_id = await services.downloader.enqueue(
        platform,
        track,
        download_dir=target,
        playlist_mode=playlist_mode,
        date_folder=date_folder,
        title_hint=title_hint,
        playlist_id=favorites_id if playlist_mode else "",
    )
    services.monitor.wake_now()
    if not task_id:
        return {
            "status": "success",
            "liked": True,
            "download_status": "exists",
            "message": "已收藏到平台「我喜欢」；歌曲已在队列或已完成",
        }
    return {
        "status": "success",
        "liked": True,
        "download_status": "queued",
        "task_id": task_id,
        "message": "已收藏到平台「我喜欢」，并加入下载队列",
    }


@router.get("/files/{task_id}")
async def download_file(task_id: int, services: Services = Depends(get_services)):
    task = await services.tasks.get(task_id)
    if not task or not task.get("file_path"):
        raise HTTPException(status_code=404, detail="文件不存在")
    path = Path(task["file_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="本地文件已被删除")
    from app.core.paths import is_within

    roots = [services.library.downloads_root(), services.library.default_song_dir()]
    if not any(root and is_within(path, root) for root in roots):
        raise HTTPException(status_code=403, detail="文件不在允许的下载目录内")
    quoted = quote(path.name)
    return FileResponse(
        path,
        filename=path.name,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )
