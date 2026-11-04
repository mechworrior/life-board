import threading
from collections.abc import Awaitable, Callable

from fastapi import APIRouter

from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary


class FakePlugin:
    description = "Fake plugin."
    tables: list = []
    tools: list = []

    def __init__(
        self,
        id: str,
        tables: list | None = None,
        fail: bool = False,
        handler: Callable[[DateRange], Awaitable[Summary]] | None = None,
        ctx_handler: Callable[[Ctx], Awaitable[Summary]] | None = None,
    ) -> None:
        self.id = id
        self.name = id.title()
        self.fail = fail
        self.handler = handler
        self.ctx_handler = ctx_handler
        self.ranges: list[DateRange] = []
        if tables is not None:
            self.tables = tables
        self.router = APIRouter()

        @self.router.get("/ping")
        async def ping() -> dict[str, str]:
            return {"pong": id}

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        self.ranges.append(range)
        if self.ctx_handler:
            return await self.ctx_handler(ctx)
        if self.handler:
            return await self.handler(range)
        if self.fail:
            raise RuntimeError("boom")
        return Summary(
            metrics={"n": 1},
            attention=[AttentionItem(id="a", title="A", action="open")],
        )


def system_exit_app():
    """uvicorn --factory target: a plugin whose summary() raises SystemExit."""
    from lifeboard.main import create_app

    async def exit_(_: DateRange) -> Summary:
        raise SystemExit(0)

    return create_app([FakePlugin("good"), FakePlugin("bad", handler=exit_)])


def computed_interrupt_app():
    """uvicorn --factory target: a metrics value whose computed field raises KeyboardInterrupt."""
    from pydantic import BaseModel, computed_field

    from lifeboard.main import create_app

    class Bomb(BaseModel):
        @computed_field
        @property
        def boom(self) -> int:
            raise KeyboardInterrupt

    async def bomb(_: DateRange) -> Summary:
        return Summary(metrics={"x": Bomb()})

    return create_app([FakePlugin("good"), FakePlugin("bad", handler=bomb)])


# Never set in a uvicorn child (the test kills the process); in-process tests set it.
HANG = threading.Event()


class HangingStrError(Exception):
    def __str__(self) -> str:
        HANG.wait()
        return "hanging str"


class HangingRepr:
    def __repr__(self) -> str:
        HANG.wait()
        return "hanging repr"


async def raise_hanging_str(_: DateRange) -> Summary:
    raise HangingStrError


async def return_hanging_repr(_: DateRange) -> Summary:
    return HangingRepr()  # type: ignore[return-value]  # not a Summary: ValidationError


def _hanging_app(handler: Callable[[DateRange], Awaitable[Summary]]):
    from lifeboard.core import plugin_routes
    from lifeboard.main import create_app

    plugin_routes.SUMMARY_TIMEOUT_S = 1.0
    return create_app([FakePlugin("good"), FakePlugin("bad", handler=handler)])


def hanging_str_app():
    """uvicorn --factory target: summary() raises an exception whose str() never returns."""
    return _hanging_app(raise_hanging_str)


def hanging_repr_app():
    """uvicorn --factory target: summary() returns an object whose repr() never returns."""
    return _hanging_app(return_hanging_repr)
