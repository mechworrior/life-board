"""FastAPI application factory."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import SQLModel

from lifeboard.core import auth_routes, registry
from lifeboard.core.api_http import ApiHttpMiddleware
from lifeboard.core.auth import AuthMiddleware
from lifeboard.core.framing import FramingMiddleware
from lifeboard.core.json_body import JsonBodyMiddleware
from lifeboard.core.log import configure_logging
from lifeboard.core.plugin import ServerPlugin
from lifeboard.core.plugin_routes import build_router
from lifeboard.core.settings import (
    get_settings,
    require_config,
    require_secrets,
    require_static_dir,
)


class Health(BaseModel):
    status: Literal["ok"]


class AsciiJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(content, allow_nan=False, separators=(",", ":")).encode()


async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's own handler echoes the input as UTF-8, which a lone surrogate (valid JSON, and
    # refused by the auth models) cannot be: escape it instead of failing with a 500.
    return AsciiJSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Checked here, not at import, so the OpenAPI export runs without secrets.
    require_secrets(get_settings())
    require_config(get_settings())
    yield


def create_app(plugins: list[ServerPlugin] | None = None) -> FastAPI:
    plugins = registry.PLUGINS if plugins is None else plugins
    registry.validate_plugins(plugins)
    # Importing the registry loads every real plugin's tables into the metadata.
    registry.validate_metadata(SQLModel.metadata, [*plugins, *registry.PLUGINS])
    settings = get_settings()
    configure_logging(settings.log_level)
    # Checked here, at import, so a mistyped STATIC_DIR fails before the server listens.
    require_static_dir(settings)
    app = FastAPI(title="Life-Board", version="0.1.0", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, validation_error)
    # Starlette runs the middleware added LAST first. AuthMiddleware must wrap everything but
    # FramingMiddleware (which only adds headers) so an anonymous request gets 401 before
    # ApiHttpMiddleware or routing can answer 404/405 (no route-existence oracle), and before
    # JsonBodyMiddleware reads the body.
    app.add_middleware(ApiHttpMiddleware)
    app.add_middleware(JsonBodyMiddleware)  # every route: no hostile JSON reaches a handler
    app.add_middleware(AuthMiddleware)  # default-deny /api and the docs, see core/auth.py
    app.add_middleware(FramingMiddleware)  # outermost, so the 401s are covered too

    @app.get("/api/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok")

    app.include_router(auth_routes.router)
    app.include_router(build_router(plugins))
    for p in plugins:
        app.include_router(p.router, prefix=f"/api/{p.id}", tags=[p.id])

    # SPA mounted last so API routes win.
    if settings.static_dir.is_dir():
        app.frontend("/", directory=settings.static_dir)

    return app


app = create_app()
