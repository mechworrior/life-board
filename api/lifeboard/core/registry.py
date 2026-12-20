"""Plugin registry and startup validation."""

import inspect
import re

from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode
from sqlalchemy import MetaData

from lifeboard.core.plugin import HasEntries, HasJobs, ServerPlugin
from lifeboard.core.sync import check_sync_handlers
from lifeboard.plugins import dummy, fitness, food, github, library

PLUGINS: list[ServerPlugin] = [
    dummy.plugin,
    library.plugin,
    github.plugin,
    food.plugin,
    fitness.plugin,
]

SLUG = re.compile(r"[a-z][a-z0-9]*")
_SNAKE = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")
MAX_JOB_WAIT_S = 30 * 24 * 60 * 60.0  # Windows can't wait for 50 days or more
MAX_TOOL_NAME = 64  # Claude's tool-name limit; its pattern is ^[a-zA-Z0-9_-]{1,64}$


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
        if not SLUG.fullmatch(plugin.id):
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
        try:
            check_sync_handlers(plugin)
        except ValueError as exc:
            raise PluginRegistryError(str(exc)) from exc
        _validate_tools(plugin)
        _validate_jobs(plugin)
        if isinstance(plugin, HasEntries) and not inspect.iscoroutinefunction(plugin.entries):
            raise PluginRegistryError(f"plugin {plugin.id!r} entries must be an async def method")


def _validate_tools(plugin: ServerPlugin) -> None:
    """MCP tools follow the McpTool contract (ADR 0014)."""
    seen: set[str] = set()
    for tool in plugin.tools:
        prefix, _, rest = tool.name.partition("_")
        if prefix != plugin.id or not _SNAKE.fullmatch(rest) or len(tool.name) > MAX_TOOL_NAME:
            raise PluginRegistryError(
                f"plugin {plugin.id!r} tool name {tool.name!r} must be '{plugin.id}_<snake_case>',"
                f" at most {MAX_TOOL_NAME} characters"
            )
        if tool.name in seen:
            raise PluginRegistryError(f"duplicate tool {tool.name!r}")
        seen.add(tool.name)
        if not tool.description.strip():
            raise PluginRegistryError(f"tool {tool.name!r} needs a description")
        for field in ("input_model", "output_model"):
            model = getattr(tool, field)
            if not (inspect.isclass(model) and issubclass(model, BaseModel)):
                raise PluginRegistryError(f"tool {tool.name!r} {field} must be a pydantic model")
            mode: JsonSchemaMode = "validation" if field == "input_model" else "serialization"
            _check_schema(tool.name, field, model, mode)
        if not inspect.iscoroutinefunction(tool.handler):
            raise PluginRegistryError(f"tool {tool.name!r} handler must be an async def function")


def _validate_jobs(plugin: ServerPlugin) -> None:
    """Background jobs follow the Job contract (ADR 0019)."""
    seen: set[str] = set()
    for job in plugin.jobs if isinstance(plugin, HasJobs) else []:
        what = f"plugin {plugin.id!r} job {job.name!r}"
        if not _SNAKE.fullmatch(job.name):
            raise PluginRegistryError(f"{what} must have a snake_case name")
        if job.name in seen:
            raise PluginRegistryError(f"duplicate job {job.name!r} in plugin {plugin.id!r}")
        seen.add(job.name)
        if not inspect.iscoroutinefunction(job.run):
            raise PluginRegistryError(f"{what} run must be an async def function")
        if not 0 < job.interval <= MAX_JOB_WAIT_S:
            raise PluginRegistryError(f"{what} interval must be above 0 and at most 30 days")
        if not 0 <= job.first_delay <= MAX_JOB_WAIT_S:
            raise PluginRegistryError(f"{what} first_delay must be from 0 to 30 days")


def _check_schema(tool: str, field: str, model: type[BaseModel], mode: JsonSchemaMode) -> None:
    """The model has a JSON schema, and its root is an object (MCP requires that)."""
    try:
        schema = model.model_json_schema(mode=mode)
    except Exception as exc:
        raise PluginRegistryError(
            f"tool {tool!r} {field} has no JSON schema ({type(exc).__name__}: {exc})"
        ) from exc
    if schema.get("type") != "object":
        raise PluginRegistryError(
            f"tool {tool!r} {field} schema must have type 'object' at its root"
        )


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
