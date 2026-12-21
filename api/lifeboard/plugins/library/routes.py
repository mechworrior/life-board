"""Library HTTP routes; mounted by the registry under /api/library."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AfterValidator
from sqlmodel import Session, and_, col, delete, or_, select

from lifeboard.core.db import get_session
from lifeboard.core.plugin import SyncHandler
from lifeboard.core.writes import UtcDatetime, write_transaction
from lifeboard.plugins.library.db import next_received_at
from lifeboard.plugins.library.export import LibraryExport, build_export, to_csv, to_json
from lifeboard.plugins.library.fts import index_item, search_item_ids
from lifeboard.plugins.library.matching import (
    CheckOwnedResponse,
    SeriesStatus,
    check_owned_response,
    has_copy,
    is_collectible_question,
    series_status_for_session,
)
from lifeboard.plugins.library.models import (
    NEW_KINDS,
    OTHER_KINDS,
    LibraryChanges,
    LibraryCollection,
    LibraryCollectionIn,
    LibraryCollectionList,
    LibraryCollectionOut,
    LibraryItem,
    LibraryItemCollection,
    LibraryItemIn,
    LibraryItemList,
    LibraryItemOut,
    LibraryLookupCache,
    LookupResult,
    Status,
    bad_release,
    effective,
    implausible_year,
    lookup_missed,
    to_out,
)
from lifeboard.plugins.library.ndl import NdlClient, get_ndl_client, lookup, parse_opensearch
from lifeboard.plugins.library.normalize import (
    normalize_isbn,
    normalize_jan,
    normalize_name,
    normalize_text,
    parse_volume,
)
from lifeboard.plugins.library.photo_routes import router as photo_router
from lifeboard.plugins.library.stats import CollectionStats, collection_stats

router = APIRouter()
router.include_router(photo_router)

logger = logging.getLogger(__name__)

# How long check-owned (asked in a bookshop) waits for NDL before answering without it.
CHECK_OWNED_LOOKUP_S = 4.0
# How long a "not found" counts for a book saved later. NDL gets new books all the time.
NOT_FOUND_FRESH = timedelta(days=1)


def _no_nul(value: str) -> str:
    if "\0" in value:  # ends the query string inside SQLite's FTS5
        raise ValueError("NUL is not allowed")
    return value


# Every text query parameter.
QueryText = Annotated[str, AfterValidator(_no_nul)]
SessionDep = Annotated[Session, Depends(get_session)]
Kind = Literal["book", "figure", "goods"]


def _clean_isbn(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    isbn = normalize_isbn(raw)
    if isbn is None:
        raise HTTPException(status_code=422, detail="invalid ISBN")
    return isbn


def _clean_jan(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    jan = normalize_jan(raw)
    if jan is None:
        raise HTTPException(status_code=422, detail="invalid JAN")
    return jan


def _fill_lookup(session: Session, row: LibraryItem) -> None:
    """Fill lookup fields from the cache, or mark them pending; never uses the network."""
    row.lookup_metadata = None
    row.metadata_source = None
    row.metadata_fetched_at = None
    row.metadata_pending = False
    if row.isbn13 is None:
        return
    cached = session.get(LibraryLookupCache, row.isbn13)
    record = (
        parse_opensearch(cached.raw, row.isbn13) if cached and cached.status == "found" else None
    )
    if cached is not None and record is not None:
        row.lookup_metadata = record.metadata
        row.metadata_source = "ndl"
        row.metadata_fetched_at = cached.fetched_at
    elif (
        cached is not None
        and cached.status == "not_found"
        and datetime.now(UTC) - cached.fetched_at < NOT_FOUND_FRESH
    ):
        row.metadata_source = "ndl"  # without metadata: see lookup_missed()
        row.metadata_fetched_at = cached.fetched_at
    else:
        row.metadata_pending = True


def _missed_long_ago(row: LibraryItem) -> bool:
    """NDL adds new books late, so saving a book that it did not have asks again after a day."""
    return (
        lookup_missed(row)
        and row.metadata_fetched_at is not None
        and datetime.now(UTC) - row.metadata_fetched_at >= NOT_FOUND_FRESH
    )


@router.put("/items/{item_id}", response_model=LibraryItemOut)
def put_item(item_id: uuid.UUID, body: LibraryItemIn, session: SessionDep) -> LibraryItemOut:
    """Idempotent last-write-wins upsert of one item."""
    isbn = _clean_isbn(body.isbn13)
    with write_transaction(session):
        return _upsert_item(item_id, body, isbn, session)


def _upsert_item(
    item_id: uuid.UUID, body: LibraryItemIn, isbn: str | None, session: Session
) -> LibraryItemOut:
    key = str(item_id)
    row = session.get(LibraryItem, key)
    # A body from before the kinds existed always says "book" with book attrs: applied to a
    # figure it would turn it into a book and drop its fields. Refused even when stale.
    if row is None and body.kind not in NEW_KINDS:
        raise HTTPException(status_code=422, detail="kind: must be book, figure or goods")
    if row is not None and body.kind != row.kind:
        raise HTTPException(status_code=422, detail="kind: cannot change after creation")
    if row is not None and body.updated_at <= row.updated_at:
        return to_out(row)
    if (why := bad_release(body, row) or implausible_year(body, row)) is not None:
        raise HTTPException(status_code=422, detail=why)

    is_new = row is None
    if row is None:
        row = LibraryItem(
            id=key,
            status=body.status,
            created_at=body.created_at,
            updated_at=body.updated_at,
            received_at=body.updated_at,
        )
    isbn_changed = is_new or row.isbn13 != isbn
    was_lent = not is_new and row.status == "lent"
    for name in (
        "kind",
        "status",
        "title",
        "subtitle",
        "title_yomi",
        "series",
        "series_index",
        "edition",
        "location",
        "lent_to",
        "notes",
        "acquired_at",
        "created_at",
        "updated_at",
        "deleted_at",
    ):
        setattr(row, name, getattr(body, name))
    row.creators = [c.model_dump() for c in body.creators]
    row.attrs = body.attrs.model_dump(mode="json")
    # A body from before these columns existed leaves them as they are.
    for name in ("franchise", "jan", "quantity", "price_paid", "shop", "release"):
        if name in body.model_fields_set:
            setattr(row, name, getattr(body, name))
    row.collection_ids = list(dict.fromkeys(body.collection_ids))
    row.isbn13 = isbn
    row.received_at = next_received_at(session)
    if body.status != "lent":
        row.lent_at = None
    elif not was_lent or row.lent_at is None:
        row.lent_at = body.updated_at
    if isbn_changed or _missed_long_ago(row):
        _fill_lookup(session, row)

    session.add(row)
    session.exec(delete(LibraryItemCollection).where(col(LibraryItemCollection.item_id) == key))
    if row.deleted_at is None:
        session.add_all(
            LibraryItemCollection(item_id=key, collection_id=cid) for cid in row.collection_ids
        )
    session.flush()
    index_item(session, row)
    session.refresh(row)
    return to_out(row)


@router.get("/lookup", response_model=LookupResult)
async def get_lookup(
    isbn: QueryText,
    session: SessionDep,
    client: Annotated[NdlClient, Depends(get_ndl_client)],
) -> LookupResult:
    """Look up an ISBN in NDL without touching any item."""
    isbn13 = normalize_isbn(isbn)
    if isbn13 is None:
        raise HTTPException(status_code=422, detail="invalid ISBN")
    return await lookup(session, client, isbn13)


def _sort_key(item: LibraryItem) -> tuple[str, bool, int, str]:
    title = normalize_text(effective(item, "title") or "")
    series = effective(item, "series")
    index = effective(item, "series_index")
    volume = parse_volume(index) if index else None
    return (normalize_text(series) if series else title, volume is None, volume or 0, title)


@router.get("/items", response_model=LibraryItemList)
def list_items(
    session: SessionDep,
    q: QueryText | None = None,
    status: Status | None = None,
    collection_id: QueryText | None = None,
    series: QueryText | None = None,
    kind: Kind | None = None,
    updated_since: UtcDatetime | None = None,
    include_deleted: bool = False,
) -> LibraryItemList:
    """Items matching the filters, ordered by series, volume and title. Kind book also takes
    the rows of an older kind."""
    stmt = select(LibraryItem)
    if kind == "book":
        stmt = stmt.where(col(LibraryItem.kind).notin_(OTHER_KINDS))
    elif kind is not None:
        stmt = stmt.where(LibraryItem.kind == kind)
    if not include_deleted:
        stmt = stmt.where(col(LibraryItem.deleted_at).is_(None))
    if status is not None:
        stmt = stmt.where(LibraryItem.status == status)
    if updated_since is not None:
        stmt = stmt.where(col(LibraryItem.received_at) >= updated_since)
    if collection_id is not None:
        in_collection = select(LibraryItemCollection.item_id).where(
            col(LibraryItemCollection.collection_id) == collection_id
        )
        stmt = stmt.where(col(LibraryItem.id).in_(in_collection))
    if q is not None and q.strip():
        stmt = stmt.where(col(LibraryItem.id).in_(search_item_ids(session, q)))
    rows = list(session.exec(stmt))
    if series is not None:
        wanted = normalize_text(series)
        rows = [r for r in rows if (s := effective(r, "series")) and normalize_text(s) == wanted]
    rows.sort(key=_sort_key)
    return LibraryItemList(items=[to_out(r) for r in rows])


@router.get("/changes", response_model=LibraryChanges)
def list_changes(
    session: SessionDep,
    after: UtcDatetime | None = None,
    after_id: QueryText = "",
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> LibraryChanges:
    """One page of the items written after a position: the received_at and id of the last item
    the device has. This is how it keeps its offline copy; no position means from the start."""
    received_at, id = col(LibraryItem.received_at), col(LibraryItem.id)
    stmt = select(LibraryItem).order_by(received_at, id).limit(limit + 1)
    if after is not None:
        stmt = stmt.where(or_(received_at > after, and_(received_at == after, id > after_id)))
    rows = list(session.exec(stmt))
    return LibraryChanges(items=[to_out(r) for r in rows[:limit]], more=len(rows) > limit)


@router.get("/items/{item_id}", response_model=LibraryItemOut)
def get_item(item_id: uuid.UUID, session: SessionDep) -> LibraryItemOut:
    """One item, deleted or not."""
    row = session.get(LibraryItem, str(item_id))
    if row is None:
        raise HTTPException(status_code=404, detail="item not found")
    return to_out(row)


def _collection_out(row: LibraryCollection) -> LibraryCollectionOut:
    return LibraryCollectionOut.model_validate(row.model_dump())


@router.get("/collections", response_model=LibraryCollectionList)
def list_collections(session: SessionDep) -> LibraryCollectionList:
    """Live collections ordered by sort_order, then name."""
    stmt = (
        select(LibraryCollection)
        .where(col(LibraryCollection.deleted_at).is_(None))
        .order_by(col(LibraryCollection.sort_order), col(LibraryCollection.name))
    )
    return LibraryCollectionList(collections=[_collection_out(r) for r in session.exec(stmt)])


@router.put("/collections/{collection_id}", response_model=LibraryCollectionOut)
def put_collection(
    collection_id: uuid.UUID, body: LibraryCollectionIn, session: SessionDep
) -> LibraryCollectionOut:
    """Idempotent last-write-wins upsert of one collection."""
    with write_transaction(session):
        return _upsert_collection(collection_id, body, session)


def _upsert_collection(
    collection_id: uuid.UUID, body: LibraryCollectionIn, session: Session
) -> LibraryCollectionOut:
    key = str(collection_id)
    row = session.get(LibraryCollection, key)
    if row is not None and body.updated_at <= row.updated_at:
        return _collection_out(row)
    if row is None:
        row = LibraryCollection(
            id=key,
            name=body.name,
            created_at=body.created_at,
            updated_at=body.updated_at,
            received_at=datetime.now(UTC),
        )
    for name in ("name", "description", "sort_order", "created_at", "updated_at", "deleted_at"):
        setattr(row, name, getattr(body, name))
    row.received_at = datetime.now(UTC)
    session.add(row)
    session.flush()
    session.refresh(row)
    return _collection_out(row)


def _sync_item(session: Session, id: uuid.UUID, body: LibraryItemIn) -> bool:
    return put_item(id, body, session).updated_at == body.updated_at


def _sync_collection(session: Session, id: uuid.UUID, body: LibraryCollectionIn) -> bool:
    return put_collection(id, body, session).updated_at == body.updated_at


SYNC = [
    SyncHandler("items", LibraryItemIn, _sync_item),
    SyncHandler("collections", LibraryCollectionIn, _sync_collection),
]


async def _cache_lookup(session: Session, client: NdlClient, isbn13: str) -> bool:
    """Try to have the lookup cached for check-owned; False when NDL gave no answer."""
    if has_copy(session, isbn13):
        return True
    try:
        async with asyncio.timeout(CHECK_OWNED_LOOKUP_S):
            return (await lookup(session, client, isbn13)).status != "unavailable"
    except TimeoutError:
        logger.info("check-owned lookup timed out")
    except Exception:
        logger.exception("check-owned lookup failed")
    return False


@router.get("/check-owned", response_model=CheckOwnedResponse)
async def get_check_owned(
    session: SessionDep,
    client: Annotated[NdlClient, Depends(get_ndl_client)],
    isbn: QueryText | None = None,
    title: QueryText | None = None,
    creator: QueryText | None = None,
    jan: QueryText | None = None,
    kind: Kind | None = None,
    maker: QueryText | None = None,
    line: QueryText | None = None,
    characters: Annotated[list[QueryText] | None, Query()] = None,
    goods_type: QueryText | None = None,
    edition: QueryText | None = None,
) -> CheckOwnedResponse:
    """Is this book, figure or goods item already owned, lent, on order or wanted? Without a
    kind it looks at books only, unless a JAN alone is given. The last five arguments say more
    of a figure or goods item asked for by title."""
    isbn13 = _clean_isbn(isbn)
    jan13 = _clean_jan(jan)
    title = title if title and normalize_text(title) else None
    creator = creator if creator and normalize_name(creator) else None
    if not (isbn13 or jan13 or title or creator):
        raise HTTPException(status_code=422, detail="give an isbn, jan, title or creator")
    looked_up = True
    collectible = is_collectible_question(kind, jan13, isbn13)
    if isbn13 and not collectible:  # series and volume of a special edition: the cached lookup
        looked_up = await _cache_lookup(session, client, isbn13)
    response = check_owned_response(
        session,
        isbn=isbn13,
        title=title,
        creator=creator,
        jan=jan13,
        kind=kind,
        maker=maker,
        line=line,
        characters=characters,
        goods_type=goods_type,
        edition=edition,
    )
    response.lookup_unavailable = not looked_up
    return response


@router.get("/series-status", response_model=SeriesStatus)
def get_series_status(
    session: SessionDep, series: Annotated[QueryText, Query(min_length=1)]
) -> SeriesStatus:
    """Owned volumes of a series and the gaps below the highest."""
    return series_status_for_session(session, series)


@router.get("/stats", response_model=CollectionStats)
def get_stats(session: SessionDep, kind: Kind | None = None) -> CollectionStats:
    """Counts and yen spent by kind, franchise and year: the numbers of the MCP tool
    library_collection_stats, for the Spend view."""
    items = session.exec(select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None)))
    return collection_stats(list(items), kind)


@router.get(
    "/export",
    response_model=LibraryExport,
    responses={
        200: {
            "description": "A download: JSON (the LibraryExport shape) or CSV (one row per item, "
            "UTF-8 with a byte order mark; columns are the item's fields, then `attrs.<name>`).",
            "content": {"text/csv": {"schema": {"type": "string"}}},
            "headers": {"Content-Disposition": {"schema": {"type": "string"}}},
        }
    },
)
def get_export(
    session: SessionDep,
    format: Literal["csv", "json"] = "json",  # noqa: A002 (the query parameter's name)
    include_deleted: bool = False,
) -> Response:
    """Every item and collection as a file; read-only. Deleted rows only with include_deleted."""
    now = datetime.now(UTC)
    export = build_export(session, include_deleted=include_deleted, now=now)
    body, media = (
        (to_csv(export), "text/csv; charset=utf-8")
        if format == "csv"
        else (to_json(export), "application/json")
    )
    name = f"ani-colle-{now.date().isoformat()}.{format}"
    return Response(
        content=body,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
