"""播放：地址解析与音频流代理（Range）。"""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_services, require_auth
from app.context import Services

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/player", tags=["player"], dependencies=[Depends(require_auth)])

_cache: dict[tuple[str, str], tuple[str, float, str, str]] = {}
_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(30.0, read=120.0),
            http2=True,
        )
    return _client


async def _resolve(services: Services, platform: str, track_id: str) -> tuple[str, str, str]:
    key = (platform, track_id)
    cached = _cache.get(key)
    if cached and cached[1] > time.time():
        return cached[0], cached[2], cached[3]
    provider = services.providers.get(platform)
    info = await provider.get_stream_url(track_id)
    if not info or not info.url:
        raise HTTPException(status_code=404, detail="无法获取播放链接（无版权、需要 VIP 或未登录）")
    _cache[key] = (info.url, time.time() + 600, info.quality, info.extension)
    return info.url, info.quality, info.extension


@router.get("/{platform}/{track_id}")
async def play_info(platform: str, track_id: str, services: Services = Depends(get_services)) -> dict:
    try:
        url, quality, extension = await _resolve(services, platform, track_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    return {
        "url": f"/api/player/{platform}/{track_id}/stream",
        "quality": quality,
        "extension": extension,
        "source_url": url,
    }


@router.get("/{platform}/{track_id}/stream")
async def stream(
    platform: str, track_id: str, request: Request, services: Services = Depends(get_services)
):
    try:
        url, _, _ = await _resolve(services, platform, track_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://music.163.com/" if platform == "netease" else "https://y.qq.com/",
        "Accept-Encoding": "identity",
    }
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header
    client = _http()
    try:
        upstream = await client.send(client.build_request("GET", url, headers=headers), stream=True)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取音频失败：{exc}")
    if upstream.status_code not in (200, 206):
        await upstream.aclose()
        raise HTTPException(status_code=502, detail=f"音频源返回 {upstream.status_code}")

    out_headers = {}
    for name in ("content-length", "content-range", "accept-ranges", "content-type"):
        value = upstream.headers.get(name)
        if value:
            out_headers[name] = value
    out_headers.setdefault("content-type", "audio/mpeg")
    out_headers["cache-control"] = "no-store"

    async def body():
        try:
            async for chunk in upstream.aiter_bytes(64 * 1024):
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=out_headers)
