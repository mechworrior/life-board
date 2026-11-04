import pytest
from fastapi.testclient import TestClient

from lifeboard.core.registry import PLUGINS, PluginRegistryError, validate_plugins
from lifeboard.main import create_app
from tests.fakes import FakePlugin


def stub_table(name: str) -> type:
    return type("Stub", (), {"__tablename__": name})


def test_plugin_router_mounted_under_prefix() -> None:
    client = TestClient(create_app([FakePlugin("fake")]))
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


@pytest.mark.parametrize("reserved", ["plugins", "summaries", "health", "auth", "core", "mcp"])
def test_reserved_id_rejected(reserved: str) -> None:
    with pytest.raises(PluginRegistryError, match="reserved"):
        validate_plugins([FakePlugin(reserved)])


def test_duplicate_table_names_rejected() -> None:
    plugin = FakePlugin("foo", tables=[stub_table("foo_items"), stub_table("foo_items")])
    with pytest.raises(PluginRegistryError, match="duplicate table.*foo_items"):
        validate_plugins([plugin])


def test_real_registry_is_valid() -> None:
    validate_plugins(PLUGINS)
