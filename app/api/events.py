"""SSE 与日志 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.api.deps import require_auth
from app.core import logging_setup
from app.core.events import bus, sse_stream

router = APIRouter(prefix="/api", tags=["events"], dependencies=[Depends(require_auth)])


@router.get("/events")
async def events() -> StreamingResponse:
    queue = await bus.subscribe()
    return StreamingResponse(
        sse_stream(queue),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/logs")
async def logs(
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    level: str = Query(default=""),
) -> dict:
    return logging_setup.get_logs(after=after, limit=limit, level=level)


@router.delete("/logs")
async def clear_logs() -> dict:
    count = logging_setup.clear()
    return {"status": "success", "cleared": count}
