"""Food plugin: meals and kcal by day, against a daily goal."""

from sqlmodel import SQLModel

from lifeboard.core.plugin import (
    Ctx,
    DateRange,
    EntriesPage,
    EntriesQuery,
    McpTool,
    Summary,
    SyncHandler,
)
from lifeboard.plugins.food.models import FoodFavourite, FoodGoal, FoodMeal, FoodSettings
from lifeboard.plugins.food.routes import SYNC, router
from lifeboard.plugins.food.summary import entries as list_entries
from lifeboard.plugins.food.summary import summary as build_summary


class FoodPlugin:
    id = "food"
    name = "Food"
    description = "My meals and their kcal by day, against a daily goal. A day ends at 04:00."
    router = router
    tables: list[type[SQLModel]] = [FoodMeal, FoodFavourite, FoodGoal, FoodSettings]
    tools: list[McpTool] = []  # get_summary and get_entries answer what an agent would ask
    sync: list[SyncHandler] = SYNC

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return await build_summary(ctx, range)

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        return await list_entries(ctx, query)


plugin = FoodPlugin()
