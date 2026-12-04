"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import (
    accounts,
    auth,
    dashboard,
    downloads,
    events,
    monitor,
    player,
    playlists,
    recommend,
    search,
    settings,
)
from app.context import build_services, start_services, stop_services
from app.core import logging_setup
from app.core.paths import data_dir

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
GATEWAY_PREFIX = "/app/music-monitor"


class PrefixMiddleware:
    """fnOS 桌面网关会把 /app/music-monitor/... 转发到 app.sock；这里剥掉前缀，
    同时保留 root_path，保证静态资源与 API 都能复用同一套路由。"""

    def __init__(self, app, prefix: str = GATEWAY_PREFIX):
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path = scope.get("path", "")
            if path == self.prefix or path.startswith(self.prefix + "/"):
                # 注意：不能设置 root_path，StaticFiles 会把它拼进文件路径导致 404
                scope["path"] = path[len(self.prefix):] or "/"
                raw = scope.get("raw_path")
                prefix_bytes = self.prefix.encode()
                if raw and (raw == prefix_bytes or raw.startswith(prefix_bytes + b"/")):
                    scope["raw_path"] = raw[len(prefix_bytes):] or b"/"
        await self.app(scope, receive, send)


def create_app(base_dir: Path | None = None) -> FastAPI:
    root = Path(base_dir) if base_dir else data_dir()
    logging_setup.setup(root, os.environ.get("MM_LOG_LEVEL", "INFO"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        services = await build_services(root)
        app.state.services = services
        await start_services(services)
        logger.info("Music Monitor v%s 已启动，数据目录：%s", __version__, root)
        try:
            yield
        finally:
            await stop_services(services)
            logger.info("Music Monitor 已关闭")

    app = FastAPI(title="Music Monitor", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(PrefixMiddleware)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; media-src 'self' blob:; font-src 'self' data:; "
            "frame-ancestors 'self'",
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": str(exc.status_code), "message": str(exc.detail)}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "请求参数不合法",
                    "detail": exc.errors(),
                }
            },
        )

    for router in (
        auth.router,
        accounts.router,
        playlists.router,
        search.router,
        downloads.router,
        monitor.router,
        dashboard.router,
        settings.router,
        events.router,
        player.router,
        recommend.router,
    ):
        app.include_router(router)

    if (WEB_DIR / "static").exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        page = WEB_DIR / "index.html"
        if page.exists():
            return FileResponse(page, media_type="text/html")
        return JSONResponse({"name": "Music Monitor", "version": __version__, "message": "前端尚未构建"})

    @app.get("/healthz", include_in_schema=False)
    async def healthz_root():
        return {"status": "ok", "version": __version__}

    @app.get("/{path:path}", include_in_schema=False)
    async def spa_fallback(path: str, request: Request):
        if path.startswith(("api/", "static/")):
            raise HTTPException(status_code=404, detail="Not Found")
        page = WEB_DIR / "index.html"
        if page.exists():
            return FileResponse(page, media_type="text/html")
        raise HTTPException(status_code=404, detail="Not Found")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    host = os.environ.get("MM_HOST", "0.0.0.0")
    port = int(os.environ.get("MM_PORT", "6696"))
    uvicorn.run("app.main:app", host=host, port=port, log_config=None, access_log=False)


if __name__ == "__main__":
    run()
