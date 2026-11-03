from fastapi import APIRouter

from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary


class FakePlugin:
    description = "Fake plugin."
    tables: list = []
    tools: list = []

    def __init__(self, id: str, tables: list | None = None, fail: bool = False) -> None:
        self.id = id
        self.name = id.title()
        self.fail = fail
        if tables is not None:
            self.tables = tables
        self.router = APIRouter()

        @self.router.get("/ping")
        async def ping() -> dict[str, str]:
            return {"pong": id}

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        if self.fail:
            raise RuntimeError("boom")
        return Summary(
            metrics={"n": 1},
            attention=[AttentionItem(id="a", title="A", action="open")],
        )
