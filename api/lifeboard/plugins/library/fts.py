"""Full-text index kept in step with items, and search over it."""

from sqlalchemy import text
from sqlmodel import Session

from lifeboard.plugins.library.models import LibraryItem, stored_attrs
from lifeboard.plugins.library.normalize import normalize_text

_COLUMNS = ("title", "yomi", "series", "creators", "notes", "franchise", "characters")


def _join(values: list[str | None]) -> str:
    return " ".join(n for n in (normalize_text(v) for v in values if v) if n)


def index_item(session: Session, item: LibraryItem) -> None:
    """Replace the item's FTS row; deleted items get none."""
    conn = session.connection()
    conn.execute(text("DELETE FROM library_items_fts WHERE item_id = :id"), {"id": item.id})
    if item.deleted_at is not None:
        return
    meta = item.lookup_metadata or {}
    creators = item.creators or meta.get("creators") or []
    characters = stored_attrs(item).get("characters")
    row = {
        "id": item.id,
        "title": _join([item.title or meta.get("title"), item.subtitle or meta.get("subtitle")]),
        "yomi": _join(
            [item.title_yomi or meta.get("title_yomi")] + [c.get("yomi") for c in creators]
        ),
        "series": _join([item.series or meta.get("series")]),
        "creators": _join([c.get("name") for c in creators]),
        "notes": _join([item.notes]),
        "franchise": _join([item.franchise]),
        "characters": _join(characters if isinstance(characters, list) else []),
    }
    conn.execute(
        text(
            "INSERT INTO library_items_fts "
            "(item_id, title, yomi, series, creators, notes, franchise, characters) "
            "VALUES (:id, :title, :yomi, :series, :creators, :notes, :franchise, :characters)"
        ),
        row,
    )


def search_item_ids(session: Session, query: str) -> list[str]:
    """Item ids matching the query as a substring of any indexed column."""
    q = normalize_text(query)
    if not q:
        return []
    conn = session.connection()
    if len(q) >= 3:
        phrase = '"' + q.replace('"', '""') + '"'
        rows = conn.execute(
            text("SELECT item_id FROM library_items_fts WHERE library_items_fts MATCH :q"),
            {"q": phrase},
        )
    else:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where = " OR ".join(f"{c} LIKE :p ESCAPE '\\'" for c in _COLUMNS)
        rows = conn.execute(
            text(f"SELECT item_id FROM library_items_fts WHERE {where}"),
            {"p": f"%{escaped}%"},
        )
    return [r[0] for r in rows]
