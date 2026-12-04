"""封面代理：把 QQ/网易云封面缓存到本地，前端用同源 /api/cover 加载。"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from app.api.deps import get_services, require_auth
from app.context import Services

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["covers"], dependencies=[Depends(require_auth)])

ALLOWED_HOSTS = (".gtimg.cn", ".qq.com", ".126.net")
CACHE_TTL_SECONDS = 7 * 86400
MAX_BYTES = 8 * 1024 * 1024
EXT_MEDIA = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def cover_cache_dir(data_dir: Path) -> Path:
    path = Path(data_dir) / "cache" / "covers"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cleanup_cover_cache(data_dir: Path, days: int = 7) -> int:
    cutoff = time.time() - days * 86400
    removed = 0
    directory = cover_cache_dir(data_dir)
    for entry in directory.iterdir():
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def _allowed(host: str) -> bool:
    host = (host or "").lower()
    return any(host == suffix.lstrip(".") or host.endswith(suffix) for suffix in ALLOWED_HOSTS)


def _referer(host: str) -> str:
    if "gtimg" in host or "qq.com" in host:
        return "https://y.qq.com/"
    if "126.net" in host:
        return "https://music.163.com/"
    return ""


@router.get("/cover")
async def cover(url: str = Query(..., min_length=8), services: Services = Depends(get_services)):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not _allowed(host):
        raise HTTPException(status_code=400, detail="不支持的封面地址")

    directory = cover_cache_dir(services.data_dir)
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    for ext, media in EXT_MEDIA.items():
        cached = directory / f"{digest}{ext}"
        if cached.exists():
            return FileResponse(cached, media_type=media, headers={"Cache-Control": "public, max-age=604800"})

    headers = {"User-Agent": "Mozilla/5.0"}
    referer = _referer(host)
    if referer:
        headers["Referer"] = referer
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(15.0)) as client:
            response = await client.get(url, headers=headers)
        response.raise_for_status()
        final_host = (response.url.host or "").lower()
        if not _allowed(final_host):
            raise ValueError("重定向到不允许的地址")
        media = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
        if not media.startswith("image/"):
            raise ValueError("不是图片")
        data = response.content
        if len(data) > MAX_BYTES:
            raise ValueError("图片过大")
    except Exception as exc:
        logger.warning("拉取封面失败 %s：%s", url, exc)
        raise HTTPException(status_code=502, detail="封面拉取失败")

    ext = ".png" if "png" in media else ".webp" if "webp" in media else ".jpg"
    path = directory / f"{digest}{ext}"
    tmp = path.with_suffix(ext + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=604800"})
