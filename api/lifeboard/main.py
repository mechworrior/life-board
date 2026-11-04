"""FastAPI application factory."""

from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlmodel import SQLModel

from lifeboard.core import registry
from lifeboard.core.api_http import ApiHttpMiddleware
from lifeboard.core.log import configure_logging
from lifeboard.core.plugin import ServerPlugin
from lifeboard.core.plugin_routes import build_router
from lifeboard.core.settings import get_settings

STATIC_DIR = Path(__file__).parent / "static"


class Health(BaseModel):
    status: Literal["ok"]


def create_app(plugins: list[ServerPlugin] | None = None) -> FastAPI:
    plugins = registry.PLUGINS if plugins is None else plugins
    registry.validate_plugins(plugins)
    # Importing the registry loads every real plugin's tables into the metadata.
    registry.validate_metadata(SQLModel.metadata, [*plugins, *registry.PLUGINS])
    configure_logging(get_settings().log_level)
    app = FastAPI(title="Life-Board", version="0.1.0")
    app.add_middleware(ApiHttpMiddleware)

    @app.get("/api/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok")

    app.include_router(build_router(plugins))
    for p in plugins:
        app.include_router(p.router, prefix=f"/api/{p.id}", tags=[p.id])

    # SPA mounted last so API routes win.
    if STATIC_DIR.is_dir():
        app.frontend("/", directory=STATIC_DIR)

    return app


app = create_app()
