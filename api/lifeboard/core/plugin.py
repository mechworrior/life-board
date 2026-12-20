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
    """Per-call context handed to summaries and MCP tools."""

    session: Session  # refuses every write, for both
    settings: Settings


class ToolInputError(ValueError):
    """Raised by an MCP tool when the caller can fix the call.

    Its message is shown to the caller, so write it for them and put nothing private in it. Any
    other exception is logged and reported to the caller without its message.
    """


@dataclass
class McpTool[In: BaseModel, Out: BaseModel]:
    """One read-only MCP tool: `async def handler(ctx: Ctx, args: In) -> Out` (ADR 0014).

    `ctx.session` is a write-refusing session like the one `summary()` gets. `validate_plugins`
    checks every field at startup.
    """

    name: str  # <plugin id>_<snake_case>, at most 64 characters
    description: str  # what the agent reads to decide when to call it
    input_model: type[In]
    output_model: type[Out]
    handler: Callable[[Ctx, In], Awaitable[Out]]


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
