"""API 依赖：服务容器、会话鉴权、CSRF。"""

from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Request

from app.context import Services
from app.core.security import COOKIE_NAME, CSRF_COOKIE


def get_services(request: Request) -> Services:
    services = getattr(request.app.state, "services", None)
    if services is None:
        raise HTTPException(status_code=503, detail="服务尚未初始化")
    return services


async def require_auth(request: Request, services: Services = Depends(get_services)) -> dict:
    payload = services.auth.verify_token(request.cookies.get(COOKIE_NAME, ""))
    if not payload:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        header = request.headers.get("x-csrf-token", "")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if not header or not cookie or not hmac.compare_digest(header, cookie):
            raise HTTPException(status_code=403, detail="CSRF 校验失败，请刷新页面")
    request.state.session = payload
    return payload


def task_public(task: dict) -> dict:
    data = dict(task)
    if data.get("file_path"):
        data["file_url"] = f"/api/files/{data['id']}" if data.get("status") in ("completed", "local_exists") else ""
    else:
        data["file_url"] = ""
    return data
