"""The scaffold template: `make new-plugin` copies this folder. It is not in the registry."""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlmodel import SQLModel

from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, McpTool, Summary

router = APIRouter()


class DummyHello(BaseModel):
    message: str


@router.get("/hello", response_model=DummyHello)
async def hello() -> DummyHello:
    return DummyHello(message="Hello from the dummy plugin")


class DummyPlugin:
    id = "dummy"
    name = "Dummy"
    description = "Example plugin from the scaffold template; replace this description."
    router = router
    tables: list[type[SQLModel]] = []
    tools: list[McpTool] = []

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return Summary(
            metrics={"pings": 3, "streak_days": 5},
            attention=[
                AttentionItem(
                    id="dummy-ping",
                    title="Send today's ping",
                    action="quick",
                    quick_action="ping",
                ),
                AttentionItem(id="dummy-settings", title="Review dummy settings", action="open"),
            ],
        )


plugin = DummyPlugin()
