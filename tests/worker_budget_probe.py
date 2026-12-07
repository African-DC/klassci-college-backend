"""Disposable CI ASGI probe; never included in the production image."""

import asyncio
import os
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.core.config import settings
from app.core.middleware import TenantMiddleware

assert os.environ.get("GITHUB_ACTIONS") == "true"
assert settings.APP_ENV == "test"
assert settings.API_WORKERS == 2
assert settings.REDIS_URL == "redis://localhost:6379"
root = Path(os.environ["UPLOAD_BUDGET_PROBE_DIR"])


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"worker": os.getpid()})


async def upload(request: Request) -> JSONResponse:
    token = request.path_params["token"]
    assert await request.body() == b"synthetic upload"
    (root / f"entered-{token}").write_text(str(os.getpid()))
    async with asyncio.timeout(20):
        while not (root / "release").exists():
            await asyncio.sleep(0.02)
    return JSONResponse({"worker": os.getpid()})


inner = TenantMiddleware(
    Starlette(
        routes=[
            Route("/health", health),
            Route("/public/upload-handoff/local/{token}", upload, methods=["POST"]),
        ]
    )
)


async def app(scope, receive, send):
    # Observe arrival before the genuine middleware takes its upload slot.
    if scope["type"] == "http" and scope.get("method") == "POST":
        token = scope["path"].rsplit("/", 1)[-1]
        assert token.isalnum()
        (root / f"arrived-{token}").write_text(str(os.getpid()))
    await inner(scope, receive, send)
