"""Library tables and API schemas."""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel
from pydantic import Field as Bounds
from sqlalchemy import JSON, Column, DateTime, Text
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel

Status = Literal["owned", "wishlist", "lent", "gone"]


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:  # year 1 or 9999 with an offset
        raise ValueError("date out of range") from None


# Input types that only accept what SQLite can store; use them for every such input.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
SqliteInt = Annotated[int, Bounds(ge=-(2**63), le=2**63 - 1)]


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
    """One physical copy of a book."""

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
    attrs: BookAttrs = BookAttrs()
    location: str | None = None
    lent_to: str | None = None
    notes: str | None = None
    acquired_at: date | None = None
    collection_ids: list[str] = []
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deleted_at: UtcDatetime | None = None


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
    attrs: BookAttrs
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


class LibraryItemList(BaseModel):
    items: list[LibraryItemOut]


class LibraryChanges(BaseModel):
    """Items in the order the server stored them, deleted ones included."""

    items: list[LibraryItemOut]
    more: bool  # ask again after the last one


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


def to_out(item: LibraryItem) -> LibraryItemOut:
    """Build the API representation of a stored item."""
    data = item.model_dump()
    data["metadata"] = data.pop("lookup_metadata")
    return LibraryItemOut.model_validate(data)


def effective(item: LibraryItem, field: str) -> Any:
    """My value for a field, else the looked-up metadata value."""
    return getattr(item, field) or (item.lookup_metadata or {}).get(field)
