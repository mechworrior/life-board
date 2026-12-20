"""Server-side plugin contract.

Optional parts a plugin class may add, beyond ServerPlugin: `entries` (see HasEntries),
`sync` (HasSync) and `jobs` (HasJobs).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel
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


class SyncRefused(ValueError):
    """Raised by a sync handler when the same write would be refused again. Its message is shown
    to the user next to the entry, so write it for them."""


@dataclass
class SyncHandler[In: BaseModel]:
    """Applies one kind of write that was queued on a device (POST /api/sync, ADR 0017).

    `apply(session, id, body)` is the plugin's own idempotent upsert, the one its PUT route uses:
    True when the row is now as sent (a repeat included), False when a newer one was kept. It is
    a plain `def`, gets its own session and commits by itself. It may raise `SyncRefused`, or an
    `HTTPException` as the PUT route does (4xx: refused). Anything else is logged, and the device
    keeps the entry and tries again.
    """

    kind: str  # the route segment: "items" for PUT /api/<id>/items/{id}
    input_model: type[In]
    apply: Callable[[Session, UUID, In], bool]


@runtime_checkable
class HasSync(Protocol):
    """Optional: a plugin whose writes may be queued offline."""

    sync: list[SyncHandler]


@dataclass
class Job:
    """Background work the app repeats while it runs (ADR 0019).

    `run` is an `async def` on a thread of its own, never in a request. It opens its own session
    (`get_engine()`), and bounds its own waiting: a run that hangs only stops this job. A run that
    raises is logged, and the next one still happens.
    """

    name: str  # snake_case, unique in the plugin; for the log
    run: Callable[[], Awaitable[None]]
    interval: float  # seconds from the end of one run to the start of the next, at most 30 days
    first_delay: float  # seconds from the app's start to the first run


@runtime_checkable
class HasJobs(Protocol):
    """Optional: a plugin with background work."""

    jobs: list[Job]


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


class EntryPosition(BaseModel):
    """Where an entry sits in the newest-first order."""

    timestamp: AwareDatetime  # UTC
    id: str


class EntriesQuery(BaseModel):
    """One page of a plugin's records. The core has checked every field; datetimes are UTC."""

    q: str | None = None  # search text, never blank
    start: AwareDatetime | None = None  # inclusive, on Entry.timestamp
    end: AwareDatetime | None = None  # inclusive
    after: EntryPosition | None = None  # only entries older: (timestamp, id) < this pair
    limit: int


class Entry(BaseModel):
    """One record, for an agent to read."""

    id: str  # stable and unique in the plugin
    title: str
    detail: str | None = None
    timestamp: datetime  # UTC; one that edits leave alone, or paging can skip the record
    data: dict[str, Any] = {}  # finite JSON, like Summary.metrics


class EntriesPage(BaseModel):
    """At most `limit` entries, newest first by (timestamp, id)."""

    entries: list[Entry]
    more: bool  # whether older ones match too


class ServerPlugin(Protocol):
    id: str
    name: str
    description: str
    router: APIRouter  # mounted under /api/<id>
    tables: list[type[SQLModel]]
    tools: list[McpTool]

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary: ...


@runtime_checkable
class HasEntries(Protocol):
    """A plugin that also lets the agent read its records, through the `get_entries` MCP tool
    (ADR 0016). Read-only, under the same rules as summary(); may raise ToolInputError."""

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage: ...
