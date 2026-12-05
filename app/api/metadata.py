"""元数据检查、刷新与手动编辑 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_services, require_auth
from app.context import Services

router = APIRouter(prefix="/api/metadata", tags=["metadata"], dependencies=[Depends(require_auth)])


class RefreshBody(BaseModel):
    paths: list[str] = Field(default_factory=list)


class ManualBody(BaseModel):
    path: str
    album: str | None = None
    albumartist: str | None = None
    date: str | None = None
    tracknumber: str | int | None = None
    tracktotal: str | int | None = None
    cover_url: str | None = None


@router.get("/audit")
async def audit(services: Services = Depends(get_services)) -> dict:
    return await services.metadata.audit_all()


@router.get("/summary")
async def summary(services: Services = Depends(get_services)) -> dict:
    row = await services.db.fetchone("SELECT COUNT(*) AS n FROM metadata_audit")
    return {"count": int(row["n"]) if row else 0}


@router.post("/refresh")
async def refresh(body: RefreshBody, services: Services = Depends(get_services)) -> dict:
    return await services.metadata.refresh_paths(body.paths)


@router.patch("/file")
async def update_file(body: ManualBody, services: Services = Depends(get_services)) -> dict:
    fields = {
        "album": body.album,
        "albumartist": body.albumartist,
        "date": body.date,
        "tracknumber": body.tracknumber,
        "tracktotal": body.tracktotal,
        "cover_url": body.cover_url,
    }
    return await services.metadata.manual_update(body.path, fields)
