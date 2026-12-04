"""歌单浏览与整单下载。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_services, require_auth
from app.context import Services
from app.services.library import describe_file

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/playlists", tags=["playlists"], dependencies=[Depends(require_auth)])


async def annotate_tracks(
    services: Services, platform: str, tracks, directory: str
) -> list[dict]:
    task_map = await services.tasks.map_by_keys(platform, [t.id for t in tracks])
    index = await services.library.index(directory)
    out = []
    for track in tracks:
        item = track.to_public()
        task = task_map.get(track.id) or {}
        local_path = index.find(track.display_name)
        local_info = describe_file(local_path) if local_path else None
        status = task.get("status")
        if status in ("queued", "downloading", "waiting_for_retry", "failed", "cancelled"):
            item["status"] = status
        elif local_info:
            item["status"] = "local_exists"
        elif status == "completed":
            item["status"] = "completed"
        else:
            item["status"] = None
        item["progress"] = task.get("progress", 0)
        item["quality"] = (local_info or {}).get("quality") or task.get("quality") or ""
        item["local_info"] = local_info
        item["task_id"] = task.get("id")
        out.append(item)
    return out


@router.get("")
async def list_playlists(
    platform: str = Query(...), services: Services = Depends(get_services)
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        playlists = await provider.list_playlists()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取歌单失败：{exc}")
    monitored_rows = await services.playlists.monitored(platform)
    monitored_ids = {row["platform_playlist_id"] for row in monitored_rows}
    return {
        "platform": platform,
        "playlists": [
            {
                "id": pl.id,
                "title": pl.title,
                "cover": pl.cover_url,
                "track_count": pl.track_count,
                "kind": pl.kind,
                "monitored": pl.id in monitored_ids,
            }
            for pl in playlists
        ],
    }


@router.get("/{platform}/{playlist_id}")
async def playlist_detail(
    platform: str, playlist_id: str, services: Services = Depends(get_services)
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        detail = await provider.get_playlist(playlist_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取歌单失败：{exc}")
    row = await services.playlists.get_by_key(platform, playlist_id)
    target = (row or {}).get("download_dir") or services.library.default_playlist_dir(
        detail.playlist.title, playlist_id
    )
    tracks = await annotate_tracks(services, platform, detail.tracks, target)
    return {
        "platform": platform,
        "id": playlist_id,
        "title": detail.playlist.title,
        "cover": detail.playlist.cover_url,
        "dir": target,
        "monitored": bool((row or {}).get("monitored")),
        "date_folder": bool((row or {}).get("date_folder")),
        "tracks": tracks,
    }


@router.post("/{platform}/{playlist_id}/download")
async def download_playlist(
    platform: str, playlist_id: str, services: Services = Depends(get_services)
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        detail = await provider.get_playlist(playlist_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取歌单失败：{exc}")
    row = await services.playlists.get_by_key(platform, playlist_id)
    target = (row or {}).get("download_dir") or services.library.default_playlist_dir(
        detail.playlist.title, playlist_id
    )
    index = await services.library.index(target)
    batch_id = await services.batches.create(
        platform=platform,
        playlist_id=(row or {}).get("id"),
        title=detail.playlist.title,
        source="manual",
        total=0,
    )
    added = skipped = 0
    for track in detail.tracks:
        if index.find(track.display_name):
            skipped += 1
            continue
        task_id = await services.downloader.enqueue(
            platform,
            track,
            batch_id=batch_id,
            download_dir=target,
            playlist_mode=True,
            date_folder=bool((row or {}).get("date_folder")),
            title_hint=detail.playlist.title,
            playlist_id=playlist_id,
        )
        if task_id:
            added += 1
        else:
            skipped += 1
    await services.batches.set_total(batch_id, added)
    if not added:
        await services.batches.mark_abandoned(batch_id)
    return {
        "status": "success",
        "message": f"「{detail.playlist.title}」已加入 {added} 首，跳过 {skipped} 首（本地已有或已在队列）",
        "added": added,
        "skipped": skipped,
        "dir": target,
        "batch_id": batch_id if added else None,
    }
