"""鉴权 API：首次设置密码、登录、登出、改密。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import get_services, require_auth
from app.context import Services
from app.core.security import COOKIE_NAME, CSRF_COOKIE, AuthError, new_csrf_token

router = APIRouter(prefix="/api/auth", tags=["auth"])


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str = Field(min_length=1, max_length=200)


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def _set_session(response: Response, request: Request, services: Services, days: int) -> str:
    token = services.auth.create_token(days)
    secure = _is_https(request)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=days * 86400,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    csrf = new_csrf_token()
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=days * 86400,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )
    return csrf


@router.get("/status")
async def status(request: Request, response: Response, services: Services = Depends(get_services)) -> dict:
    authenticated = bool(services.auth.verify_token(request.cookies.get(COOKIE_NAME, "")))
    csrf = request.cookies.get(CSRF_COOKIE, "")
    if not csrf:
        csrf = new_csrf_token()
        response.set_cookie(
            CSRF_COOKIE,
            csrf,
            max_age=30 * 86400,
            httponly=False,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
    return {
        "needs_setup": not services.auth.has_password,
        "authenticated": authenticated,
        "csrf_token": csrf,
    }


@router.post("/setup")
async def setup(
    body: PasswordBody, request: Request, response: Response, services: Services = Depends(get_services)
) -> dict:
    try:
        services.auth.setup(body.password)
    except AuthError as exc:
        raise HTTPException(status_code=409 if "已设置" in str(exc) else 422, detail=str(exc))
    csrf = _set_session(response, request, services, int(services.config.get("security.session_days", 30)))
    return {"status": "success", "csrf_token": csrf}


@router.post("/login")
async def login(
    body: PasswordBody, request: Request, response: Response, services: Services = Depends(get_services)
) -> dict:
    if not services.auth.has_password:
        raise HTTPException(status_code=409, detail="请先设置应用密码")
    if not services.auth.verify(body.password):
        raise HTTPException(status_code=401, detail="密码不正确")
    csrf = _set_session(response, request, services, int(services.config.get("security.session_days", 30)))
    return {"status": "success", "csrf_token": csrf}


@router.post("/logout")
async def logout(
    response: Response, services: Services = Depends(get_services), _=Depends(require_auth)
) -> dict:
    services.auth.logout_all()
    response.delete_cookie(COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"status": "success"}


@router.post("/password")
async def change_password(
    body: ChangePasswordBody,
    request: Request,
    response: Response,
    services: Services = Depends(get_services),
    _=Depends(require_auth),
) -> dict:
    try:
        services.auth.change_password(body.old_password, body.new_password)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    csrf = _set_session(response, request, services, int(services.config.get("security.session_days", 30)))
    return {"status": "success", "csrf_token": csrf}
