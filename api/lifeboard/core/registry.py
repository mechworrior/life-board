"""Plugin registry and startup validation."""

import re

from lifeboard.core.plugin import ServerPlugin
from lifeboard.plugins import dummy

PLUGINS: list[ServerPlugin] = [
    dummy.plugin,
]

_SLUG = re.compile(r"^[a-z][a-z0-9]*$")


# Ids the core owns under /api.
RESERVED_IDS = {"plugins", "summaries", "health", "auth", "core", "mcp"}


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
