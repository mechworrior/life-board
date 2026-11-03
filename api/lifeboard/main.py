"""FastAPI application factory."""

from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel

from lifeboard.core.plugin import Summary

STATIC_DIR = Path(__file__).parent / "static"


class Health(BaseModel):
    status: Literal["ok"]


def create_app() -> FastAPI:
    app = FastAPI(title="Life-Board", version="0.1.0")

    @app.get("/api/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok")

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            routes=app.routes,
        )
        extra = Summary.model_json_schema(ref_template="#/components/schemas/{model}")
        defs = extra.pop("$defs", {})
        schemas = schema.setdefault("components", {}).setdefault("schemas", {})
        schemas.update(defs)
        schemas["Summary"] = extra
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    # SPA mounted last so API routes win.
    if STATIC_DIR.is_dir():
        app.frontend("/", directory=STATIC_DIR)

    return app


app = create_app()
