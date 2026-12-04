"""搜索 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_services, require_auth
from app.api.playlists import annotate_tracks
from app.context import Services

router = APIRouter(prefix="/api/search", tags=["search"], dependencies=[Depends(require_auth)])


@router.get("")
async def search(
    platform: str = Query(...),
    q: str = Query(..., min_length=1, max_length=100),
    page: int = Query(default=1, ge=1),
    num: int = Query(default=20, ge=1, le=50),
    services: Services = Depends(get_services),
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        tracks = await provider.search(q.strip(), page=page, num=num)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"搜索失败：{exc}")
    directory = services.library.default_song_dir()
    items = await annotate_tracks(services, platform, tracks, directory)
    return {"platform": platform, "query": q, "page": page, "dir": directory, "tracks": items}
