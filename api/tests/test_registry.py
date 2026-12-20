from dataclasses import replace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, RootModel
from sqlalchemy import Column, Integer, MetaData, Table
from sqlmodel import SQLModel

from lifeboard.core import registry as registry_module
from lifeboard.core.plugin import Ctx, McpTool, ToolInputError
from lifeboard.core.registry import (
    PLUGINS,
    RESERVED_IDS,
    PluginRegistryError,
    validate_metadata,
    validate_plugins,
)
from lifeboard.main import create_app
from tests.clients import auth_client
from tests.fakes import FakePlugin


def stub_table(name: str) -> type:
    return type("Stub", (), {"__tablename__": name})


def test_plugin_router_mounted_under_prefix() -> None:
    client = auth_client(create_app([FakePlugin("fake")]))
    response = client.get("/api/fake/ping")
    assert response.status_code == 200
    assert response.json() == {"pong": "fake"}


def test_table_without_prefix_rejected() -> None:
    plugin = FakePlugin("fake", tables=[stub_table("other_items")])
    with pytest.raises(PluginRegistryError, match="fake.*other_items"):
        validate_plugins([plugin])
    with pytest.raises(PluginRegistryError):
        create_app([plugin])


def test_table_prefix_needs_separator() -> None:
    plugin = FakePlugin("fake", tables=[stub_table("fakeitems")])
    with pytest.raises(PluginRegistryError, match="fakeitems"):
        validate_plugins([plugin])


def test_table_with_prefix_accepted() -> None:
    validate_plugins([FakePlugin("fake", tables=[stub_table("fake_items")])])


def test_duplicate_ids_rejected() -> None:
    with pytest.raises(PluginRegistryError, match="duplicate.*fake"):
        validate_plugins([FakePlugin("fake"), FakePlugin("fake")])


@pytest.mark.parametrize("bad", ["Fake", "1fake", "fa-ke", "fa_ke", ""])
def test_non_slug_id_rejected(bad: str) -> None:
    with pytest.raises(PluginRegistryError, match="slug"):
        validate_plugins([FakePlugin(bad)])


@pytest.mark.parametrize("reserved", sorted(RESERVED_IDS))
def test_reserved_id_rejected(reserved: str) -> None:
    with pytest.raises(PluginRegistryError, match="reserved"):
        validate_plugins([FakePlugin(reserved)])


def test_duplicate_table_names_rejected() -> None:
    plugin = FakePlugin("foo", tables=[stub_table("foo_items"), stub_table("foo_items")])
    with pytest.raises(PluginRegistryError, match="duplicate table.*foo_items"):
        validate_plugins([plugin])


def test_real_registry_is_valid() -> None:
    validate_plugins(PLUGINS)


def test_reserved_ids_cover_core_and_internal_names() -> None:
    assert {
        "plugins",
        "summaries",
        "health",
        "sync",
        "auth",
        "core",
        "mcp",
        "alembic",
        "sqlite",
    } <= RESERVED_IDS


def test_every_core_api_route_is_reserved() -> None:
    app = create_app([])
    first = {
        route.path.split("/")[2]
        for route in app.routes
        if getattr(route, "path", "").startswith("/api/")
    }
    assert first
    assert first <= RESERVED_IDS


def _metadata(*names: str) -> MetaData:
    md = MetaData()
    for name in names:
        Table(name, md, Column("id", Integer, primary_key=True))
    return md


def _owner(id: str, *names: str) -> FakePlugin:
    return FakePlugin(id, tables=[stub_table(name) for name in names])


def test_metadata_unlisted_rogue_table_rejected() -> None:
    with pytest.raises(PluginRegistryError, match="rogue"):
        validate_metadata(_metadata("fake_items", "rogue"), [_owner("fake", "fake_items")])


def test_metadata_listed_tables_accepted() -> None:
    validate_metadata(
        _metadata("fake_items", "other_things"),
        [_owner("fake", "fake_items"), _owner("other", "other_things")],
    )


def test_metadata_prefix_needs_separator() -> None:
    with pytest.raises(PluginRegistryError, match="fakeitems"):
        validate_metadata(_metadata("fakeitems"), [_owner("fake", "fakeitems")])


def test_metadata_table_must_be_listed_by_its_prefix_plugin() -> None:
    with pytest.raises(PluginRegistryError, match="'dummy_stolen'.*'dummy'"):
        validate_metadata(
            _metadata("dummy_stolen"), [_owner("dummy"), _owner("fake", "dummy_stolen")]
        )


def test_metadata_core_tables_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry_module, "CORE_TABLES", {"core_things"})
    validate_metadata(_metadata("core_things"), [])


def test_create_app_rejects_rogue_table_in_global_metadata() -> None:
    table = Table("rogue", SQLModel.metadata, Column("id", Integer, primary_key=True))
    try:
        with pytest.raises(PluginRegistryError, match="rogue"):
            create_app([FakePlugin("fake")])
    finally:
        SQLModel.metadata.remove(table)


def test_create_app_rejects_unlisted_table_with_plugin_prefix() -> None:
    table = Table("dummy_stolen", SQLModel.metadata, Column("id", Integer, primary_key=True))
    try:
        with pytest.raises(PluginRegistryError, match="dummy_stolen"):
            create_app([FakePlugin("fake")])
    finally:
        SQLModel.metadata.remove(table)


CORE_AUTH_TABLES = {
    "core_credential",
    "core_owner",
    "core_session",
    "core_setup_token",
    "core_used_flow",
}


def test_auth_tables_are_core_owned() -> None:
    assert CORE_AUTH_TABLES <= registry_module.CORE_TABLES
    assert set(SQLModel.metadata.tables) >= CORE_AUTH_TABLES


def test_every_core_prefixed_metadata_table_is_core_owned() -> None:
    core = {name for name in SQLModel.metadata.tables if name.startswith("core_")}
    assert core == registry_module.CORE_TABLES


def test_global_metadata_with_auth_models_is_valid() -> None:
    validate_metadata(SQLModel.metadata, PLUGINS)
    create_app()


def test_plugin_cannot_claim_a_core_table() -> None:
    with pytest.raises(PluginRegistryError, match="reserved"):
        validate_plugins([FakePlugin("core", tables=[stub_table("core_session")])])
    with pytest.raises(PluginRegistryError, match="core_session"):
        validate_plugins([FakePlugin("fake", tables=[stub_table("core_session")])])


class _Args(BaseModel):
    q: str


class _Answer(BaseModel):
    n: int


async def _count(ctx: Ctx, args: _Args) -> _Answer:
    return _Answer(n=len(args.q))


def _sync_count(ctx: Ctx, args: _Args) -> _Answer:
    return _Answer(n=len(args.q))


TOOL = McpTool(
    name="fake_count_things",
    description="Count things.",
    input_model=_Args,
    output_model=_Answer,
    handler=_count,
)


def _tool_plugin(*tools: McpTool) -> FakePlugin:
    plugin = FakePlugin("fake")
    plugin.tools = list(tools)
    return plugin


@pytest.mark.parametrize(
    "name", ["fake_count", "fake_count_things", "fake_top_10", "fake_x2", "fake_" + "a" * 59]
)
def test_tool_with_a_good_name_accepted(name: str) -> None:
    validate_plugins([_tool_plugin(replace(TOOL, name=name))])


@pytest.mark.parametrize(
    "name",
    [
        "",
        "count",
        "fake",
        "fake_",
        "other_count",
        "fakecount",
        "fake.count",
        "fake_Count",
        "fake_count-things",
        "fake_count.things",
        "fake_count__things",
        "fake__count",
        "fake_count_",
        "fake_1count",
        "fake_count\n",
        " fake_count",
        "fake_" + "a" * 60,
    ],
)
def test_tool_with_a_bad_name_rejected(name: str) -> None:
    with pytest.raises(PluginRegistryError, match="tool name"):
        validate_plugins([_tool_plugin(replace(TOOL, name=name))])


def test_duplicate_tool_rejected() -> None:
    with pytest.raises(PluginRegistryError, match="duplicate tool 'fake_count_things'"):
        validate_plugins([_tool_plugin(TOOL, replace(TOOL, description="Again."))])


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"handler": _sync_count}, "async def"),
        ({"description": ""}, "description"),
        ({"description": " \n"}, "description"),
        ({"input_model": dict}, "input_model"),
        ({"input_model": _Args(q="an instance")}, "input_model"),
        ({"output_model": dict[str, int]}, "output_model"),
        ({"output_model": None}, "output_model"),
    ],
)
def test_bad_tool_rejected_at_startup(change: dict[str, Any], match: str) -> None:
    with pytest.raises(PluginRegistryError, match=f"fake_count_things.*{match}"):
        create_app([_tool_plugin(replace(TOOL, **change))])


def test_tool_input_error_is_a_value_error() -> None:
    assert issubclass(ToolInputError, ValueError)


class _Listed(RootModel[list[int]]):
    pass


class _Either(RootModel[int | str]):
    pass


class _Plain:
    pass


class _OpaqueType(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    thing: _Plain  # a class pydantic can't describe in JSON schema


@pytest.mark.parametrize("field", ["input_model", "output_model"])
@pytest.mark.parametrize(
    "model", [_Listed, _Either, _OpaqueType, BaseModel], ids=lambda m: m.__name__
)
def test_tool_whose_schema_is_not_an_object_is_rejected(field: str, model: type) -> None:
    with pytest.raises(PluginRegistryError, match=f"fake_count_things.*{field}.*schema"):
        validate_plugins([_tool_plugin(replace(TOOL, **{field: model}))])


class _Node(BaseModel):
    children: list["_Node"] = []


def test_tool_whose_schema_root_is_a_reference_is_rejected() -> None:
    # Pydantic puts a recursive model's root behind a $ref; MCP wants "type": "object" there.
    with pytest.raises(PluginRegistryError, match="type 'object' at its root"):
        validate_plugins([_tool_plugin(replace(TOOL, input_model=_Node))])
