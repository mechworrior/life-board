"""Library plugin: books I own, lend and want, with NDL lookups."""

from sqlmodel import SQLModel

from lifeboard.core.plugin import (
    Ctx,
    DateRange,
    EntriesPage,
    EntriesQuery,
    Job,
    McpTool,
    Summary,
    SyncHandler,
)
from lifeboard.plugins.library.entries import entries as list_entries
from lifeboard.plugins.library.matching import (
    CheckOwnedArgs,
    CheckOwnedResult,
    SeriesStatus,
    SeriesStatusArgs,
    check_owned_tool,
    series_status_tool,
)
from lifeboard.plugins.library.models import (
    LibraryCollection,
    LibraryItem,
    LibraryItemCollection,
    LibraryLookupCache,
)
from lifeboard.plugins.library.retry_job import JOBS
from lifeboard.plugins.library.routes import SYNC, router
from lifeboard.plugins.library.summary import summary as build_summary


class LibraryPlugin:
    id = "library"
    name = "Library"
    description = "Books I own, lend and want, with NDL lookups."
    router = router
    tables: list[type[SQLModel]] = [
        LibraryItem,
        LibraryCollection,
        LibraryItemCollection,
        LibraryLookupCache,
    ]
    tools: list[McpTool] = [
        McpTool(
            name="library_check_owned",
            description="Does Tony already have this book? The verdict is one of: "
            "owned; lent (his, but someone has it); "
            "different_edition (he has the same book under another ISBN); "
            "preordered (on order, not arrived yet); "
            "wishlist (wanted, not owned); "
            "maybe (not a yes: no book has exactly this title, but items are similar ones, or "
            "volumes of a series of that name; compare them, or ask again with the full title or "
            "the volume); "
            "not_found (none of these; also a book he no longer has). "
            "items are the books that matched: check they are the one asked about. "
            "If lookup_unavailable is true, a not_found is not certain: ask again with the title.",
            input_model=CheckOwnedArgs,
            output_model=CheckOwnedResult,
            handler=check_owned_tool,
        ),
        McpTool(
            name="library_series_status",
            description="Which numbered volumes of a series Tony has, and the gaps below the "
            "highest. A lent volume counts as owned; one only on the wishlist is a gap. "
            "Later volumes may exist: it knows only his shelves.",
            input_model=SeriesStatusArgs,
            output_model=SeriesStatus,
            handler=series_status_tool,
        ),
    ]

    sync: list[SyncHandler] = SYNC
    jobs: list[Job] = JOBS

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return await build_summary(ctx, range)

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        return await list_entries(ctx, query)


plugin = LibraryPlugin()
