"""GitHub plugin: my open PRs, review requests and assigned issues, read from GitHub."""

from sqlmodel import SQLModel

from lifeboard.core.plugin import (
    Ctx,
    DateRange,
    EntriesPage,
    EntriesQuery,
    Job,
    McpTool,
    Summary,
)
from lifeboard.plugins.github.models import GithubItem, GithubState
from lifeboard.plugins.github.refresh import JOBS
from lifeboard.plugins.github.routes import router
from lifeboard.plugins.github.summary import entries as list_entries
from lifeboard.plugins.github.summary import summary as build_summary


class GithubPlugin:
    id = "github"
    name = "GitHub"
    description = "My open pull requests, review requests and assigned issues in personal repos."
    router = router
    tables: list[type[SQLModel]] = [GithubItem, GithubState]
    tools: list[McpTool] = []  # get_summary and get_entries answer what an agent would ask
    jobs: list[Job] = JOBS

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return await build_summary(ctx)

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        return await list_entries(ctx, query)


plugin = GithubPlugin()
