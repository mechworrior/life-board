"""FastAPI application factory."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlmodel import SQLModel

from lifeboard.core import auth_routes, registry
from lifeboard.core.api_http import ApiHttpMiddleware
from lifeboard.core.auth import AuthMiddleware
from lifeboard.core.db import require_migrated
from lifeboard.core.framing import FramingMiddleware
from lifeboard.core.jobs import run_jobs
from lifeboard.core.json_body import JsonBodyMiddleware
from lifeboard.core.log import configure_logging
from lifeboard.core.mcp_server import McpMiddleware, McpServer
from lifeboard.core.plugin import ServerPlugin
from lifeboard.core.plugin_routes import build_router
from lifeboard.core.settings import (
    get_settings,
    require_config,
    require_secrets,
    require_static_dir,
)
from lifeboard.core.spa_cache import SpaCacheMiddleware
from lifeboard.core.sync import build_sync_router


class Health(BaseModel):
    status: Literal["ok"]


def _loc_part(part: Any) -> int | str:
    return part if type(part) is int else str(part)


def _error(error: Any) -> dict[str, Any]:
    """One validation error as plain strings (ints kept in loc). Never the input: it is the
    client's own data, which may not encode at all (bytes, NaN, a lone surrogate, deep nesting)."""
    out: dict[str, Any] = {
        "type": str(error["type"]),
        "loc": [_loc_part(p) for p in error["loc"]],
        "msg": str(error["msg"]),
    }
    if error.get("ctx"):
        out["ctx"] = {str(k): str(v) for k, v in error["ctx"].items()}
    return out


async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's own handler echoes each input, which can fail to encode and turn a 422 into a
    # 500. This one cannot fail: plain strings, ASCII-escaped, and a fixed body if even that does.
    try:
        body = json.dumps(
            {"detail": [_error(e) for e in exc.errors()]}, allow_nan=False, separators=(",", ":")
        )
    except Exception:
        return JSONResponse({"detail": "Invalid request"}, status_code=422)
    return Response(body, status_code=422, media_type="application/json")


def create_app(plugins: list[ServerPlugin] | None = None) -> FastAPI:
    plugins = registry.PLUGINS if plugins is None else plugins
    registry.validate_plugins(plugins)
    # Importing the registry loads every real plugin's tables into the metadata.
    registry.validate_metadata(SQLModel.metadata, [*plugins, *registry.PLUGINS])
    settings = get_settings()
    configure_logging(settings.log_level)
    # Checked here, at import, so a mistyped STATIC_DIR fails before the server listens.
    require_static_dir(settings)
    mcp = McpServer(plugins)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Checked here, not at import, so the OpenAPI export runs without secrets.
        require_secrets(get_settings())
        require_config(get_settings())
        require_migrated(get_settings())
        async with mcp.run(), run_jobs(plugins):
            yield

    app = FastAPI(title="Life-Board", version="0.1.0", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, validation_error)
    # Starlette runs the middleware added LAST first. AuthMiddleware must wrap everything but
    # FramingMiddleware (which only adds headers) so an anonymous request gets 401 before
    # ApiHttpMiddleware or routing can answer 404/405 (no route-existence oracle), and before
    # JsonBodyMiddleware reads the body.
    app.add_middleware(ApiHttpMiddleware)
    app.add_middleware(JsonBodyMiddleware)  # every /api route: no hostile JSON reaches a handler
    app.add_middleware(McpMiddleware, server=mcp)  # /mcp: its own token, never the cookie
    app.add_middleware(AuthMiddleware)  # default-deny /api and the docs, see core/auth.py
    app.add_middleware(FramingMiddleware)  # outermost, so the 401s are covered too

    @app.get("/api/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok")

    app.include_router(auth_routes.router)
    app.include_router(build_router(plugins))
    app.include_router(build_sync_router(plugins))
    for p in plugins:
        app.include_router(p.router, prefix=f"/api/{p.id}", tags=[p.id])

    # SPA mounted last so API routes win.
    if settings.static_dir.is_dir():
        app.frontend("/", directory=settings.static_dir)
        app.add_middleware(SpaCacheMiddleware)  # only adds headers, like FramingMiddleware

    return app


app = create_app()
