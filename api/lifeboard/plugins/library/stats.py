"""library_collection_stats: counts and spend by kind, franchise and year (MCP tool)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import col, select

from lifeboard.core.plugin import Ctx
from lifeboard.plugins.library.models import LibraryItem, kind_of, stored_attrs

MAX_FRANCHISES = 50
# What counts as having it, and what was paid for. A wish was never paid for, and a gone item
# was; a cancelled preorder counts for nothing but what it cost (a lost deposit).
HAVE = ("owned", "lent")
SPENT = ("owned", "lent", "preordered", "gone", "cancelled")
NO_FRANCHISE = "(none)"


class StatsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["book", "figure", "goods"] | None = Field(
        None,
        description="Only 'book', 'figure' or 'goods'. Without it, all three together.",
    )


class StatsGroup(BaseModel):
    name: str
    owned: int = Field(0, description="Copies owned, lent ones included.")
    preordered: int = Field(0, description="Copies on order, not arrived.")
    wishlist: int = Field(0, description="Copies wanted.")
    spent: int = Field(
        0,
        description="Yen paid: price_paid of every row he owned, lent, ordered, no longer has or "
        "cancelled (a lost deposit). Wishes are not counted. A row's price is its total, "
        "whatever its quantity.",
    )


class CollectionStats(BaseModel):
    total: StatsGroup
    by_kind: list[StatsGroup]
    by_franchise: list[StatsGroup] = Field(
        description="Most yen spent first, then most copies; at most 50. A franchise "
        "is a row's franchise as typed, so the same name spelled twice is two groups."
    )
    by_year: list[StatsGroup] = Field(
        description="Oldest first. A row's year is when it was acquired, else ordered, else "
        "added to the library."
    )
    franchises_not_shown: int = Field(description="Franchises left out of by_franchise.")
    unpriced: int = Field(
        description="Rows he has, ordered or paid for with no price_paid. Spent is at least "
        "what it says, and more by what they cost."
    )


@dataclass
class _Sum:
    owned: int = 0
    preordered: int = 0
    wishlist: int = 0
    spent: int = 0

    def group(self, name: str) -> StatsGroup:
        return StatsGroup(
            name=name,
            owned=self.owned,
            preordered=self.preordered,
            wishlist=self.wishlist,
            spent=self.spent,
        )


def _year(item: LibraryItem) -> int:
    if item.acquired_at is not None:
        return item.acquired_at.year
    ordered = stored_attrs(item).get("ordered_at")
    if isinstance(ordered, str):
        try:
            return date.fromisoformat(ordered).year
        except ValueError:
            pass
    return item.created_at.year


def collection_stats(items: list[LibraryItem], kind: str | None = None) -> CollectionStats:
    """Counts and spend over the rows given (live ones; the caller drops deleted rows)."""
    total = _Sum()
    kinds: dict[str, _Sum] = {k: _Sum() for k in ("book", "figure", "goods")}
    franchises: dict[str, _Sum] = defaultdict(_Sum)
    years: dict[int, _Sum] = defaultdict(_Sum)
    unpriced = 0
    for item in items:
        if kind is not None and kind_of(item) != kind:
            continue
        paid = item.price_paid or 0
        spends = item.status in SPENT
        unpriced += spends and item.status != "cancelled" and item.price_paid is None
        name = (item.franchise or "").strip() or NO_FRANCHISE
        for bucket in (total, kinds[kind_of(item)], franchises[name], years[_year(item)]):
            if item.status in HAVE:
                bucket.owned += item.quantity
            elif item.status == "preordered":
                bucket.preordered += item.quantity
            elif item.status == "wishlist":
                bucket.wishlist += item.quantity
            if spends:
                bucket.spent += paid
    shown = sorted(franchises.items(), key=lambda kv: (-kv[1].spent, -kv[1].owned, kv[0]))
    return CollectionStats(
        total=total.group("all"),
        by_kind=[s.group(k) for k, s in kinds.items() if kind in (None, k)],
        by_franchise=[s.group(n) for n, s in shown[:MAX_FRANCHISES]],
        by_year=[s.group(str(y)) for y, s in sorted(years.items())],
        franchises_not_shown=max(0, len(shown) - MAX_FRANCHISES),
        unpriced=unpriced,
    )


async def collection_stats_tool(ctx: Ctx, args: StatsArgs) -> CollectionStats:
    """MCP tool: how many of each kind he has, and what he spent."""
    items = list(ctx.session.exec(select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None))))
    return collection_stats(items, args.kind)
