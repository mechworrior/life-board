# 0016. entries(): an optional way to read a plugin's records

- Status: accepted
- Date: 2026-12-20
- Enforced by: `_entries_result` in `api/lifeboard/core/mcp_server.py` and `validate_plugins`, tested in `api/tests/test_mcp_server.py`; Library's version in `api/tests/library/test_library_mcp.py`
- Source: `docs/ROADMAP.md` (M5 lists a `get_entries` tool but does not define it); Tony's handoff of 2026-12-20, which allows contract changes a milestone needs, with an ADR.

This changes the plugin contract (`api/lifeboard/core/plugin.py`). Tony can still reverse it on return.

## Context
- `summary()` answers "what needs me today?". An agent also asks "what did I add last week?", which needs the records themselves.
- Records differ per plugin, and some plugins may have nothing to list.

## Decision
- A plugin may add `async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage`. One without it still starts, and `get_entries` answers with a tool error for it. Startup refuses an `entries` that is not `async def`.
- An `Entry` has `id`, `title`, optional `detail`, a UTC `timestamp`, and `data`: any finite JSON the plugin chooses.
- Order is newest first by `(timestamp, id)`. `query.after` is the position of the last entry seen, and a page holds only entries below it. So rows added, edited or deleted between two pages never make one repeat or go missing.
- `timestamp` must be one that edits leave alone. Library uses `created_at`.
- The core owns the arguments and the cursor: search text, inclusive `start` and `end`, `limit` (default 20, at most 100). It refuses a page that is out of order, too long, or says there is more but holds nothing.
- It runs like a tool ([0014](0014-mcp-tool-contract.md)): read-only, with the same deadline and error rules.

## Rejected
- A required method: every plugin would need a stub, and `ServerPlugin` would grow for a feature some never use.
- A `<id>_entries` tool per plugin: the agent would learn one paging scheme per plugin.
- Offset paging: a row added between two pages repeats an entry.
- One typed record model for all plugins: books and workouts share little more than a title and a time.

## Consequences
- `data` is untyped in the output schema, so the plugin's field names are its own promise to the agent.
- A plugin whose records have no fixed time needs to store one before it can offer entries.
