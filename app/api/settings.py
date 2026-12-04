"""配置、通知测试、下载源管理 API。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from app import __version__
from app.api.deps import get_services, require_auth
from app.context import Services

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(require_auth)])


@router.get("/settings")
async def get_settings(services: Services = Depends(get_services)) -> dict:
    return {
        "config": services.config.public_dict(),
        "version": __version__,
        "paths": {
            "data_dir": str(services.data_dir),
            "downloads_root": services.library.downloads_root(),
            "default_song_dir": services.library.default_song_dir(),
        },
        "features": {"lxsource": services.lx.available},
    }


@router.put("/settings")
async def update_settings(patch: dict, services: Services = Depends(get_services)) -> dict:
    try:
        services.config.update(patch)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"配置校验失败：{exc}")
    services.downloader.resize(services.config.get("download.max_concurrent", 3))
    return {"status": "success", "message": "配置已保存并生效", "config": services.config.public_dict()}


@router.post("/settings/reset")
async def reset_settings(services: Services = Depends(get_services)) -> dict:
    services.config.reset()
    services.downloader.resize(services.config.get("download.max_concurrent", 3))
    return {"status": "success", "message": "配置已恢复默认", "config": services.config.public_dict()}


@router.post("/settings/notification/test")
async def test_notification(services: Services = Depends(get_services)) -> dict:
    results = await services.notifier.send("这是一条测试通知。收到说明通知渠道配置正确。", "Music Monitor 测试通知")
    enabled = {
        key: value
        for key, value in results.items()
        if (services.config.get(f"notification.{key}") or {}).get("enabled")
    }
    if not enabled:
        return {"status": "none", "message": "没有启用任何通知渠道", "results": results}
    names = {"webhook": "Webhook", "bark": "Bark", "wecom": "企业微信", "telegram": "Telegram"}
    ok = [names[key] for key, value in enabled.items() if value]
    bad = [names[key] for key, value in enabled.items() if not value]
    message = ("发送成功：" + "、".join(ok)) if ok else ""
    if bad:
        message += ("；" if message else "") + "发送失败：" + "、".join(bad) + "（详情见日志）"
    return {"status": "success" if not bad else "partial", "message": message, "results": enabled}


@router.get("/healthz")
async def healthz(services: Services = Depends(get_services)) -> dict:
    snapshot = services.supervisor.snapshot()
    monitor = await services.monitor.health()
    return {
        "status": "ok" if await services.db.health() else "degraded",
        "version": __version__,
        "db": await services.db.health(),
        "loops": snapshot,
        "monitor": monitor,
        "auth_required": services.auth.has_password,
    }


# ---------------- 下载源 ----------------
class SourceAddBody(BaseModel):
    url: str | None = None
    script: str | None = None


class SourceToggleBody(BaseModel):
    enabled: bool


class SourceMoveBody(BaseModel):
    delta: int


class SourceTestBody(BaseModel):
    platform: str = "qq"
    songmid: str
    name: str = ""
    singer: str = ""


@router.get("/sources")
async def list_sources(services: Services = Depends(get_services)) -> dict:
    return {"available": services.lx.available, "sources": services.lx.list()}


@router.post("/sources")
async def add_source(body: SourceAddBody, services: Services = Depends(get_services)) -> dict:
    try:
        if body.url:
            item = await services.lx.add_from_url(body.url)
        elif body.script:
            item = await services.lx.add(body.script)
        else:
            raise ValueError("请提供脚本链接或脚本内容")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"添加失败：{exc}")
    return {"message": f"已添加「{item['name']}」", "source": item}


@router.post("/sources/upload")
async def upload_source(
    file: UploadFile = File(...), services: Services = Depends(get_services)
) -> dict:
    raw = await file.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", "replace")
    try:
        item = await services.lx.add(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"message": f"已添加「{item['name']}」", "source": item}


@router.delete("/sources/{sid}")
async def delete_source(sid: str, services: Services = Depends(get_services)) -> dict:
    try:
        await services.lx.remove(sid)
    except KeyError:
        raise HTTPException(status_code=404, detail="源不存在")
    return {"message": "已删除"}


@router.post("/sources/{sid}/toggle")
async def toggle_source(
    sid: str, body: SourceToggleBody, services: Services = Depends(get_services)
) -> dict:
    try:
        item = await services.lx.set_enabled(sid, body.enabled)
    except KeyError:
        raise HTTPException(status_code=404, detail="源不存在")
    return {"message": "已启用" if body.enabled else "已停用", "source": item}


@router.post("/sources/{sid}/reload")
async def reload_source(sid: str, services: Services = Depends(get_services)) -> dict:
    try:
        item = await services.lx.reload(sid)
    except KeyError:
        raise HTTPException(status_code=404, detail="源不存在")
    message = "已重新加载" if item.get("loaded") else f"重新加载失败：{item.get('error') or '未知错误'}"
    return {"message": message, "source": item}


@router.post("/sources/{sid}/move")
async def move_source(
    sid: str, body: SourceMoveBody, services: Services = Depends(get_services)
) -> dict:
    try:
        await services.lx.move(sid, body.delta)
    except KeyError:
        raise HTTPException(status_code=404, detail="源不存在")
    return {"sources": services.lx.list()}


@router.post("/sources/{sid}/test")
async def test_source(
    sid: str, body: SourceTestBody, services: Services = Depends(get_services)
) -> dict:
    info = {"songmid": body.songmid, "name": body.name, "singer": body.singer}
    try:
        result = await services.lx.test(sid, body.platform, info)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"测试失败：{exc}")
    return {"message": f"成功获取 {result['quality']} 链接", **result}
