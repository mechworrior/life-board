"""NDL OpenSearch client and parser."""

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import httpx
from pydantic import BaseModel
from sqlmodel import Session, col, select

from lifeboard.core.writes import write_transaction
from lifeboard.plugins.library.db import next_received_at
from lifeboard.plugins.library.fts import index_item
from lifeboard.plugins.library.models import (
    BookAttrs,
    BookFields,
    Creator,
    LibraryItem,
    LibraryLookupCache,
    LookupResult,
)
from lifeboard.plugins.library.normalize import normalize_isbn, normalize_name

logger = logging.getLogger(__name__)

NDL_OPENSEARCH_URL = "https://ndlsearch.ndl.go.jp/api/opensearch"

_NS = {
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcndl": "http://ndl.go.jp/dcndl/terms/",
    "dcterms": "http://purl.org/dc/terms/",
    "openSearch": "http://a9.com/-/spec/opensearchrss/1.0/",
}
_XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
_ROLES = {
    "原作",
    "漫画",
    "著",
    "作",
    "絵",
    "画",
    "文",
    "訳",
    "編",
    "編著",
    "監修",
    "原案",
    "キャラクター原案",
    "作画",
    "イラスト",
}
_STATEMENT = re.compile(r"<li>責任表示：(.*?)</li>", re.S)


class ParsedRecord(BaseModel):
    fields: BookFields
    metadata: dict[str, Any]


class NdlClient:
    """Fetches raw OpenSearch XML for an ISBN."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def fetch_isbn(self, isbn13: str) -> str:
        response = await self._http.get(NDL_OPENSEARCH_URL, params={"isbn": isbn13})
        response.raise_for_status()
        return response.text


# Loading the CA bundle takes 0.1 s or more, and every check-owned request gets a client.
_ssl_context = lru_cache(maxsize=1)(httpx.create_ssl_context)


def new_http_client() -> httpx.AsyncClient:
    """An HTTP client with a short timeout; the caller closes it."""
    return httpx.AsyncClient(
        timeout=10, headers={"User-Agent": "life-board"}, verify=_ssl_context()
    )


async def get_ndl_client() -> AsyncIterator[NdlClient]:
    """FastAPI dependency yielding a client with a short timeout."""
    async with new_http_client() as http:
        yield NdlClient(http)


def _texts(item: ET.Element, tag: str, type_: str | None = None) -> list[str]:
    found = [
        (e.text or "").strip()
        for e in item.findall(tag, _NS)
        if type_ is None or e.get(_XSI_TYPE) == type_
    ]
    return [t for t in found if t]


def _first(item: ET.Element, tag: str, type_: str | None = None) -> str | None:
    texts = _texts(item, tag, type_)
    return texts[0] if texts else None


def _split_title(s: str | None) -> tuple[str | None, str | None]:
    if not s:
        return None, None
    head, sep, tail = s.partition(" : ")
    return head.strip(), (tail.strip() or None) if sep else None


def _parse_statement(statement: str) -> list[tuple[str, str | None]]:
    """Split a 責任表示 string into (name, role); roleless names take the next role."""
    out: list[tuple[str, str | None]] = []
    pending: list[str] = []
    for part in re.split(r"[,、]", statement):
        tokens = part.split()
        if not tokens:
            continue
        if len(tokens) >= 2 and tokens[-1] in _ROLES:
            role = tokens[-1]
            out.extend((name, role) for name in pending)
            pending = []
            out.append((" ".join(tokens[:-1]), role))
        else:
            pending.append(" ".join(tokens))
    out.extend((name, None) for name in pending)
    return out


def _creators(item: ET.Element) -> list[Creator]:
    names = _texts(item, "dc:creator")
    readings = _texts(item, "dcndl:creatorTranscription")
    yomi_by_name: dict[str, str] = {}
    if len(names) == len(readings):
        yomi_by_name = {
            normalize_name(n): re.sub(r"\s*,\s*", " ", r).strip()
            for n, r in zip(names, readings, strict=True)
        }
    description = item.findtext("description") or ""
    m = _STATEMENT.search(description)
    if m:
        pairs = _parse_statement(m.group(1))
        if pairs:
            return [
                Creator(name=n, yomi=yomi_by_name.get(normalize_name(n)), role=r) for n, r in pairs
            ]
    return [Creator(name=n, yomi=yomi_by_name.get(normalize_name(n))) for n in names]


def _record(item: ET.Element) -> ParsedRecord:
    title, subtitle = _split_title(_first(item, "dc:title"))
    volume = _first(item, "dcndl:volume")
    yomi, _ = _split_title(_first(item, "dcndl:titleTranscription"))
    price = _first(item, "dcndl:price")
    price_digits = re.search(r"\d[\d,]*", price or "")
    ndc = _first(item, "dc:subject", "dcndl:NDC10") or _first(item, "dc:subject", "dcndl:NDC9")
    fields = BookFields(
        title=title,
        subtitle=subtitle,
        title_yomi=yomi,
        series=title if volume else None,
        series_index=volume,
        edition=_first(item, "dcndl:edition"),
        creators=_creators(item),
        attrs=BookAttrs(
            publisher=_first(item, "dc:publisher"),
            label=_first(item, "dcndl:seriesTitle"),
            issued=_first(item, "dcterms:issued"),
            format=_first(item, "dcndl:genre"),
            list_price=int(price_digits.group().replace(",", "")) if price_digits else None,
            ndc=ndc,
        ),
    )
    metadata = fields.model_dump()
    metadata["ndl_bib_id"] = _first(item, "dc:identifier", "dcndl:NDLBibID")
    metadata["link"] = item.findtext("guid")
    metadata["jpno"] = _first(item, "dc:identifier", "dcndl:JPNO")
    return ParsedRecord(fields=fields, metadata=metadata)


def parse_opensearch(xml: str, isbn13: str) -> ParsedRecord | None:
    """Parse the best item whose ISBN matches isbn13, or None."""
    root = ET.fromstring(xml)
    matches = []
    for item in root.iter("item"):
        ids = _texts(item, "dc:identifier", "dcndl:ISBN") + _texts(
            item, "dc:identifier", "dcndl:ISBN13"
        )
        if any(normalize_isbn(i) == isbn13 for i in ids):
            matches.append(item)
    if not matches:
        return None
    preferred = next((i for i in matches if _first(i, "dc:identifier", "dcndl:NDLBibID")), None)
    return _record(preferred if preferred is not None else matches[0])


def _says_not_found(xml: str) -> bool:
    """Whether an answer without our ISBN is a search result that shows everything it found.
    Anything else, such as a maintenance page, says nothing about the book."""
    root = ET.fromstring(xml)
    total = (root.findtext("channel/openSearch:totalResults", "", _NS) or "").strip()
    shown = len(root.findall("channel/item"))
    return (
        root.tag == "rss" and re.fullmatch(r"[0-9]{1,9}", total) is not None and shown >= int(total)
    )


def _result(isbn13: str, record: ParsedRecord) -> LookupResult:
    return LookupResult(
        isbn13=isbn13, status="found", fields=record.fields, metadata=record.metadata
    )


async def lookup(session: Session, client: NdlClient, isbn13: str) -> LookupResult:
    """Look up an ISBN-13, using the cache for found records and never raising on network errors.

    "not_found" is NDL's clear answer; "unavailable" is everything that is worth another try.
    """
    cached = session.get(LibraryLookupCache, isbn13)
    if cached is not None and cached.status == "found":
        record = parse_opensearch(cached.raw, isbn13)
        if record is not None:
            return _result(isbn13, record)
    session.rollback()  # no transaction open across the network call
    try:
        raw = await client.fetch_isbn(isbn13)
        record = parse_opensearch(raw, isbn13)
    except (httpx.HTTPError, ET.ParseError):
        return LookupResult(isbn13=isbn13, status="unavailable")
    if record is None and not _says_not_found(raw):
        logger.warning("NDL gave an answer that is no search result")
        return LookupResult(isbn13=isbn13, status="unavailable")
    status = "found" if record else "not_found"
    with write_transaction(session):
        session.merge(
            LibraryLookupCache(
                isbn13=isbn13, source="ndl", status=status, raw=raw, fetched_at=datetime.now(UTC)
            )
        )
    if record is None:
        return LookupResult(isbn13=isbn13, status="not_found")
    return _result(isbn13, record)


async def retry_pending(session: Session, client: NdlClient) -> int:
    """Look up live items whose lookup is pending; returns how many were found. One that NDL
    clearly does not have is no longer pending either."""
    stmt = select(LibraryItem.id, LibraryItem.isbn13).where(
        col(LibraryItem.metadata_pending).is_(True),
        col(LibraryItem.deleted_at).is_(None),
        col(LibraryItem.isbn13).is_not(None),
    )
    pending = [(item_id, isbn) for item_id, isbn in session.exec(stmt) if isbn]
    session.rollback()
    resolved = 0
    for item_id, isbn13 in pending:
        try:
            resolved += await _retry_one(session, client, item_id, isbn13)
        except Exception:  # one bad record must not stop the others
            session.rollback()
            logger.exception("library retry of item %s failed", item_id)
    return resolved


async def _retry_one(session: Session, client: NdlClient, item_id: str, isbn13: str) -> bool:
    result = await lookup(session, client, isbn13)
    if result.status == "unavailable":
        return False
    with write_transaction(session):
        # Re-read under the lock: the item may have changed while we fetched.
        item = session.get(LibraryItem, item_id)
        if (
            item is None
            or item.isbn13 != isbn13
            or not item.metadata_pending
            or item.deleted_at is not None
        ):
            return False
        item.lookup_metadata = result.metadata  # None: not found, see lookup_missed()
        item.metadata_source = "ndl"
        item.metadata_fetched_at = datetime.now(UTC)
        item.metadata_pending = False
        item.received_at = next_received_at(session)  # devices with an offline copy want this
        session.add(item)
        index_item(session, item)
    return result.status == "found"
