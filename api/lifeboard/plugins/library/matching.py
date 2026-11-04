"""Ownership matching and series gap detection."""

import re
import unicodedata
from typing import Literal, cast

from pydantic import BaseModel
from sqlmodel import Session, col, select

from lifeboard.core.plugin import Ctx
from lifeboard.plugins.library.models import (
    LibraryItem,
    LibraryItemOut,
    LibraryLookupCache,
    effective,
    to_out,
)
from lifeboard.plugins.library.ndl import parse_opensearch
from lifeboard.plugins.library.normalize import (
    MAX_VOLUME,
    normalize_isbn,
    normalize_name,
    normalize_text,
    normalize_yomi,
    parse_volume,
)

Verdict = Literal["owned", "different_edition", "lent", "wishlist", "not_found"]

# A trailing number counts as a volume only when set apart: space, 第N巻 / N巻, or parens.
_TRAILING_VOLUME = re.compile(
    r"^(?P<series>.+?)(?:\s*\((?P<paren>\d{1,4})\)|\s*第(?P<dai>\d{1,4})巻?"
    r"|\s*(?P<kan>\d{1,4})巻|\s+(?P<ws>\d{1,4}))$"
)


class CheckOwnedResult(BaseModel):
    verdict: Verdict
    matches: list[str]


class SeriesStatus(BaseModel):
    series: str
    owned_volumes: list[int]
    gaps: list[int]
    highest: int | None
    other_volumes: list[str]


class CheckOwnedArgs(BaseModel):
    isbn: str | None = None
    title: str | None = None
    creator: str | None = None
    series: str | None = None
    volume: int | str | None = None


class SeriesStatusArgs(BaseModel):
    series: str


def _series(item: LibraryItem) -> str | None:
    return effective(item, "series")


def _series_index(item: LibraryItem) -> str | None:
    return effective(item, "series_index")


def _status_verdict(matches: list[LibraryItem]) -> CheckOwnedResult:
    ordered = sorted(matches, key=lambda i: ("owned", "lent", "wishlist").index(i.status))
    verdict = cast(Verdict, ordered[0].status)
    return CheckOwnedResult(verdict=verdict, matches=[i.id for i in ordered])


def _split_title_volume(title: str) -> tuple[str, int] | None:
    m = _TRAILING_VOLUME.match(unicodedata.normalize("NFKC", title).strip())
    if not m:
        return None
    vol = int(m["paren"] or m["dai"] or m["kan"] or m["ws"])
    return (m["series"], vol) if vol <= MAX_VOLUME else None


def _text_fields(item: LibraryItem) -> list[str]:
    meta = item.lookup_metadata or {}
    values = [item.title, item.subtitle, _series(item), meta.get("title"), meta.get("subtitle")]
    return [normalize_text(v) for v in values if v]


def _creator_entries(item: LibraryItem) -> list[dict]:
    return item.creators or (item.lookup_metadata or {}).get("creators") or []


def _matches_title(item: LibraryItem, title: str) -> bool:
    nt = normalize_text(title)
    if any(nt in f for f in _text_fields(item)):
        return True
    yomi = item.title_yomi or (item.lookup_metadata or {}).get("title_yomi")
    return bool(yomi) and normalize_yomi(title) in normalize_yomi(yomi)


def _matches_creator(item: LibraryItem, creator: str) -> bool:
    nc, ny = normalize_name(creator), normalize_yomi(creator)
    for c in _creator_entries(item):
        if nc in normalize_name(c.get("name") or ""):
            return True
        if c.get("yomi") and ny in normalize_yomi(c["yomi"]):
            return True
    return False


def check_owned(
    items: list[LibraryItem],
    *,
    isbn: str | None = None,
    title: str | None = None,
    creator: str | None = None,
    series: str | None = None,
    volume: int | str | None = None,
) -> CheckOwnedResult:
    """Decide whether a book is already owned, lent, wanted or unknown."""
    live = [i for i in items if i.deleted_at is None and i.status in ("owned", "lent", "wishlist")]
    title = title if title and normalize_text(title) else None
    creator = creator if creator and normalize_name(creator) else None
    isbn13 = normalize_isbn(isbn) if isbn else None

    if isbn13:
        found = [i for i in live if i.isbn13 and normalize_isbn(i.isbn13) == isbn13]
        if found:
            return _status_verdict(found)

    vol = parse_volume(str(volume)) if volume is not None else None
    if series is None and title and (split := _split_title_volume(title)):
        series, vol = split[0], split[1]
    if series and vol is not None:
        ns = normalize_text(series)
        found = [
            i
            for i in live
            if (s := _series(i))
            and normalize_text(s) == ns
            and (idx := _series_index(i))
            and parse_volume(idx) == vol
        ]
        if found:
            if isbn13 and any(i.status != "wishlist" for i in found):
                return CheckOwnedResult(verdict="different_edition", matches=[i.id for i in found])
            return _status_verdict(found)

    if title or creator:
        found = [
            i
            for i in live
            if (not title or _matches_title(i, title))
            and (not creator or _matches_creator(i, creator))
        ]
        if found:
            return _status_verdict(found)

    return CheckOwnedResult(verdict="not_found", matches=[])


def series_status(items: list[LibraryItem], series: str) -> SeriesStatus:
    """Which volumes of a series are held, which are missing below the highest."""
    ns = normalize_text(series)
    volumes: set[int] = set()
    other: set[str] = set()
    for item in items:
        s = _series(item)
        if item.deleted_at is not None or item.status not in ("owned", "lent"):
            continue
        if not s or normalize_text(s) != ns:
            continue
        idx = _series_index(item)
        if not idx:
            continue
        vol = parse_volume(idx)
        if vol is None:
            other.add(idx)
        else:
            volumes.add(vol)
    owned = sorted(volumes)
    highest = owned[-1] if owned else None
    gaps = [n for n in range(1, (highest or 0) + 1) if n not in volumes]
    return SeriesStatus(
        series=series,
        owned_volumes=owned,
        gaps=gaps,
        highest=highest,
        other_volumes=sorted(other),
    )


def _live_items(session: Session) -> list[LibraryItem]:
    return list(session.exec(select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None))))


def check_owned_for_session(
    session: Session,
    *,
    isbn: str | None = None,
    title: str | None = None,
    creator: str | None = None,
    series: str | None = None,
    volume: int | str | None = None,
) -> CheckOwnedResult:
    """check_owned over the live items, taking series and volume from a cached lookup."""
    isbn13 = normalize_isbn(isbn) if isbn else None
    if isbn13 and series is None and volume is None:
        cached = session.get(LibraryLookupCache, isbn13)
        record = (
            parse_opensearch(cached.raw, isbn13) if cached and cached.status == "found" else None
        )
        if record:
            series, volume = record.fields.series, record.fields.series_index
    return check_owned(
        _live_items(session),
        isbn=isbn,
        title=title,
        creator=creator,
        series=series,
        volume=volume,
    )


class CheckOwnedResponse(BaseModel):
    verdict: Verdict
    items: list[LibraryItemOut]


def check_owned_response(session: Session, **kwargs) -> CheckOwnedResponse:
    """check_owned_for_session with the matches loaded as items."""
    result = check_owned_for_session(session, **kwargs)
    items = [row for i in result.matches if (row := session.get(LibraryItem, i)) is not None]
    return CheckOwnedResponse(verdict=result.verdict, items=[to_out(i) for i in items])


async def check_owned_tool(ctx: Ctx, args: CheckOwnedArgs) -> CheckOwnedResult:
    """MCP tool: is this book already in the library?"""
    return check_owned_for_session(
        ctx.session,
        isbn=args.isbn,
        title=args.title,
        creator=args.creator,
        series=args.series,
        volume=args.volume,
    )


def series_status_for_session(session: Session, series: str) -> SeriesStatus:
    """series_status over the live items."""
    return series_status(_live_items(session), series)


async def series_status_tool(ctx: Ctx, args: SeriesStatusArgs) -> SeriesStatus:
    """MCP tool: which volumes of a series are owned and which are missing?"""
    return series_status_for_session(ctx.session, args.series)
