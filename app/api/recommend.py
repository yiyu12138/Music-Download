"""MusicRadar 推荐 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_services, require_auth
from app.context import Services

router = APIRouter(
    prefix="/api/recommendations", tags=["recommendations"], dependencies=[Depends(require_auth)]
)


@router.get("")
async def recommendations(
    platform: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=60),
    refresh: bool = Query(default=False),
    services: Services = Depends(get_services),
) -> dict:
    if platform and platform not in services.providers.providers:
        raise HTTPException(status_code=404, detail="未知平台")
    return await services.recommender.feed(platform=platform, limit=limit, refresh=refresh)
