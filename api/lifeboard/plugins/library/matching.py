"""Ownership matching and series gap detection."""

import re
import unicodedata
from typing import Literal, NamedTuple, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, col, select

from lifeboard.core.plugin import Ctx, ToolInputError
from lifeboard.plugins.library.entries import ItemFacts, facts
from lifeboard.plugins.library.models import (
    OTHER_KINDS,
    BookFields,
    LibraryItem,
    LibraryItemOut,
    LibraryLookupCache,
    effective,
    is_book,
    stored_attrs,
    to_out,
)
from lifeboard.plugins.library.ndl import parse_opensearch
from lifeboard.plugins.library.normalize import (
    normalize_isbn,
    normalize_jan,
    normalize_name,
    normalize_text,
    normalize_yomi,
    parse_volume,
)

Verdict = Literal[
    "owned", "different_edition", "lent", "preordered", "wishlist", "maybe", "not_found"
]

_AFTER_VOLUME = r"(?=$|[ (\[「『【]|:(?!\d))"
# A number in a title is a volume only when marked (第3巻, 3巻, (3), vol.3, #3), after a space,
# or glued to a non-Latin name (進撃の巨人3, but not 1Q84), and only as a whole digit run.
_TITLE_VOLUME = re.compile(
    r"(?: ?\( ?第?(\d{1,4})巻? ?\)"
    r"| ?第 ?(\d{1,4}) ?巻?"
    r"| ?(?<!\d)(\d{1,4}) ?巻"
    r"| ?(?:(?<![a-z])vol(?:ume)?\.? ?|\#)(\d{1,4}) ?巻?"
    r"| (\d{1,4})"
    r"|(?P<glued>(?<![\da-z .])\d{1,4}))"
    rf"{_AFTER_VOLUME}"
)
# 上, 中, 下 and BOOK 1 are volumes under the same conditions.
_WORD_VOLUME = re.compile(
    r"(?: ?\( ?([上中下])巻? ?\)| ([上中下])巻?| ?([上中下])巻| ?(?<![a-z])(book ?\d{1,4}))"
    rf"{_AFTER_VOLUME}"
)
# What may follow the volume in a typed title. Only publishers' labels in brackets, and editions
# that number their volumes like the regular one (a 完全版 or manga 文庫 has other contents).
_EDITION_NOTE = re.compile(
    r" ?(?:[(\[【](?![上中下] )[^()\[\]【】\d巻]*"
    r"(?:コミックス?|comics|(?<!漫画)(?<!コミック)文庫|新書|ノベルス|ブックス)(?: ?digital)?[)\]】]"
    r"|[(\[【]?(?:(?:初回|数量|期間)?限定|特装|通常|特別)版[)\]】]?)$"
)
_VOLUME_MARK = re.compile(r"^(?:vol(?:ume)?\.?|#)\s*")
_DIGIT_GAP = re.compile(r"(?<=\d)[\s・·‧]+(?=\d)")

# A volume: its number, or the normalized index when it isn't only a number ("上").
Volume = int | str


class CheckOwnedResult(BaseModel):
    verdict: Verdict
    matches: list[str]
    items: list[ItemFacts] = []  # the matches; filled in by the MCP tool only
    lookup_unavailable: bool = Field(
        False,
        description="True: this ISBN was never looked up, so another edition of the same book "
        "may be owned. Ask again with its title before saying it is not.",
    )


class SeriesStatus(BaseModel):
    series: str
    owned_volumes: list[int]
    gaps: list[int]
    highest: int | None
    other_volumes: list[str]


class CheckOwnedArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    isbn: str | None = Field(
        None, description="ISBN-10 or ISBN-13. The surest way to name one edition."
    )
    title: str | None = Field(
        None,
        description="The full title. It may end in the volume: 'ONE PIECE 3'. Part of a title, or "
        "the name of a series without a volume, gives 'maybe' at best.",
    )
    creator: str | None = Field(
        None,
        description="An author or artist. Narrows the other arguments; alone, it finds every "
        "book by them.",
    )
    series: str | None = Field(
        None,
        description="The full name of the series, without a volume. Alone, any volume matches.",
    )
    volume: int | str | None = Field(
        None,
        description="The volume: 3, or 上. Needs a title, series or isbn to say of what.",
    )
    jan: str | None = Field(
        None,
        description="The JAN barcode (8 or 13 digits) of a figure or goods item. It names one "
        "product, so alone it looks at figures and goods, never books. With a title it also "
        "makes the same title on a row with another JAN a 'maybe', not 'owned'.",
    )
    kind: Literal["book", "figure", "goods"] | None = Field(
        None,
        description="What is asked about. Without it, a title, isbn, series or creator means a "
        "book, and a jan alone means a figure or goods item. 'figure' or 'goods' with a title "
        "(and no jan) looks at that kind only; a figure's or goods item's title needs it.",
    )


class SeriesStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series: str = Field(description="The full name of the series, without a volume.")


def _series(item: LibraryItem) -> str | None:
    return effective(item, "series")


def _series_index(item: LibraryItem) -> str | None:
    return effective(item, "series_index")


# Statuses that answer "do I have it", best first. A preordered book is "on order": counted like
# a lent one (his, but not in hand). A cancelled preorder and a gone book are not held.
_RANK = ("owned", "lent", "preordered", "wishlist")


def _status_verdict(matches: list[LibraryItem]) -> CheckOwnedResult:
    ordered = sorted(matches, key=lambda i: _RANK.index(i.status))
    verdict = cast(Verdict, ordered[0].status)
    return CheckOwnedResult(verdict=verdict, matches=[i.id for i in ordered])


def _volume(raw: int | str | None) -> Volume | None:
    """A given volume or series index as a comparable value; None when blank."""
    text = unicodedata.normalize("NFKC", str(raw if raw is not None else "")).casefold().strip()
    number = parse_volume(_VOLUME_MARK.sub("", text))
    if number is not None:
        return number
    return normalize_text(re.sub(r"^\(?([上中下])巻?\)?$", r"\1", text)) or None


class _TitleVolume(NamedTuple):
    name: str
    volume: Volume
    glued: bool = False


def _clean(title: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def _title_volumes(title: str, *, at_end: bool = False) -> list[_TitleVolume]:
    """Every (name, volume) a title can be read as, or only those that end it."""
    text = _clean(title)
    found = []
    for pattern in (_TITLE_VOLUME, _WORD_VOLUME):
        for m in pattern.finditer(text):
            volume = _volume(next(g for g in m.groups() if g))
            # A str from _TITLE_VOLUME is a number past MAX_VOLUME: a year, not a volume.
            if volume is None or isinstance(volume, str) == (pattern is _TITLE_VOLUME):
                continue
            if not at_end or m.end() == len(text):
                glued = m.groupdict().get("glued") is not None
                found.append(_TitleVolume(text[: m.start()], volume, glued))
    return found


def _without_edition_notes(title: str) -> list[str]:
    """The title with its last one, two and three edition notes dropped."""
    shorter = [_clean(title)]
    while len(shorter) <= 3 and (cut := _EDITION_NOTE.sub("", shorter[-1])) != shorter[-1]:
        shorter.append(cut)
    return [t for t in shorter[1:] if _key(t)]


def _key(s: str) -> str:
    """normalize_text that keeps digit runs apart, so "X2 3" is not "X23"."""
    return normalize_text(_DIGIT_GAP.sub("\0", unicodedata.normalize("NFKC", s)))


def _yomi_key(s: str) -> str:
    return normalize_yomi(_DIGIT_GAP.sub("\0", unicodedata.normalize("NFKC", s)))


def _with_subtitle(title: str, subtitle: str | None) -> list[str]:
    """The title, and the ways to write it together with its subtitle."""
    return [title, f"{title} {subtitle}", f"{title}: {subtitle}"] if subtitle else [title]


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
            if type(v.volume) is not type(self.volume) or v.volume == self.volume
        ]
        self._subtitle = effective(item, "subtitle")
        full = [f for t in titles for f in _with_subtitle(t, self._subtitle)]
        self._title_names = {_key(t) for t in full} | {name for name, _ in self._read}
        if yomi:
            self._title_names.add(_yomi_key(yomi))
        self._names = self._title_names | {_key(self.series or "")}
        self._names.discard("")
        self._titles = self._own_titles(
            titles, {_key(s) for s in (self.series, meta.get("series")) if s}
        )
        if yomi and self.volume is None and not self._read:
            self._titles.add(_yomi_key(yomi))
        self._titles.discard("")

    def _own_titles(self, titles: list[str], series: set[str]) -> set[str]:
        """The titles that name this book alone. Of a volume, one that is the name of its series
        does not: it is what all volumes are called."""
        own: set[str] = set()
        for title in titles:
            forms = {
                _key(form)
                for t in (title, *_without_edition_notes(title))
                for form in _with_subtitle(t, self._subtitle)
            }
            if self.volume is None or (series and not forms & series):
                own |= forms
        return own

    def is_titled(self, title: str) -> bool:
        """Whether title is the exact title of this book, and not only of its series."""
        return _key(title) in self._titles or _yomi_key(title) in self._titles

    def is_named(self, name: str) -> bool:
        return _key(name) in self._names or _yomi_key(name) in self._names

    def title_volumes(self, name: str) -> set[Volume]:
        """volumes(), but none when only the series has that name."""
        own = _key(name) in self._title_names or _yomi_key(name) in self._title_names
        return self.volumes(name) if own else set()

    def volumes(self, name: str) -> set[Volume]:
        """Which volumes this is of something called exactly name; more than one if its title
        can be read in more than one way."""
        keys = (_key(name), _yomi_key(name))
        found = {v for n, v in self._read if n in keys}
        if self.volume is not None and self.is_named(name):
            found.add(self.volume)
        return found

    def is_volume(self, name: str, volume: Volume) -> bool:
        return volume in self.volumes(name)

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


def _is_wish(names: _Names) -> bool:
    return names.item.status == "wishlist"


class _Found(NamedTuple):
    items: list[LibraryItem]
    by_volume: bool  # a volume was given
    exact: bool = True  # False: the title is only like theirs, or the name of their series
    unsure: bool = False  # exact, but the title also names other books that matter


def _find(named: list[_Names], title: str | None, series: str | None, vol: Volume | None) -> _Found:
    """Items that are the title, series and volume asked for, else those that may be."""
    in_title = []
    for read in _title_volumes(title or "", at_end=True):
        if not _key(read.name):  # title "第3巻": the series says of what
            if series:
                in_title.append(read._replace(name=series))
        # 進撃の巨人3 is a volume only of a series we know.
        elif not read.glued or any(n.is_named(read.name) for n in named):
            in_title.append(read)

    pool = [n for n in named if not series or n.in_series(series)]
    by_volume = vol is not None or bool(in_title)
    if vol is not None:
        names = [n for n in (series, title) if n]
        names += [r.name for r in in_title if r.volume == vol]
        found = [n.item for n in pool if any(n.is_volume(name, vol) for name in names)]
        return _Found(found, by_volume)
    if not title:
        return _Found([n.item for n in pool if not series or n.is_named(series)], by_volume)
    found = [n for n in pool if any(n.is_volume(r.name, r.volume) for r in in_title)]
    # The whole title may itself be a name that ends in a number (エリア 88).
    titled = [] if found else [n for n in pool if n.is_titled(title)]
    if found := found or titled:
        names = [title, *_without_edition_notes(title)]
        alike = [n for n in pool if n in found or any(n.is_named(name) for name in names)]
        # A wish must not hide what I already have under that name,
        hidden = all(_is_wish(n) for n in found) and not all(_is_wish(n) for n in alike)
        # and a title that several volumes share doesn't say which one is meant.
        volumes = {n.volume for n in titled} - {None}
        if volumes:
            volumes |= {v for n in pool for name in names for v in n.title_volumes(name)}
        if hidden or len(volumes) > 1:
            return _Found([n.item for n in alike], by_volume, unsure=True)
        return _Found([n.item for n in found], by_volume)
    similar = [
        n.item
        for n in pool
        if n.is_named(title) or (not in_title and _matches_title(n.item, title))
    ]
    return _Found(similar, by_volume, exact=False)


def _edition_verdict(found: list[LibraryItem]) -> CheckOwnedResult:
    """The verdict when found is the book asked for by ISBN, under another ISBN."""
    if any(i.status != "wishlist" for i in found):
        return CheckOwnedResult(verdict="different_edition", matches=[i.id for i in found])
    return _status_verdict(found)


def _maybe(found: list[LibraryItem]) -> CheckOwnedResult:
    return _status_verdict(found).model_copy(update={"verdict": "maybe"})


_NOT_FOUND = CheckOwnedResult(verdict="not_found", matches=[])


def _live(items: list[LibraryItem]) -> list[LibraryItem]:
    return [i for i in items if i.deleted_at is None and is_book(i) and i.status in _RANK]


# ---- figures and goods ----


def is_collectible_question(kind: str | None, jan: str | None, isbn: str | None) -> bool:
    """A figure or goods question: a kind says so, and so does a JAN alone (it is no book's)."""
    return kind in OTHER_KINDS or (kind is None and bool(jan) and not isbn)


def _characters(item: LibraryItem) -> set[str]:
    names = stored_attrs(item).get("characters") or []
    return {k for c in names if isinstance(c, str) and (k := normalize_text(c))}


def _attr_key(item: LibraryItem, name: str) -> str:
    value = stored_attrs(item).get(name)
    return normalize_text(value) if isinstance(value, str) else ""


def _is_set(item: LibraryItem) -> bool:
    pieces = stored_attrs(item).get("set_of")
    return isinstance(pieces, int) and pieces > 1


def _is_blind(item: LibraryItem) -> bool:
    return bool(stored_attrs(item).get("blind"))


def _jan_verdict(found: list[LibraryItem]) -> CheckOwnedResult:
    """The verdict for rows that have the JAN asked for. A random package, or one JAN that holds
    different characters or both a set and single pieces, never says "owned": it names a box,
    not what is in it. Whether the JAN is shared looks at every row with it, wishes too (a wish
    for another character says the box holds several); owning counts only the held ones."""
    held = [i for i in found if i.status != "wishlist"]
    if not held:
        return _status_verdict(found)
    shared = any(_is_blind(i) for i in found) or len({frozenset(_characters(i)) for i in found}) > 1
    mixed = len({_is_set(i) for i in held}) > 1
    if shared or mixed:
        return _maybe(found)
    return _status_verdict(found)


class _Asked(NamedTuple):
    """What a figure or goods question says of the product, besides its title."""

    title: str
    maker: str
    line: str
    characters: set[str]
    goods_type: str
    edition: str
    jan: str = (
        ""  # the JAN asked, when it is a valid one: a row with another JAN is another product
    )


def _same_product(item: LibraryItem, asked: _Asked) -> bool:
    """False when both name a maker, or both a line, and they differ."""
    maker, line = _attr_key(item, "maker"), _attr_key(item, "line")
    return not (asked.maker and maker and asked.maker != maker) and not (
        asked.line and line and asked.line != line
    )


def _differs(item: LibraryItem, asked: _Asked) -> bool:
    """Whether the same title may be another variant: other characters, goods type, edition or
    JAN. A row that records no characters or no type, or has no JAN, says nothing against the
    question (a bare row is still owned for "Frieren"); what both name and differs does."""
    characters = _characters(item)
    kind = _attr_key(item, "type")
    return (
        bool(asked.jan and item.jan and asked.jan != item.jan)
        or bool(asked.characters and characters and asked.characters != characters)
        or bool(asked.goods_type and kind and asked.goods_type != kind)
        or asked.edition != _key(item.edition or "")
    )


def _title_forms(item: LibraryItem) -> set[str]:
    return {_key(f) for f in _with_subtitle(item.title or "", item.subtitle) if f}


def _collectible_by_title(pool: list[LibraryItem], asked: _Asked) -> CheckOwnedResult:
    """When no row has the JAN asked (or none was): the exact title, then the title rules of
    books for what is only like it."""
    clean: list[LibraryItem] = []
    doubtful: list[LibraryItem] = []
    wanted = _key(asked.title)
    for item in pool:
        exact = wanted in _title_forms(item)
        if not (exact or any(_contains(f, wanted) for f in _text_fields(item))):
            continue
        if not _same_product(item, asked):
            continue
        # A random package or a set is never owned by title: the box could be the other thing.
        sure = exact and not _differs(item, asked) and not _is_blind(item) and not _is_set(item)
        (clean if sure else doubtful).append(item)
    # A wish must not hide what I already have under that title.
    wish_only = bool(clean) and all(i.status == "wishlist" for i in clean)
    if clean and not (wish_only and any(i.status != "wishlist" for i in doubtful)):
        return _status_verdict(clean)
    touched = [i for i in pool if i in clean or i in doubtful]
    return _maybe(touched) if touched else _NOT_FOUND


def _check_collectible(
    items: list[LibraryItem],
    *,
    kind: str | None,
    jan: str | None,
    title: str | None,
    maker: str | None,
    line: str | None,
    characters: list[str] | None,
    goods_type: str | None,
    edition: str | None,
) -> CheckOwnedResult:
    """check_owned for figures and goods. A JAN names one product, so it is looked up among both
    kinds; the title rules look only at the kind asked."""
    pool = [
        i for i in items if i.deleted_at is None and i.kind in OTHER_KINDS and i.status in _RANK
    ]
    jan13 = normalize_jan(jan) if jan else None
    if jan13 and (found := [i for i in pool if i.jan == jan13]):
        return _jan_verdict(found)
    if kind not in OTHER_KINDS or not (title and normalize_text(title)):
        return _NOT_FOUND
    asked = _Asked(
        title,
        normalize_text(maker or ""),
        normalize_text(line or ""),
        {k for c in characters or [] if (k := normalize_text(c))},
        normalize_text(goods_type or ""),
        _key(edition or ""),
        jan13 or "",
    )
    return _collectible_by_title([i for i in pool if i.kind == kind], asked)


def check_owned(
    items: list[LibraryItem],
    *,
    isbn: str | None = None,
    title: str | None = None,
    creator: str | None = None,
    series: str | None = None,
    volume: int | str | None = None,
    jan: str | None = None,
    kind: str | None = None,
    maker: str | None = None,
    line: str | None = None,
    characters: list[str] | None = None,
    goods_type: str | None = None,
    edition: str | None = None,
) -> CheckOwnedResult:
    """Decide whether a book is already owned, lent, wanted or unknown.

    With a kind of figure or goods, or a JAN alone, it answers for those instead (see
    _check_collectible); a question without a kind looks only at books.

    A title without a volume has to be the exact title of a book. One that is only similar, or
    that is the name of a series of which some volumes are here, is a "maybe". So is an exact one
    that is only a wish, or is shared by several volumes, when that would hide owned books.
    """
    if is_collectible_question(kind, jan, isbn):
        return _check_collectible(
            items,
            kind=kind,
            jan=jan,
            title=title,
            maker=maker,
            line=line,
            characters=characters,
            goods_type=goods_type,
            edition=edition,
        )
    live = _live(items)
    title = title if title and normalize_text(title) else None
    creator = creator if creator and normalize_name(creator) else None
    series = series if series and normalize_text(series) else None
    vol = _volume(volume)
    isbn13 = normalize_isbn(isbn) if isbn else None

    if isbn13:
        found = [i for i in live if i.isbn13 and normalize_isbn(i.isbn13) == isbn13]
        if found:
            return _status_verdict(found)
    if isbn13:  # one book: an author never identifies it, nor a series without the volume
        named_enough = title or (series and vol is not None)
    else:  # a volume alone, or with an author, names no book
        named_enough = title or series or (creator and vol is None)
    if not named_enough:
        return _NOT_FOUND

    named = [_Names(i) for i in live if not creator or _matches_creator(i, creator)]
    similar: list[LibraryItem] = []
    for asked in [title, *_without_edition_notes(title or "")]:
        found = _find(named, asked, series, vol)
        if found.unsure:
            return _maybe(found.items)
        if found.items and found.exact:
            as_edition = isbn13 and found.by_volume
            return (_edition_verdict if as_edition else _status_verdict)(found.items)
        similar = similar or found.items
    return _maybe(similar) if similar else _NOT_FOUND


def _same_book(item: LibraryItem, fields: BookFields) -> bool:
    """Is this the book of a record without a volume? Unlike a typed title, the record's has to
    be the item's title exactly, and what both know of subtitle and creators has to agree."""
    meta = item.lookup_metadata or {}
    titles = {_key(t) for t in (item.title, meta.get("title")) if t}
    subtitle = effective(item, "subtitle")
    creators = [c.name for c in fields.creators if normalize_name(c.name)]
    return (
        _key(fields.title or "") in titles
        and not _series_index(item)
        and (not subtitle or not fields.subtitle or _key(subtitle) == _key(fields.subtitle))
        and (
            not creators
            or not _creator_entries(item)
            or any(_matches_creator(item, name) for name in creators)
        )
    )


def series_status(items: list[LibraryItem], series: str) -> SeriesStatus:
    """Which volumes of a series are held, which are missing below the highest. The volumes
    are those check_owned finds, so a gap is never one it would call owned or lent."""
    volumes: set[int] = set()
    other: set[str] = set()
    for item in items:
        if item.deleted_at is not None or not is_book(item) or item.status not in ("owned", "lent"):
            continue
        names = _Names(item)
        if not names.in_series(series):
            continue
        for volume in names.volumes(series):
            if isinstance(volume, int):
                volumes.add(volume)
            else:  # the index as I wrote it, if that is where it comes from
                other.add((_series_index(item) or volume) if volume == names.volume else volume)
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


def _collectible_items(session: Session) -> list[LibraryItem]:
    """The live figures and goods."""
    return list(
        session.exec(
            select(LibraryItem).where(
                col(LibraryItem.deleted_at).is_(None),
                col(LibraryItem.kind).in_(OTHER_KINDS),
            )
        )
    )


def _live_items(session: Session) -> list[LibraryItem]:
    """The live books: figures and goods never take part in a book question."""
    return list(
        session.exec(
            select(LibraryItem).where(
                col(LibraryItem.deleted_at).is_(None),
                col(LibraryItem.kind).notin_(OTHER_KINDS),
            )
        )
    )


def has_copy(session: Session, isbn13: str) -> bool:
    """Whether a live item has exactly this ISBN, so its lookup cannot change the verdict."""
    copy = select(LibraryItem.id).where(
        LibraryItem.isbn13 == isbn13,
        col(LibraryItem.status).notin_(("gone", "cancelled")),
        col(LibraryItem.kind).notin_(OTHER_KINDS),
        col(LibraryItem.deleted_at).is_(None),
    )
    return session.exec(copy).first() is not None


def _refuse_another_volume(volume: int | str | None, book: BookFields) -> None:
    """ToolInputError when the volume given is not the one the ISBN is."""
    given, known = _volume(volume), _volume(book.series_index)
    # 1 and 上 may be the same volume.
    if given is not None and type(given) is type(known) and given != known:
        raise ToolInputError(
            f"volume: this isbn is volume {book.series_index} of {book.series!r}; "
            "leave out the isbn or the volume"
        )


def check_owned_for_session(
    session: Session,
    *,
    isbn: str | None = None,
    title: str | None = None,
    creator: str | None = None,
    series: str | None = None,
    volume: int | str | None = None,
    jan: str | None = None,
    kind: str | None = None,
    maker: str | None = None,
    line: str | None = None,
    characters: list[str] | None = None,
    goods_type: str | None = None,
    edition: str | None = None,
) -> CheckOwnedResult:
    """check_owned over the live items, taking what a cached lookup knows about the ISBN.
    The last seven arguments are for figures and goods only."""
    if is_collectible_question(kind, jan, isbn):
        return check_owned(
            _collectible_items(session),
            title=title,
            jan=jan,
            kind=kind,
            maker=maker,
            line=line,
            characters=characters,
            goods_type=goods_type,
            edition=edition,
        )
    isbn13 = normalize_isbn(isbn) if isbn else None
    series = series if series and normalize_text(series) else None
    volume = volume if _volume(volume) is not None else None
    # What to ask for, best first.
    asked = [(series, volume)]
    record = None
    if isbn13:
        cached = session.get(LibraryLookupCache, isbn13)
        record = (
            parse_opensearch(cached.raw, isbn13) if cached and cached.status == "found" else None
        )
    if isbn13 and record:
        book = record.fields
        if series is None and volume is None:
            asked = [(book.series, book.series_index)]
        else:
            if not has_copy(session, isbn13):
                _refuse_another_volume(volume, book)
            volume = volume if volume is not None else book.series_index
            # My copy may carry the caller's name for the series instead of the record's.
            asked = [(book.series or book.title, volume), (series, volume)]
    items = _live_items(session)
    unsure = _NOT_FOUND  # or the first "maybe": a surer answer may still follow
    for asked_series, asked_volume in asked:
        result = check_owned(
            items,
            isbn=isbn,
            title=title,
            creator=creator,
            series=asked_series,
            volume=asked_volume,
        )
        if result.verdict not in ("maybe", "not_found"):
            return result
        if unsure.verdict == "not_found":
            unsure = result
    if record and not record.fields.series_index:
        found = [i for i in _live(items) if _same_book(i, record.fields)]
        if creator and normalize_name(creator):
            found = [i for i in found if _matches_creator(i, creator)]
        if found:
            return _edition_verdict(found)
    return unsure


class CheckOwnedResponse(BaseModel):
    verdict: Verdict
    items: list[LibraryItemOut]
    # The ISBN could not be looked up just now, so another edition may have been missed.
    lookup_unavailable: bool = False


def check_owned_response(session: Session, **kwargs) -> CheckOwnedResponse:
    """check_owned_for_session with the matches loaded as items."""
    result = check_owned_for_session(session, **kwargs)
    items = [row for i in result.matches if (row := session.get(LibraryItem, i)) is not None]
    return CheckOwnedResponse(verdict=result.verdict, items=[to_out(i) for i in items])


def _filled(*values: str | None) -> bool:
    return any(v and v.strip() for v in values)


async def check_owned_tool(ctx: Ctx, args: CheckOwnedArgs) -> CheckOwnedResult:
    """MCP tool: is this book, figure or goods item already in the library? Never uses the
    network."""
    isbn13 = normalize_isbn(args.isbn) if args.isbn else None
    # Refuse a question nothing can match, instead of answering "not_found".
    if args.isbn and args.isbn.strip() and isbn13 is None:
        raise ToolInputError("invalid ISBN")
    jan13 = normalize_jan(args.jan) if args.jan else None
    if args.jan and args.jan.strip() and jan13 is None:
        raise ToolInputError("invalid JAN")
    named = any(s and normalize_text(s) for s in (args.title, args.series))
    creator = args.creator and normalize_name(args.creator)
    if args.kind in OTHER_KINDS or (args.kind is None and jan13 and not isbn13):
        # Figures and goods: a JAN or a title names one. A creator, series and volume are a
        # book's, and an empty answer to them would read as "you own nothing".
        if not (jan13 or (args.title and normalize_text(args.title))):
            raise ToolInputError("a figure or goods question needs a jan or a title")
        if isbn13 or _filled(args.creator, args.series) or _volume(args.volume) is not None:
            raise ToolInputError("isbn, creator, series and volume are a book's: leave them out")
        result = check_owned_for_session(
            ctx.session, title=args.title, jan=jan13, kind=args.kind, creator=None
        )
        return _described(ctx.session, result, unavailable=False)
    if jan13:
        raise ToolInputError("a jan is for figures and goods: leave it out when asking for a book")
    if not (isbn13 or named or creator):  # the route takes no series
        raise ToolInputError("give an isbn, title, creator or series")
    volume = _volume(args.volume)
    if volume is not None and not (isbn13 or named):
        raise ToolInputError(
            "a volume needs a title, series or isbn: an author and a number do not name a book"
        )
    result = check_owned_for_session(
        ctx.session,
        isbn=args.isbn,
        title=args.title,
        creator=args.creator,
        series=args.series,
        volume=args.volume,
    )
    unavailable = (
        isbn13 is not None
        and not (named and volume is not None)  # else the caller said which book it is
        and not has_copy(ctx.session, isbn13)
        and ctx.session.get(LibraryLookupCache, isbn13) is None
    )
    return _described(ctx.session, result, unavailable=unavailable)


def _described(
    session: Session, result: CheckOwnedResult, *, unavailable: bool
) -> CheckOwnedResult:
    """The result with its matches as facts. A copy: _NOT_FOUND is shared."""
    found = (session.get(LibraryItem, i) for i in result.matches)
    return result.model_copy(
        update={
            "items": [facts(item) for item in found if item is not None],
            "lookup_unavailable": unavailable,
        }
    )


def series_status_for_session(session: Session, series: str) -> SeriesStatus:
    """series_status over the live items."""
    return series_status(_live_items(session), series)


async def series_status_tool(ctx: Ctx, args: SeriesStatusArgs) -> SeriesStatus:
    """MCP tool: which volumes of a series are owned and which are missing?"""
    if not normalize_text(args.series):
        raise ToolInputError("give a series")
    items = _live_items(ctx.session)
    # "No gaps" would be a wrong answer about a series I don't know by that name.
    if not any(_Names(i).is_named(args.series) for i in _live(items)):
        raise ToolInputError(
            "series: no owned, lent or wanted book is in a series of that name; "
            "give its full name, which get_entries can find from a part of it"
        )
    return series_status(items, args.series)
