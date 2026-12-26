"""Ani Colle (id library): books, figures and goods I own, lend, have on order and want."""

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
    LibraryPhoto,
)
from lifeboard.plugins.library.retry_job import JOBS
from lifeboard.plugins.library.routes import SYNC, router
from lifeboard.plugins.library.stats import (
    CollectionStats,
    StatsArgs,
    collection_stats_tool,
)
from lifeboard.plugins.library.summary import summary as build_summary


class LibraryPlugin:
    id = "library"
    name = "Ani Colle"
    description = (
        "Books, figures and goods I own, lend, have on order and want, with NDL lookups "
        "for books and JAN barcodes for figures and goods."
    )
    router = router
    tables: list[type[SQLModel]] = [
        LibraryItem,
        LibraryCollection,
        LibraryItemCollection,
        LibraryLookupCache,
        LibraryPhoto,
    ]
    tools: list[McpTool] = [
        McpTool(
            name="library_check_owned",
            description="Does Tony already have this book, figure or goods item? Ask a book by "
            "isbn or title; a figure or goods item by jan (the barcode), or by title with kind "
            "'figure' or 'goods'. The verdict is one of: "
            "owned; lent (his, but someone has it); "
            "different_edition (he has the same book under another ISBN); "
            "preordered (on order, not arrived yet); "
            "wishlist (wanted, not owned); "
            "maybe (not a yes: no item has exactly this title, but items are similar ones, or "
            "volumes of a series of that name; or a barcode or title that several variants share "
            "(a blind box, a set against a single piece, another character, another JAN or "
            "edition): compare them, or ask again with the full title, the volume or the jan); "
            "not_found (none of these; also an item he no longer has). "
            "items are what matched: check they are the one asked about. "
            "If lookup_unavailable is true, a not_found is not certain: ask again with the title.",
            input_model=CheckOwnedArgs,
            output_model=CheckOwnedResult,
            handler=check_owned_tool,
        ),
        McpTool(
            name="library_series_status",
            description="Which numbered volumes of a book series Tony has, and the gaps below the "
            "highest. A lent volume counts as owned; one only on the wishlist is a gap. "
            "Later volumes may exist: it knows only his shelves.",
            input_model=SeriesStatusArgs,
            output_model=SeriesStatus,
            handler=series_status_tool,
        ),
        McpTool(
            name="library_collection_stats",
            description="How much Tony has and has spent: copies owned, on order and wanted, and "
            "yen spent, in total and by kind (book, figure, goods), by franchise and by year. "
            "Use it for questions such as how many figures he owns, or what he spent on a "
            "franchise or in a year. A cancelled preorder counts only for what it cost. "
            "unpriced says how many rows have no price, which makes spent a minimum.",
            input_model=StatsArgs,
            output_model=CollectionStats,
            handler=collection_stats_tool,
        ),
    ]

    sync: list[SyncHandler] = SYNC
    jobs: list[Job] = JOBS

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        return await build_summary(ctx, range)

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        return await list_entries(ctx, query)


plugin = LibraryPlugin()
