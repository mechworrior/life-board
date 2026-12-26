import asyncio
from datetime import UTC, datetime, timedelta
from typing import get_type_hints

from fastapi import APIRouter
from sqlmodel import SQLModel

from lifeboard.core.plugin import Ctx, DateRange, McpTool
from lifeboard.core.settings import get_settings
from lifeboard.plugins.library import LibraryPlugin, plugin
from lifeboard.plugins.library.models import LibraryItem
from lifeboard.plugins.library.summary import summary

END = datetime(2026, 3, 1, tzinfo=UTC)
RANGE = DateRange(start=END - timedelta(days=7), end=END)


def _item(item_id: str, created: datetime, status: str = "owned", **kw) -> LibraryItem:
    return LibraryItem(
        id=item_id,
        status=status,
        created_at=created,
        updated_at=created,
        received_at=created,
        **kw,
    )


def _run(session):
    return asyncio.run(summary(Ctx(session=session, settings=get_settings()), RANGE))


def test_metrics(library_session) -> None:
    items = [
        _item("a", END - timedelta(days=1), title="A", series_index="3"),
        _item("b", END - timedelta(days=2), title="B"),
        _item("c", END - timedelta(days=20), "wishlist", lookup_metadata={"title": "Meta C"}),
        _item("d", END - timedelta(days=30), "lent", title="D", lent_at=END - timedelta(days=1)),
        _item("e", END - timedelta(days=40), "gone", title="E"),
        _item("f", END - timedelta(days=1), title="F", deleted_at=END),
    ]
    library_session.add_all(items)
    library_session.commit()

    metrics = _run(library_session).metrics
    assert metrics["owned"] == 2
    assert metrics["wishlist"] == 1
    assert metrics["lent"] == 1
    assert metrics["added"] == 2
    assert [r["id"] for r in metrics["recent"]] == ["a", "b", "c"]
    assert metrics["recent"][0] == {
        "id": "a",
        "title": "A",
        "series_index": "3",
        "created_at": (END - timedelta(days=1)).isoformat(),
    }
    assert metrics["recent"][2]["title"] == "Meta C"


def test_attention_pending_and_lent(library_session) -> None:
    library_session.add_all(
        [
            _item(
                "old",
                END - timedelta(days=4),
                title="Old",
                isbn13="9784065411100",
                metadata_pending=True,
            ),
            _item("fresh", END - timedelta(days=2), title="Fresh", metadata_pending=True),
            _item(
                "gone-del",
                END - timedelta(days=9),
                title="Del",
                metadata_pending=True,
                deleted_at=END,
            ),
            _item(
                "long",
                END - timedelta(days=90),
                "lent",
                title="Long",
                lent_to="Taro",
                lent_at=END - timedelta(days=31),
            ),
            _item(
                "short",
                END - timedelta(days=90),
                "lent",
                title="Short",
                lent_to="Jiro",
                lent_at=END - timedelta(days=29),
            ),
        ]
    )
    library_session.commit()

    attention = {a.id: a for a in _run(library_session).attention}
    assert set(attention) == {"library-pending-old", "library-lent-long"}
    assert attention["library-pending-old"].action == "open"
    lent = attention["library-lent-long"]
    assert lent.detail == "Taro"
    assert lent.action == "open"
    assert lent.due == END - timedelta(days=1)


def test_a_book_ndl_does_not_have_is_to_be_filled_in_by_hand(library_session) -> None:
    def add(id: str, edited_after: bool = False, **kw) -> None:
        item = _item(id, END - timedelta(days=9), isbn13="9784999999903", **kw)
        item.metadata_source = "ndl"
        item.metadata_fetched_at = item.updated_at + timedelta(hours=-1 if edited_after else 1)
        library_session.add(item)

    author = [{"name": "A"}]
    add("bare", title="Bare")
    add("untitled", creators=author)
    add("filled", title="Filled", creators=author)  # nothing left to ask for
    add("seen", title="Seen", edited_after=True)
    add("found", lookup_metadata={"title": "Found"})
    add("deleted", title="Deleted", deleted_at=END)
    library_session.commit()

    attention = {a.id: a for a in _run(library_session).attention}
    assert {id: a.title for id, a in attention.items()} == {
        "library-not-found-bare": "Not found, fill in by hand: Bare",
        "library-not-found-untitled": "Not found, fill in by hand: (untitled)",
    }
    bare = attention["library-not-found-bare"]
    assert (bare.detail, bare.action) == ("9784999999903", "open")


def test_plugin_attributes() -> None:
    assert isinstance(plugin, LibraryPlugin)
    assert plugin.id == "library"
    assert plugin.name == "Ani Colle"
    assert "figures" in plugin.description and "goods" in plugin.description
    assert isinstance(plugin.router, APIRouter)
    assert {t.name for t in plugin.tools} == {
        "library_check_owned",
        "library_series_status",
        "library_collection_stats",
    }
    assert all(isinstance(t, McpTool) for t in plugin.tools)
    for tool in plugin.tools:  # the declared models are the ones the handler is written for
        hints = get_type_hints(tool.handler)
        assert (hints["args"], hints["return"]) == (tool.input_model, tool.output_model)
    assert len(plugin.tables) == 5  # items, collections, join rows, lookup cache, photos
    assert all(issubclass(t, SQLModel) for t in plugin.tables)
    assert all(t.__tablename__.startswith("library_") for t in plugin.tables)


def test_plugin_summary_delegates(library_session) -> None:
    result = asyncio.run(
        plugin.summary(Ctx(session=library_session, settings=get_settings()), RANGE)
    )
    assert result.metrics["owned"] == 0
    assert result.attention == []
