"""Fitness plugin: workouts by week, against a weekly goal."""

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
from lifeboard.plugins.fitness.models import FitnessGoal, FitnessSettings, FitnessWorkout
from lifeboard.plugins.fitness.routes import SYNC, router
from lifeboard.plugins.fitness.summary import entries as list_entries
from lifeboard.plugins.fitness.summary import summary as build_summary


class FitnessPlugin:
    id = "fitness"
    name = "Fitness"
    description = "My workouts by week, against a weekly goal. A week starts on Monday at 04:00."
    router = router
    tables: list[type[SQLModel]] = [FitnessWorkout, FitnessGoal, FitnessSettings]
    tools: list[McpTool] = []  # get_summary and get_entries answer what an agent would ask
    sync: list[SyncHandler] = SYNC

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return await build_summary(ctx, range)

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        return await list_entries(ctx, query)


plugin = FitnessPlugin()
