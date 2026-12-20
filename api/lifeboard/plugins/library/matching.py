"""Ownership matching and series gap detection."""

import re
import unicodedata
from typing import Literal, NamedTuple, cast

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

# A number in a title is a volume only when marked (第3巻, 3巻, (3), vol.3, #3), after a space,
# or glued to a non-Latin name (進撃の巨人3, but not 1Q84), and only as a whole digit run.
_TITLE_VOLUME = re.compile(
    r"(?: ?\( ?第?(\d{1,4})巻? ?\)"
    r"| ?第 ?(\d{1,4}) ?巻?"
    r"| ?(?<!\d)(\d{1,4}) ?巻"
    r"| ?(?:(?<![a-z])vol(?:ume)?\.? ?|\#)(\d{1,4}) ?巻?"
    r"| (\d{1,4})"
    r"|(?P<glued>(?<![\da-z .])\d{1,4}))"
    r"(?=$|[ (\[「『【]|:(?!\d))"
)
_VOLUME_MARK = re.compile(r"^(?:vol(?:ume)?\.?|#)\s*")
_DIGIT_GAP = re.compile(r"(?<=\d)[\s・·‧]+(?=\d)")

# A volume: its number, or the normalized index when it isn't only a number ("上").
Volume = int | str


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


def _volume(raw: int | str | None) -> Volume | None:
    """A given volume or series index as a comparable value; None when blank."""
    text = unicodedata.normalize("NFKC", str(raw if raw is not None else "")).casefold().strip()
    number = parse_volume(_VOLUME_MARK.sub("", text))
    return number if number is not None else normalize_text(text) or None


class _TitleVolume(NamedTuple):
    name: str
    volume: int
    glued: bool


def _title_volumes(title: str, *, at_end: bool = False) -> list[_TitleVolume]:
    """Every (name, volume) a title can be read as, or only the one that ends it."""
    text = " ".join(unicodedata.normalize("NFKC", title).casefold().split())
    found = []
    for m in _TITLE_VOLUME.finditer(text):
        volume = int(next(g for g in m.groups() if g))
        if volume <= MAX_VOLUME and (not at_end or m.end() == len(text)):
            found.append(_TitleVolume(text[: m.start()], volume, m["glued"] is not None))
    return found


def _key(s: str) -> str:
    """normalize_text that keeps digit runs apart, so "X2 3" is not "X23"."""
    return normalize_text(_DIGIT_GAP.sub("\0", unicodedata.normalize("NFKC", s)))


def _yomi_key(s: str) -> str:
    return normalize_yomi(_DIGIT_GAP.sub("\0", unicodedata.normalize("NFKC", s)))


class _Names:
    """What an item can be called, and which volume it is."""

    def __init__(self, item: LibraryItem) -> None:
        meta = item.lookup_metadata or {}
        self.item = item
        self.series = _series(item)
        self.volume = _volume(_series_index(item))
        titles = [t for t in (item.title, meta.get("title")) if t]
        yomi = item.title_yomi or meta.get("title_yomi")
        # Volumes written in the title count unless the item's own index says otherwise.
        self._read = [
            (key(v.name), v.volume)
            for texts, key in ((titles, _key), ([yomi] if yomi else [], _yomi_key))
            for text in texts
            for v in _title_volumes(text)
            if not isinstance(self.volume, int) or v.volume == self.volume
        ]
        self._names = {_key(t) for t in (*titles, self.series) if t}
        self._names |= {name for name, _ in self._read}
        if yomi:
            self._names.add(_yomi_key(yomi))
        self._names.discard("")

    def is_named(self, name: str) -> bool:
        return _key(name) in self._names or _yomi_key(name) in self._names

    def is_volume(self, names: list[str], volume: Volume) -> bool:
        """Is this that volume of something called exactly one of names (or of anything)?"""
        if self.volume == volume and (not names or any(self.is_named(n) for n in names)):
            return True
        keys = {k for n in names for k in (_key(n), _yomi_key(n))}
        return any(v == volume and (not names or name in keys) for name, v in self._read)

    def in_series(self, series: str) -> bool:
        """False only when the item is known to belong to another series."""
        return not self.series or self.is_named(series)


def _text_fields(item: LibraryItem) -> list[str]:
    meta = item.lookup_metadata or {}
    values = [item.title, item.subtitle, _series(item), meta.get("title"), meta.get("subtitle")]
    return [_key(v) for v in values if v]


def _contains(field: str, wanted: str) -> bool:
    """Substring match that never cuts a digit run. A title ending in a number may be a volume
    of something with a longer name, so it has to start the field."""
    if not wanted:
        return False
    if wanted[-1].isdigit():
        return re.match(re.escape(wanted) + r"(?!\d)", field) is not None
    if wanted[0].isdigit():
        return re.search(r"(?<!\d)" + re.escape(wanted), field) is not None
    return wanted in field


def _matches_title(item: LibraryItem, title: str) -> bool:
    if any(_contains(f, _key(title)) for f in _text_fields(item)):
        return True
    yomi = item.title_yomi or (item.lookup_metadata or {}).get("title_yomi")
    return bool(yomi) and _contains(_yomi_key(yomi), _yomi_key(title))


def _creator_entries(item: LibraryItem) -> list[dict]:
    return item.creators or (item.lookup_metadata or {}).get("creators") or []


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

    named = [_Names(i) for i in live if not creator or _matches_creator(i, creator)]
    series = series if series and normalize_text(series) else None
    vol = _volume(volume)
    names = [n for n in (series, title) if n]
    in_title = next(iter(_title_volumes(title or "", at_end=True)), None)
    if in_title and not _key(in_title.name):  # title "第3巻": the series says of what
        in_title = in_title if series else None
    elif in_title and in_title.glued and not any(n.is_named(in_title.name) for n in named):
        in_title = None  # 進撃の巨人3 is a volume only of a series we know

    if vol is not None:
        if in_title and in_title.volume == vol and _key(in_title.name):
            names.append(in_title.name)
        found = [n.item for n in named if n.is_volume(names, vol)]
    elif in_title:
        names = [in_title.name if _key(in_title.name) else cast(str, series)]
        found = [n.item for n in named if n.is_volume(names, in_title.volume)]
        # The whole title may itself be a name that ends in a number (ゴルゴ13).
        found = found or [n.item for n in named if n.is_named(cast(str, title))]
    elif title or (creator and not isbn13):  # an author never identifies an ISBN
        found = [n.item for n in named if not title or _matches_title(n.item, title)]
    else:
        found = [n.item for n in named if series and n.is_named(series)]
    if series:
        in_series = {n.item.id for n in named if n.in_series(series)}
        found = [i for i in found if i.id in in_series]

    if found:
        another_edition = isbn13 and (vol is not None or in_title)
        if another_edition and any(i.status != "wishlist" for i in found):
            return CheckOwnedResult(verdict="different_edition", matches=[i.id for i in found])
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
    if args.isbn and args.isbn.strip() and normalize_isbn(args.isbn) is None:
        raise ValueError("invalid ISBN")  # as the HTTP route's 422, not "not_found"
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
