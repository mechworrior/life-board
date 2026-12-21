"""Library tables and API schemas."""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic import Field as PField
from sqlalchemy import JSON, Column, DateTime, Text
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel

from lifeboard.core.writes import SqliteInt, UtcDatetime

Status = Literal["owned", "wishlist", "lent", "gone", "preordered", "cancelled"]

# What a new row may be. A row made before the kinds existed keeps whatever it was given.
NEW_KINDS = ("book", "figure", "goods")
# Kinds that are not books: every book rule (check_owned, series_status, the tile's book counts)
# ignores them. An older kind such as "magazine" still counts as a book, as it always did.
OTHER_KINDS = ("figure", "goods")


def is_book(item: "LibraryItem") -> bool:
    return item.kind not in OTHER_KINDS


def kind_of(item: "LibraryItem") -> str:
    """book, figure or goods; a row of an older kind counts as a book."""
    return item.kind if item.kind in OTHER_KINDS else "book"


class UTCDateTime(TypeDecorator):
    """Stores aware datetimes as naive UTC and returns them as UTC."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime is not allowed")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


class LibraryItem(SQLModel, table=True):
    """One variant of a book, figure or goods item; a book is one physical copy."""

    __tablename__ = "library_items"

    id: str = Field(primary_key=True)
    kind: str = "book"
    status: str
    title: str | None = None
    subtitle: str | None = None
    title_yomi: str | None = None
    series: str | None = None
    series_index: str | None = None
    edition: str | None = None
    creators: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    isbn13: str | None = Field(default=None, index=True)
    franchise: str | None = None
    jan: str | None = Field(default=None, index=True)
    quantity: int = 1
    price_paid: int | None = None
    shop: str | None = None
    release: str | None = None  # YYYY-MM or YYYY-MM-DD
    attrs: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    location: str | None = None
    lent_to: str | None = None
    notes: str | None = None
    acquired_at: date | None = None
    collection_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    lent_at: datetime | None = Field(default=None, sa_column=Column(UTCDateTime, nullable=True))
    lookup_metadata: dict[str, Any] | None = Field(
        default=None, sa_column=Column("metadata", JSON(none_as_null=True), nullable=True)
    )
    metadata_source: str | None = None
    metadata_fetched_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    metadata_pending: bool = False
    created_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    received_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    deleted_at: datetime | None = Field(default=None, sa_column=Column(UTCDateTime, nullable=True))


class LibraryCollection(SQLModel, table=True):
    __tablename__ = "library_collections"

    id: str = Field(primary_key=True)
    name: str
    description: str | None = None
    sort_order: int = 0
    created_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    received_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    deleted_at: datetime | None = Field(default=None, sa_column=Column(UTCDateTime, nullable=True))


class LibraryItemCollection(SQLModel, table=True):
    """Join row kept equal to an item's collection_ids; no FKs so sync order is free."""

    __tablename__ = "library_item_collections"

    item_id: str = Field(primary_key=True)
    collection_id: str = Field(primary_key=True)


class LibraryPhoto(SQLModel, table=True):
    """One photo of an item. The bytes are a file in DATA_DIR/photos (photos.py); several rows
    may name one file. No FK to the item, like the join rows: the item may not be here yet."""

    __tablename__ = "library_photos"

    id: str = Field(primary_key=True)
    item_id: str = Field(index=True)
    file: str  # <sha256 hex>.<jpg|png|webp>, never a path
    content_type: str
    width: int
    height: int
    bytes: int
    sort_order: int = 0
    created_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))
    deleted_at: datetime | None = Field(default=None, sa_column=Column(UTCDateTime, nullable=True))


class LibraryLookupCache(SQLModel, table=True):
    __tablename__ = "library_lookup_cache"

    isbn13: str = Field(primary_key=True)
    source: str
    status: str
    raw: str = Field(sa_column=Column(Text, nullable=False))
    fetched_at: datetime = Field(sa_column=Column(UTCDateTime, nullable=False))


class Creator(BaseModel):
    name: str
    yomi: str | None = None
    role: str | None = None


class BookAttrs(BaseModel):
    publisher: str | None = None
    label: str | None = None
    issued: str | None = None
    format: str | None = None
    list_price: int | None = None
    ndc: str | None = None


MIN_YEAR, MAX_YEAR = 1900, 2999  # a date a person can really write; year 1 or 9999 is a typo
# The bound is checked only on a value that is new or changed (implausible_year), never on a
# stored row: what is already there is returned, and sent back, as it is.
DATE_ATTRS = ("ordered_at", "deposit_paid_at", "payment_due", "paid_at", "remind_after")


def _release_problem(value: str) -> str | None:
    """Why a release is not YYYY-MM or YYYY-MM-DD, or None."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}(-[0-9]{2})?", value):
        return "must be YYYY-MM or YYYY-MM-DD"
    try:
        date.fromisoformat(value if len(value) == 10 else f"{value}-01")
    except ValueError:
        return "not a real date"
    return None


def _release(value: str | None) -> str | None:
    """A release trimmed; blank is none. Its format is checked by bad_release, and only on a
    value that is new or changed: a stored odd release is returned and re-sent as it is."""
    if value is None or not value.strip():
        return None
    return value.strip()


def _jan(value: str | None) -> str | None:
    """A JAN (EAN-8 or EAN-13) with a valid check digit; blank is none."""
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not re.fullmatch(r"[0-9]{8}|[0-9]{13}", value):
        raise ValueError("must be 8 or 13 digits")
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(value[:-1])))
    if (10 - total % 10) % 10 != int(value[-1]):
        raise ValueError("check digit does not match")
    return value


Condition = Literal["new", "opened", "displayed", "damaged"]
GoodsType = Literal[
    "acrylic stand",
    "can badge",
    "keychain",
    "plush",
    "shikishi",
    "clear file",
    "tapestry",
    "blu-ray/dvd",
    "art book",
    "other",
]


# Yen and counts a person can really have. quantity is at most 9999 a row, so by_kind (a sum of
# quantities) stays under 2**53 - 1, the largest integer a browser reads exactly, until there
# are about 9e11 rows.
Yen = Annotated[SqliteInt, PField(ge=0, le=1_000_000_000)]
Quantity = Annotated[SqliteInt, PField(ge=1, le=9999)]
Pieces = Annotated[SqliteInt, PField(ge=1, le=9999)]
Millimetres = Annotated[SqliteInt, PField(ge=0, le=1_000_000)]


class PreorderAttrs(BaseModel):
    """What a preorder adds, on any kind."""

    ordered_at: date | None = None
    deposit: Yen | None = None
    deposit_paid_at: date | None = None
    payment_due: date | None = None
    paid_at: date | None = None
    release_first: str | None = None  # the first release date given, kept when it slips
    remind_after: date | None = None  # "still waiting" snooze

    _release_first = field_validator("release_first")(_release)


class CollectibleAttrs(PreorderAttrs):
    """What figures and goods share."""

    maker: str | None = None
    characters: list[str] = []  # the variant; empty for a box still sealed
    blind: bool | None = None  # one package holds a random item
    set_of: Pieces | None = None  # pieces in a set, when the JAN is for the set
    condition: Condition | None = None
    event: str | None = None
    prize: str | None = None
    list_price: Yen | None = None


class FigureAttrs(CollectibleAttrs):
    line: str | None = None
    line_number: str | None = None
    scale: str | None = None
    sculptor: str | None = None
    size_mm: Millimetres | None = None


class GoodsAttrs(CollectibleAttrs):
    type: GoodsType | None = None


ItemAttrs = BookAttrs | FigureAttrs | GoodsAttrs


def _attrs_model(kind: object) -> type[BaseModel]:
    if kind == "figure":
        return FigureAttrs
    if kind == "goods":
        return GoodsAttrs
    return BookAttrs


def _attrs_by_kind(data: object, *, strict: bool) -> object:
    """Replace data["attrs"] with the attrs model of data["kind"]. A pydantic discriminator
    cannot sit on a sibling field, and a plain union would pick a model by its keys.
    A stored row (strict=False) never fails: only the field that does not fit is dropped."""
    if not isinstance(data, dict):
        return data
    model = _attrs_model(data.get("kind", "book"))
    raw = data.get("attrs")
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if raw is None or (not strict and not isinstance(raw, dict)):
        raw = {}
    try:
        attrs = model.model_validate(raw)
    except ValidationError as exc:
        if strict:  # no input in the message
            first = exc.errors(include_input=False, include_url=False)[0]
            where = ".".join(str(p) for p in first["loc"])
            raise ValueError(f"attrs.{where}: {first['msg']}") from None
        bad = {e["loc"][0] for e in exc.errors() if e["loc"]}
        try:
            attrs = model.model_validate({k: v for k, v in raw.items() if k not in bad})
        except ValidationError:
            attrs = model()
    return {**data, "attrs": attrs}


class BookFields(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    title_yomi: str | None = None
    series: str | None = None
    series_index: str | None = None
    edition: str | None = None
    creators: list[Creator] = []
    attrs: BookAttrs = BookAttrs()


class LibraryItemIn(BaseModel):
    """Body of PUT /items/{id}; lookup fields are never writable."""

    # book, figure or goods; fixed once the row exists (put_item refuses another one).
    kind: str = "book"
    status: Status
    title: str | None = None
    subtitle: str | None = None
    title_yomi: str | None = None
    series: str | None = None
    series_index: str | None = None
    edition: str | None = None
    creators: list[Creator] = []
    isbn13: str | None = None
    # A column left out of a body keeps its stored value (put_item reads model_fields_set).
    franchise: str | None = None
    jan: str | None = None
    quantity: Quantity = 1
    price_paid: Yen | None = None
    shop: str | None = None
    release: str | None = None
    # Its model is the one of `kind`.
    attrs: ItemAttrs = BookAttrs()
    location: str | None = None
    lent_to: str | None = None
    notes: str | None = None
    acquired_at: date | None = None
    collection_ids: list[str] = []
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deleted_at: UtcDatetime | None = None

    _jan = field_validator("jan")(_jan)
    _release = field_validator("release")(_release)

    @model_validator(mode="before")
    @classmethod
    def _attrs_of_kind(cls, data: object) -> object:
        return _attrs_by_kind(data, strict=True)


class LibraryItemOut(BaseModel):
    id: str
    kind: str
    status: str
    title: str | None
    subtitle: str | None
    title_yomi: str | None
    series: str | None
    series_index: str | None
    edition: str | None
    creators: list[Creator]
    isbn13: str | None
    franchise: str | None
    jan: str | None
    quantity: int
    price_paid: int | None
    shop: str | None
    release: str | None
    attrs: ItemAttrs
    location: str | None
    lent_to: str | None
    notes: str | None
    acquired_at: date | None
    collection_ids: list[str]
    lent_at: datetime | None
    metadata: dict[str, Any] | None
    metadata_source: str | None
    metadata_fetched_at: datetime | None
    metadata_pending: bool
    created_at: datetime
    updated_at: datetime
    received_at: datetime
    deleted_at: datetime | None

    @model_validator(mode="before")
    @classmethod
    def _attrs_of_kind(cls, data: object) -> object:
        return _attrs_by_kind(data, strict=False)


class LibraryItemList(BaseModel):
    items: list[LibraryItemOut]


class LibraryChanges(BaseModel):
    """Items in the order the server stored them, deleted ones included."""

    items: list[LibraryItemOut]
    more: bool  # ask again after the last one


class PhotoOut(BaseModel):
    id: str
    item_id: str
    url: str  # GET it with the session cookie; the same photo always gives the same bytes
    content_type: str
    width: int
    height: int
    bytes: int
    sort_order: int
    created_at: datetime


class PhotoList(BaseModel):
    """Live photos (of items not deleted), item by item in the order they were put in."""

    photos: list[PhotoOut]


class PhotoOrderIn(BaseModel):
    """Body of PUT /items/{id}/photos/order: all of the item's photos, first one first."""

    photo_ids: list[uuid.UUID] = PField(max_length=100)


class LibraryCollectionIn(BaseModel):
    """Body of PUT /collections/{id}."""

    name: str
    description: str | None = None
    sort_order: SqliteInt = 0
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deleted_at: UtcDatetime | None = None


class LibraryCollectionOut(BaseModel):
    id: str
    name: str
    description: str | None
    sort_order: int
    created_at: datetime
    updated_at: datetime
    received_at: datetime
    deleted_at: datetime | None


class LibraryCollectionList(BaseModel):
    collections: list[LibraryCollectionOut]


class LookupResult(BaseModel):
    isbn13: str
    status: Literal["found", "not_found", "unavailable"]
    source: Literal["ndl"] = "ndl"
    fields: BookFields | None = None
    metadata: dict[str, Any] | None = None


def _year_of(value: object) -> int | None:
    text = value.isoformat() if isinstance(value, date) else value
    if isinstance(text, str) and re.match(r"[0-9]{4}-", text):
        return int(text[:4])
    return None


def stored_attrs(stored: LibraryItem | None) -> dict[str, Any]:
    """The stored attrs, or {} when there is none or it is not an object (a direct DB write)."""
    raw = stored.attrs if stored is not None else None
    return raw if isinstance(raw, dict) else {}


def bad_release(body: LibraryItemIn, stored: LibraryItem | None) -> str | None:
    """Why a release in this body is malformed, or None. Only a value that is new or differs
    from the stored row counts, like the year bound."""
    old_attrs = stored_attrs(stored)
    pairs = [("release", body.release, stored.release if stored is not None else None)]
    if body.kind != "book":
        pairs.append(
            (
                "attrs.release_first",
                body.attrs.model_dump(mode="json").get("release_first"),
                old_attrs.get("release_first"),
            )
        )
    for where, new, old in pairs:
        if new is not None and new != old and (why := _release_problem(new)) is not None:
            return f"{where}: {why}"
    return None


def implausible_year(body: LibraryItemIn, stored: LibraryItem | None) -> str | None:
    """Why a date in this body is outside MIN_YEAR..MAX_YEAR, or None. Only a value that is new
    or differs from the stored row counts: a stored odd date is sent back as it is."""
    attrs = body.attrs.model_dump(mode="json")
    old_attrs = stored_attrs(stored)
    new_attrs = (
        [(f"attrs.{n}", attrs.get(n), old_attrs.get(n)) for n in (*DATE_ATTRS, "release_first")]
        if body.kind != "book"
        else []
    )
    for where, new, old in (
        *new_attrs,
        ("release", body.release, stored.release if stored is not None else None),
        ("acquired_at", body.acquired_at, stored.acquired_at if stored is not None else None),
    ):
        year = _year_of(new)
        if year is not None and not MIN_YEAR <= year <= MAX_YEAR and str(new) != str(old):
            return f"{where}: year must be {MIN_YEAR} to {MAX_YEAR}"
    return None


def to_out(item: LibraryItem) -> LibraryItemOut:
    """Build the API representation of a stored item."""
    data = item.model_dump()
    data["metadata"] = data.pop("lookup_metadata")
    return LibraryItemOut.model_validate(data)


def lookup_missed(item: LibraryItem) -> bool:
    """Whether NDL clearly answered that it does not have this ISBN."""
    return item.metadata_source == "ndl" and item.lookup_metadata is None


def effective(item: LibraryItem, field: str) -> Any:
    """My value for a field, else the looked-up metadata value."""
    return getattr(item, field) or (item.lookup_metadata or {}).get(field)
