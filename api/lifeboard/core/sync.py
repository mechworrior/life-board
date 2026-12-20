"""POST /api/sync: writes queued on a device, applied by the plugins that own them (ADR 0017)."""

import inspect
import logging
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.core.plugin import HasSync, ServerPlugin, SyncHandler, SyncRefused

logger = logging.getLogger(__name__)

MAX_OPERATIONS = 100  # a device sends the rest in further requests; the body is capped anyway
_KIND = re.compile(r"[a-z][a-z0-9-]*")


class SyncOperation(BaseModel):
    """One queued write. Only the shape is checked here: a bad value refuses its own item."""

    plugin: str
    kind: str
    id: str  # the row's UUID, made on the device
    body: Any  # what the plugin's PUT route takes


class SyncRequest(BaseModel):
    operations: list[SyncOperation] = Field(max_length=MAX_OPERATIONS)


class SyncResult(BaseModel):
    """applied: stored, now or by an earlier send. kept: the server has a newer version of the row.
    refused: it can never be applied as it is. failed: a server error, send it again."""

    status: Literal["applied", "kept", "refused", "failed"]
    detail: str | None = None  # why, for refused


class SyncResponse(BaseModel):
    results: list[SyncResult]  # one per operation, in order


def sync_handlers(plugin: ServerPlugin) -> list[SyncHandler]:
    return plugin.sync if isinstance(plugin, HasSync) else []


def check_sync_handlers(plugin: ServerPlugin) -> None:
    """Raise ValueError unless the plugin's sync handlers follow the SyncHandler contract."""
    seen: set[str] = set()
    for handler in sync_handlers(plugin):
        name = f"plugin {plugin.id!r} sync kind {handler.kind!r}"
        if not _KIND.fullmatch(handler.kind):
            raise ValueError(f"{name} must be lowercase letters, digits and '-'")
        if handler.kind in seen:
            raise ValueError(f"{name} is a duplicate")
        seen.add(handler.kind)
        model = handler.input_model
        if not (inspect.isclass(model) and issubclass(model, BaseModel)):
            raise ValueError(f"{name} input_model must be a pydantic model")
        if not callable(handler.apply) or inspect.iscoroutinefunction(handler.apply):
            raise ValueError(f"{name} apply must be a plain function, not async")


def _why(error: ValidationError) -> str:
    """The first problem in words, without the input (like main.validation_error)."""
    first = error.errors(include_input=False, include_url=False, include_context=False)[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"{where}: {first['msg']}" if where else first["msg"]


def _apply(handler: SyncHandler | None, operation: SyncOperation) -> SyncResult:
    if handler is None:
        return SyncResult(status="refused", detail="The server does not know this kind of entry")
    try:
        row_id = UUID(operation.id)
    except ValueError:
        return SyncResult(status="refused", detail="id: not a UUID")
    try:
        body = handler.input_model.model_validate(operation.body)
        with Session(get_engine()) as session:  # its own, so a failure cannot leak into the next
            applied = handler.apply(session, row_id, body)
    except ValidationError as exc:
        return SyncResult(status="refused", detail=_why(exc))
    except SyncRefused as exc:
        return SyncResult(status="refused", detail=str(exc))
    except Exception as exc:
        if isinstance(exc, HTTPException) and exc.status_code < 500:
            return SyncResult(status="refused", detail=str(exc.detail))
        logger.exception("sync of %s/%s failed", operation.plugin, operation.kind)
        return SyncResult(status="failed")
    return SyncResult(status="applied" if applied else "kept")


def build_sync_router(plugins: list[ServerPlugin]) -> APIRouter:
    handlers = {(p.id, handler.kind): handler for p in plugins for handler in sync_handlers(p)}
    router = APIRouter()

    @router.post("/api/sync", response_model=SyncResponse, tags=["sync"])
    def sync(request: SyncRequest) -> SyncResponse:
        """Apply queued writes in order. Each one stands alone, and all are safe to send twice."""
        return SyncResponse(
            results=[_apply(handlers.get((op.plugin, op.kind)), op) for op in request.operations]
        )

    return router
