"""平台账号与登录 API。"""

from __future__ import annotations

import asyncio
import base64
import io
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import get_services, require_auth
from app.context import Services
from app.providers.base import Account

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/accounts", tags=["accounts"], dependencies=[Depends(require_auth)])


class PhoneBody(BaseModel):
    phone: str
    country_code: int = 86


class PhoneLoginBody(BaseModel):
    phone: str
    code: str
    country_code: int = 86


class CookieBody(BaseModel):
    cookie: str


def _account_dict(acc: Account | None, row: dict | None = None) -> dict:
    # 登录态以实时 provider 结果为准；DB 行只提供冷却时间等非敏感状态
    return {
        "platform": acc.platform if acc else (row or {}).get("platform", ""),
        "logged_in": bool(acc),
        "nickname": acc.nickname if acc else "",
        "avatar_url": acc.avatar_url if acc else "",
        "user_id": acc.user_id if acc else "",
        "cooldown_until": int((row or {}).get("cooldown_until", 0) or 0),
    }


@router.get("")
async def list_accounts(services: Services = Depends(get_services)) -> dict:
    rows = await services.accounts.all()

    async def one(platform):
        provider = services.providers.get(platform)
        try:
            acc = await asyncio.wait_for(provider.account(), timeout=10)
        except Exception as exc:
            logger.warning("获取 %s 账号信息失败：%s", platform, exc)
            acc = None
        row = rows.get(platform)
        if acc:
            try:
                await services.accounts.upsert(
                    platform,
                    display_name=acc.nickname,
                    avatar_url=acc.avatar_url,
                    logged_in=True,
                    cooldown_until=int((row or {}).get("cooldown_until", 0) or 0),
                )
            except Exception:
                pass
        return platform, _account_dict(acc, row)

    results = await asyncio.gather(*(one(p) for p in services.providers.providers))
    return {"accounts": {platform: data for platform, data in results}}


@router.post("/{platform}/logout")
async def logout_platform(platform: str, services: Services = Depends(get_services)) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    await provider.logout()
    await services.accounts.upsert(platform, logged_in=False)
    return {"status": "success", "message": "已退出登录"}


@router.get("/{platform}/login/qr")
async def login_qr(
    platform: str,
    type: str = Query(default="", description="QQ 平台可选 QQ / WX"),
    services: Services = Depends(get_services),
) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        if platform == "qq":
            data = await provider.login_qrcode(type or "QQ")
            return {
                "kind": "image",
                "image": "data:image/png;base64," + base64.b64encode(data.data or b"").decode(),
                "login_type": data.login_type,
            }
        data = await provider.login_qrcode()
        svg = _qr_svg(data.url)
        return {"kind": "url", "url": data.url, "key": data.key, "image": svg}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取二维码失败：{exc}")


def _qr_svg(text: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg

        image = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
        buffer = io.BytesIO()
        image.save(buffer)
        return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode()
    except Exception as exc:
        logger.warning("生成二维码失败：%s", exc)
        return ""


@router.get("/{platform}/login/qr/status")
async def login_qr_status(platform: str, services: Services = Depends(get_services)) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        result = await provider.poll_qrcode()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"检查扫码状态失败：{exc}")
    if result.get("status") == "success" or result.get("code") == 803:
        acc = await provider.account()
        if acc:
            await services.accounts.upsert(
                platform, display_name=acc.nickname, avatar_url=acc.avatar_url, logged_in=True
            )
            result["account"] = _account_dict(acc)
    return result


@router.post("/{platform}/login/sms")
async def login_sms(platform: str, body: PhoneBody, services: Services = Depends(get_services)) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        return await provider.send_sms(body.phone, body.country_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"发送验证码失败：{exc}")


@router.post("/{platform}/login/phone")
async def login_phone(platform: str, body: PhoneLoginBody, services: Services = Depends(get_services)) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        result = await provider.login_phone(body.phone, body.code, body.country_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result.get("status") == "success":
        acc = await provider.account()
        if acc:
            await services.accounts.upsert(
                platform, display_name=acc.nickname, avatar_url=acc.avatar_url, logged_in=True
            )
            result["account"] = _account_dict(acc)
    return result


@router.post("/{platform}/login/cookie")
async def login_cookie(platform: str, body: CookieBody, services: Services = Depends(get_services)) -> dict:
    try:
        provider = services.providers.get(platform)
    except KeyError:
        raise HTTPException(status_code=404, detail="未知平台")
    try:
        acc = await provider.login_cookie(body.cookie)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await services.accounts.upsert(
        platform, display_name=acc.nickname, avatar_url=acc.avatar_url, logged_in=True
    )
    return {"status": "success", "account": _account_dict(acc), "message": f"登录成功，欢迎 {acc.nickname}"}
