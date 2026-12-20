"""Plugin registry and startup validation."""

import re

from sqlalchemy import MetaData

from lifeboard.core.plugin import ServerPlugin
from lifeboard.plugins import dummy, library

PLUGINS: list[ServerPlugin] = [
    dummy.plugin,
    library.plugin,
]

_SLUG = re.compile(r"^[a-z][a-z0-9]*$")


# Ids the core owns under /api (auth, core, mcp included), plus names of internal tables
# (alembic_version, sqlite_sequence).
RESERVED_IDS = {
    "plugins",
    "summaries",
    "health",
    "sync",
    "auth",
    "core",
    "mcp",
    "alembic",
    "sqlite",
}

# Core-owned tables allowed outside any plugin prefix (core/auth_models.py).
CORE_TABLES: set[str] = {
    "core_credential",
    "core_owner",
    "core_session",
    "core_setup_token",
    "core_used_flow",
}


class PluginRegistryError(ValueError):
    """Raised when the plugin list violates the registry rules."""


def validate_plugins(plugins: list[ServerPlugin]) -> None:
    seen: set[str] = set()
    tables: set[str] = set()
    for plugin in plugins:
        if not _SLUG.fullmatch(plugin.id):
            raise PluginRegistryError(f"plugin id {plugin.id!r} is not a lowercase slug")
        if plugin.id in RESERVED_IDS:
            raise PluginRegistryError(f"plugin id {plugin.id!r} is reserved")
        if plugin.id in seen:
            raise PluginRegistryError(f"duplicate plugin id {plugin.id!r}")
        seen.add(plugin.id)
        for table in plugin.tables:
            name = getattr(table, "__tablename__", "")
            if not name.startswith(f"{plugin.id}_"):
                raise PluginRegistryError(
                    f"plugin {plugin.id!r} table {name!r} must start with '{plugin.id}_'"
                )
            if name in tables:
                raise PluginRegistryError(f"duplicate table name {name!r}")
            tables.add(name)


def validate_metadata(metadata: MetaData, plugins: list[ServerPlugin]) -> None:
    """Every table Alembic would create is core-owned or listed by the plugin its prefix names."""
    owned: dict[str, set[str]] = {}
    for plugin in plugins:
        owned.setdefault(plugin.id, set()).update(
            getattr(table, "__tablename__", "") for table in plugin.tables
        )
    for name in metadata.tables:
        if name in CORE_TABLES:
            continue
        prefix, sep, _ = name.partition("_")
        if not sep or prefix not in owned:
            raise PluginRegistryError(
                f"table {name!r} is not core-owned and has no registered plugin prefix"
            )
        if name not in owned[prefix]:
            raise PluginRegistryError(f"table {name!r} is not listed in plugin {prefix!r} tables")
