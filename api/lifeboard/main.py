"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from lifeboard.core import auth_routes, registry
from lifeboard.core.auth import AuthMiddleware
from lifeboard.core.plugin import ServerPlugin
from lifeboard.core.plugin_routes import build_router
from lifeboard.core.settings import get_settings, require_config, require_secrets

STATIC_DIR = Path(__file__).parent / "static"


class Health(BaseModel):
    status: Literal["ok"]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Checked here, not at import, so the OpenAPI export runs without secrets.
    require_secrets(get_settings())
    require_config(get_settings())
    yield


def create_app(plugins: list[ServerPlugin] | None = None) -> FastAPI:
    plugins = registry.PLUGINS if plugins is None else plugins
    registry.validate_plugins(plugins)
    app = FastAPI(title="Life-Board", version="0.1.0", lifespan=lifespan)
    app.add_middleware(AuthMiddleware)  # default-deny /api and the docs, see core/auth.py

    @app.get("/api/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok")

    app.include_router(auth_routes.router)
    app.include_router(build_router(plugins))
    for p in plugins:
        app.include_router(p.router, prefix=f"/api/{p.id}", tags=[p.id])

    # Unmatched /api paths must stay JSON 404s, never fall through to the SPA.
    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    async def api_not_found(path: str) -> None:
        raise HTTPException(status_code=404)

    # SPA mounted last so API routes win.
    if STATIC_DIR.is_dir():
        app.frontend("/", directory=STATIC_DIR)

    return app


app = create_app()
