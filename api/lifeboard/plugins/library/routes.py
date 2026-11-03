"""Library HTTP routes; mounted by the registry under /api/library."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session, col, delete

from lifeboard.core.db import get_session
from lifeboard.plugins.library.fts import index_item
from lifeboard.plugins.library.models import (
    LibraryItem,
    LibraryItemCollection,
    LibraryItemIn,
    LibraryItemOut,
    LibraryLookupCache,
    LookupResult,
    to_out,
)
from lifeboard.plugins.library.ndl import NdlClient, get_ndl_client, lookup, parse_opensearch
from lifeboard.plugins.library.normalize import normalize_isbn

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]


def _clean_isbn(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    isbn = normalize_isbn(raw)
    if isbn is None:
        raise HTTPException(status_code=422, detail="invalid ISBN")
    return isbn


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
    else:
        row.metadata_pending = True


@router.put("/items/{item_id}", response_model=LibraryItemOut)
async def put_item(item_id: uuid.UUID, body: LibraryItemIn, session: SessionDep) -> LibraryItemOut:
    """Idempotent last-write-wins upsert of one item."""
    isbn = _clean_isbn(body.isbn13)
    key = str(item_id)
    row = session.get(LibraryItem, key)
    if row is not None and body.updated_at <= row.updated_at:
        return to_out(row)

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
    row.attrs = body.attrs.model_dump()
    row.collection_ids = list(dict.fromkeys(body.collection_ids))
    row.isbn13 = isbn
    row.received_at = datetime.now(UTC)
    if body.status != "lent":
        row.lent_at = None
    elif not was_lent or row.lent_at is None:
        row.lent_at = body.updated_at
    if isbn_changed:
        _fill_lookup(session, row)

    session.add(row)
    session.exec(delete(LibraryItemCollection).where(col(LibraryItemCollection.item_id) == key))
    if row.deleted_at is None:
        session.add_all(
            LibraryItemCollection(item_id=key, collection_id=cid) for cid in row.collection_ids
        )
    session.flush()
    index_item(session, row)
    session.commit()
    session.refresh(row)
    return to_out(row)


@router.get("/lookup", response_model=LookupResult)
async def get_lookup(
    isbn: Annotated[str, Query()],
    session: SessionDep,
    client: Annotated[NdlClient, Depends(get_ndl_client)],
) -> LookupResult:
    """Look up an ISBN in NDL without touching any item."""
    isbn13 = normalize_isbn(isbn)
    if isbn13 is None:
        raise HTTPException(status_code=422, detail="invalid ISBN")
    return await lookup(session, client, isbn13)
