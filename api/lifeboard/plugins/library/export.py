"""Export of the whole library as JSON or CSV: a manual escape hatch beside the backups.

Read-only. The JSON is the API's own shape with a version; the CSV is one row per item, for a
spreadsheet.
"""

import csv
import io
import json
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from lifeboard.plugins.library.models import (
    BookAttrs,
    FigureAttrs,
    GoodsAttrs,
    LibraryCollection,
    LibraryCollectionOut,
    LibraryItem,
    LibraryItemOut,
    to_out,
)

EXPORT_VERSION = 1
LIST_SEPARATOR = " / "
# Spreadsheets run a cell that starts with one of these as a formula (CSV injection).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
BOM = "\ufeff"


class LibraryExport(BaseModel):
    """The whole library. `version` changes only when a field is removed or changes meaning;
    a new field does not change it."""

    version: int = Field(
        EXPORT_VERSION, description="Format version of this document; 1 is the first."
    )
    exported_at: datetime
    include_deleted: bool = Field(description="Whether rows marked deleted are in the lists.")
    items: list[LibraryItemOut] = Field(
        description="Every item with every column, `attrs` and the looked-up `metadata`, "
        "ordered by created_at, then id."
    )
    collections: list[LibraryCollectionOut] = Field(
        description="The collections an item's collection_ids point at."
    )


def build_export(session: Session, *, include_deleted: bool, now: datetime) -> LibraryExport:
    items = select(LibraryItem).order_by(col(LibraryItem.created_at), col(LibraryItem.id))
    collections = select(LibraryCollection).order_by(
        col(LibraryCollection.sort_order), col(LibraryCollection.name), col(LibraryCollection.id)
    )
    if not include_deleted:
        items = items.where(col(LibraryItem.deleted_at).is_(None))
        collections = collections.where(col(LibraryCollection.deleted_at).is_(None))
    return LibraryExport(
        exported_at=now,
        include_deleted=include_deleted,
        items=[to_out(r) for r in session.exec(items)],
        collections=[
            LibraryCollectionOut.model_validate(r.model_dump()) for r in session.exec(collections)
        ],
    )


def _attr_columns() -> list[str]:
    """Every attrs key of any kind, in a fixed order: book, then figure, then goods."""
    names: list[str] = []
    for model in (BookAttrs, FigureAttrs, GoodsAttrs):
        names += [n for n in model.model_fields if n not in names]
    return names


CORE_COLUMNS = [
    "id",
    "kind",
    "status",
    "title",
    "subtitle",
    "title_yomi",
    "series",
    "series_index",
    "edition",
    "creators",
    "isbn13",
    "franchise",
    "jan",
    "quantity",
    "price_paid",
    "shop",
    "release",
    "location",
    "lent_to",
    "notes",
    "acquired_at",
    "collections",
    "lent_at",
    "created_at",
    "updated_at",
    "deleted_at",
]
ATTR_PREFIX = "attrs."
COLUMNS = CORE_COLUMNS + [ATTR_PREFIX + n for n in _attr_columns()]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return LIST_SEPARATOR.join(_text(v) for v in value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def safe_cell(value: Any) -> str:
    """The cell's text, with a single quote in front of anything a spreadsheet would run."""
    text = _text(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def csv_row(item: LibraryItemOut, collection_names: dict[str, str]) -> list[str]:
    core = item.model_dump()
    core["creators"] = [c["name"] for c in core["creators"]]
    core["collections"] = [collection_names.get(c, c) for c in core["collection_ids"]]
    attrs = item.attrs.model_dump()
    return [safe_cell(core.get(c)) for c in CORE_COLUMNS] + [
        safe_cell(attrs.get(c.removeprefix(ATTR_PREFIX))) for c in COLUMNS[len(CORE_COLUMNS) :]
    ]


def to_csv(export: LibraryExport) -> bytes:
    """UTF-8 with a byte order mark, so Excel reads Japanese text correctly."""
    names = {c.id: c.name for c in export.collections}
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for item in export.items:
        writer.writerow(csv_row(item, names))
    return (BOM + out.getvalue()).encode("utf-8", "replace")  # a stray surrogate is not a 500


def to_json(export: LibraryExport) -> bytes:
    return json.dumps(export.model_dump(mode="json"), ensure_ascii=False, indent=2).encode(
        "utf-8", "replace"
    )
