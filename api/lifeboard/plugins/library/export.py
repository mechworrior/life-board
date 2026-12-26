"""Export of the whole library as JSON or CSV: a manual escape hatch beside the backups.

Read-only. The JSON is the API's own shape with a version; the CSV is one row per item, for a
spreadsheet.
"""

import csv
import io
import json
from datetime import UTC, date, datetime
from typing import Any, Literal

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
    LibraryPhoto,
    to_out,
)

EXPORT_VERSION = 1
LIST_SEPARATOR = " / "
# Spreadsheets run a cell that starts with one of these as a formula (CSV injection): the OWASP
# list (a leading line feed too), plus the full-width forms Japanese locales may treat the same.
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")
BOM = "\ufeff"


class ExportPhoto(BaseModel):
    """A photo row. The bytes are the file `file` in DATA_DIR/photos, which the export does not
    hold: the export plus that folder is a full copy."""

    id: str
    file: str
    content_type: str
    width: int
    height: int
    bytes: int
    sort_order: int
    created_at: datetime
    deleted_at: datetime | None


class ExportItem(LibraryItemOut):
    """An item as the API returns it, plus the attrs exactly as stored."""

    damaged: Literal[False] = False
    stored_attrs: Any = Field(
        None,
        description="The attrs column as stored, before the model drops unknown keys or "
        "re-types values; `attrs` is the same data as the API returns it.",
    )
    photos: list[ExportPhoto] = Field(
        [],
        description="The item's photo rows in their order (deleted ones only with "
        "include_deleted). Each names a file of DATA_DIR/photos.",
    )


class DamagedItem(BaseModel):
    """A stored row the normal item model rejects (written around the API). Nothing is lost:
    `raw` has every stored column as stored."""

    damaged: Literal[True] = True
    id: str
    raw: dict[str, Any] = Field(description="Every column of the row as stored, as JSON.")
    photos: list[ExportPhoto] = Field([], description="As on a normal item.")


class LibraryExport(BaseModel):
    """The whole library. `version` changes only when a field is removed or changes meaning;
    a new field does not change it."""

    version: int = Field(
        EXPORT_VERSION, description="Format version of this document; 1 is the first."
    )
    exported_at: datetime
    include_deleted: bool = Field(description="Whether rows marked deleted are in the lists.")
    items: list[ExportItem | DamagedItem] = Field(
        description="Every item with every column, `attrs`, `stored_attrs` and the looked-up "
        "`metadata`, ordered by created_at, then id. A row the item model rejects comes as "
        "`damaged: true` with its stored columns in `raw`."
    )
    collections: list[LibraryCollectionOut] = Field(
        description="The collections an item's collection_ids point at."
    )


def _json_safe(value: Any) -> Any:
    """The value as JSON would carry it; anything odd becomes its text."""
    return json.loads(json.dumps(value, default=str, ensure_ascii=True))


def export_item(
    row: LibraryItem, photos: list[ExportPhoto] | None = None
) -> ExportItem | DamagedItem:
    try:
        out = to_out(row)
        item = ExportItem(**dict(out), stored_attrs=_json_safe(row.attrs), photos=photos or [])
        item.model_dump(mode="json")  # a row that cannot be written out is damaged too
        return item
    except Exception:  # noqa: BLE001 (any failure on one row must not stop the export)
        raw = {name: _json_safe(getattr(row, name, None)) for name in LibraryItem.model_fields}
        raw["metadata"] = raw.pop("lookup_metadata", None)
        return DamagedItem(id=str(row.id), raw=raw, photos=photos or [])


def build_export(session: Session, *, include_deleted: bool, now: datetime) -> LibraryExport:
    items = select(LibraryItem).order_by(col(LibraryItem.created_at), col(LibraryItem.id))
    collections = select(LibraryCollection).order_by(
        col(LibraryCollection.sort_order), col(LibraryCollection.name), col(LibraryCollection.id)
    )
    if not include_deleted:
        items = items.where(col(LibraryItem.deleted_at).is_(None))
        collections = collections.where(col(LibraryCollection.deleted_at).is_(None))
    photo_rows = select(LibraryPhoto).order_by(
        col(LibraryPhoto.sort_order), col(LibraryPhoto.created_at), col(LibraryPhoto.id)
    )
    if not include_deleted:
        photo_rows = photo_rows.where(col(LibraryPhoto.deleted_at).is_(None))
    photos: dict[str, list[ExportPhoto]] = {}
    for photo in session.exec(photo_rows):
        photos.setdefault(photo.item_id, []).append(ExportPhoto.model_validate(photo.model_dump()))
    return LibraryExport(
        exported_at=now,
        include_deleted=include_deleted,
        items=[export_item(r, photos.get(str(r.id))) for r in session.exec(items)],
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
    "damaged",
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


def _damaged_csv_row(item: DamagedItem, collection_names: dict[str, str]) -> list[str]:
    """What can be written of a damaged row: scalars as stored, odd lists as their text."""
    raw = item.raw
    core = dict(raw) | {"damaged": True}
    creators = raw.get("creators")
    if isinstance(creators, list):
        core["creators"] = [c.get("name") if isinstance(c, dict) else c for c in creators]
    ids = raw.get("collection_ids")
    if isinstance(ids, list):
        core["collections"] = [collection_names.get(c, c) if isinstance(c, str) else c for c in ids]
    else:
        core["collections"] = ids
    attrs = raw.get("attrs")
    attrs = attrs if isinstance(attrs, dict) else {}
    return [safe_cell(core.get(c)) for c in CORE_COLUMNS] + [
        safe_cell(attrs.get(c.removeprefix(ATTR_PREFIX))) for c in COLUMNS[len(CORE_COLUMNS) :]
    ]


def csv_row(item: ExportItem | DamagedItem, collection_names: dict[str, str]) -> list[str]:
    if isinstance(item, DamagedItem):
        return _damaged_csv_row(item, collection_names)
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
