"""Server-side plugin contract."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from fastapi import APIRouter
from pydantic import BaseModel
from sqlmodel import Session, SQLModel

from lifeboard.core.settings import Settings


class DateRange(BaseModel):
    """Inclusive time window a summary covers."""

    start: datetime
    end: datetime


@dataclass
class Ctx:
    """Per-call context handed to plugins."""

    session: Session
    settings: Settings


@dataclass
class McpTool:
    """Placeholder MCP tool descriptor until MCP lands in a later milestone."""

    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[..., Awaitable[Any]]


class AttentionItem(BaseModel):
    id: str
    title: str
    detail: str | None = None
    due: datetime | None = None
    action: Literal["open", "quick", "sync"]
    quick_action: str | None = None


class Summary(BaseModel):
    metrics: dict[str, Any]
    attention: list[AttentionItem] = []


class ServerPlugin(Protocol):
    id: str
    name: str
    description: str
    router: APIRouter  # mounted under /api/<id>
    tables: list[type[SQLModel]]
    tools: list[McpTool]

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary: ...
