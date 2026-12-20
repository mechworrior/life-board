# Server plugins

Start with `make new-plugin id=<id>`, then follow [the authoring guide](../../../docs/plugins/authoring.md).
This page holds the rules. The web half is in `web/plugins/README.md`.

- The id is a lowercase slug with no `_` and is not reserved (`SLUG` and `RESERVED_IDS` in
  `core/registry.py`). Its router is mounted at `/api/<id>`.
- Response model names are unique across plugins (`<Id>Hello`). Two models with one name do not fail:
  OpenAPI renames both to module-qualified names, which renames the existing type in `web/api-client`
  and breaks web code that refers to it.
- Each `__tablename__` starts with `<id>_`, and each model is listed in the plugin class's `tables`, so
  `make migration` sees it. That target upgrades the database in `DATA_DIR` (default `<repo>/data`)
  first, then autogenerates.
- Autogenerate ignores tables that exist only in the database. Create a virtual table (FTS3/4/5, rtree)
  with `op.execute("CREATE VIRTUAL TABLE ...")`; it and its shadow tables are left alone. Drop a removed
  plugin's tables by hand with `op.drop_table`.
- Review a new migration first (editing it later changes its hash). Then set `SCHEMA_HEAD` in
  `api/lifeboard/core/db.py` to its revision, or the app refuses to start, and run
  `make release-migrations`.

Startup fails if an id is reserved, duplicated or not a slug, or if any table in the metadata
is not listed in the `tables` of the plugin its `<id>_` prefix names.

Request bodies under `/api` that are typed as JSON, or untyped, must be valid JSON
(`core/json_body.py`), else a 422 `Invalid JSON body` before the route runs. A route taking a
binary or other non-JSON upload must have its clients send a non-JSON `Content-Type`, e.g.
`application/octet-stream`: `fetch(url, {body: arrayBuffer})` sends none, so the body is
refused as invalid JSON.

`summary()` must be `async def`; a plain `def` is reported as `failed`. It is read-only:
`Ctx.session` is its own session on a fresh connection that refuses every write (`query_only`
plus an SQLite authorizer, so `PRAGMA query_only=OFF`, `ATTACH`, temp tables and pragma
writes are refused too); a write raises and the summary reports `failed`. The session is
rolled back and closed, and its connection closed, when the call ends. The database runs in
WAL mode, so a slow summary never blocks writers.

Each call runs on its own daemon thread with its own event loop and a copy of the request's
context vars, under a deadline (`SUMMARY_TIMEOUT_S`, 5s from when the call started). A
request that arrives while a call is running for the same range (every request without
`start`/`end` counts as the same range) waits for it and shares its result. The default
range, which is all the shell asks for, always gets a call. Other ranges share at most two
calls in flight per plugin (`MAX_CALLS_PER_PLUGIN`), each for a different range; a request for
a third waits until one of them ends, and reports `busy` if none ends within its own deadline
(`SUMMARY_TIMEOUT_S` from when the request arrived). Its call then gets the full deadline, so
such a request can take up to twice `SUMMARY_TIMEOUT_S`. After the deadline the response
reports `timeout` and the thread is abandoned, not killed; until it ends, further requests
for that range report `busy`, and it still counts against the cap.
At the deadline its running SQL statements are interrupted (a reader left open would pin the
WAL), so a query in progress then raises and the call ends as `failed`, logged as late.
Only SQLite statements can be interrupted: a summary hung in Python (a busy loop, or a
blocking call such as a network read without a timeout) keeps its read transaction open and
pins the WAL until it returns. Put a timeout on every blocking call.
Never block forever or rely on cancellation to stop you. Any exception from `summary()`, including `SystemExit` and
`CancelledError`, is reported as `failed`, and logged even if it comes after the deadline.

The returned `Summary` is validated and turned into JSON on the same thread, inside the
deadline. Anything that goes wrong there, including an exception raised by a computed field
or a property, is reported as `invalid`. `metrics` must be finite JSON: NaN/inf (float or
`Decimal`), and integers or `Decimal`s beyond ±(2^53 - 1) (which a JS number can't hold
exactly), are `invalid`. A finite `Decimal` (what `Numeric` columns and `SUM()` return) goes
out as a number: an int when it is integral, otherwise a float.
Between 2^52 and 2^53 a JS double has no fractional bits, so a non-integral value there loses its
fraction on the client.
Datetimes go out in UTC; naive ones are taken to be UTC already.

## MCP tools

`tools` lists `McpTool`s (ADR 0014). The MCP server at `/mcp` serves them (`core/mcp_server.py`):

- The handler is `async def handler(ctx: Ctx, args: <input_model>) -> <output_model>`; both models are
  pydantic models.
- The name is `<id>_<snake_case>`, at most 64 characters (Claude's clients refuse a `.`), for example `library_check_owned`. The description tells the agent
  when to call it.
- Tools are read-only: `ctx.session` is the same kind of write-refusing session `summary()` gets.
- Raise `ToolInputError("...")` when the caller can fix the call; that message is shown. Any other
  exception is logged and reported without its message.

Startup refuses a tool with a bad or duplicate name, no description, a model that is not a pydantic
model or has no JSON schema with `type: object` at its root (MCP requires it; the input schema is
built in validation mode, the output schema in serialization mode), or a handler that is not
`async def`.

A call runs like `summary()`: own thread, read-only session, the same deadline and the same result
checks. At most `MAX_TOOL_CALLS` run at once per plugin, apart from its summaries; more wait for a
slot. An argument the input model does not have is refused, unless the model sets `extra="allow"`.
Use `int` or `float` in an output model, not `Decimal`: results hold numbers, but pydantic's schema
for `Decimal` says string, and clients check results against the schema.

## Entries

Optional (ADR 0016): `async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage` on the
plugin class lets the agent page through your records with `get_entries`.

- Newest first by `(timestamp, id)`, at most `query.limit`, and only entries below `query.after`
  when it is set. `more` says whether older ones match. The core checks this and makes the cursor.
- `timestamp` is one that edits leave alone (a creation time), or paging can skip a record.
- `start` and `end` are inclusive, in UTC. `q` is never blank; search the way your page does.
- Skip deleted rows. `data` is any finite JSON: short names, plain values.
- It runs under the rules for tools above, `ToolInputError` included.

## Queued writes

Optional (ADR 0017): `sync = [SyncHandler(kind="items", input_model=..., apply=...)]` on the plugin class.
`POST /api/sync` hands it the writes a device queued while offline.

- `apply(session, id, body)` is a plain `def` that does what the `PUT` route does, under the same write lock, and
  commits. Return true when the row is now as sent (a repeat included), false when a newer one was kept.
- Refuse a write by raising `SyncRefused("...")`, whose message is shown to the user, or an `HTTPException` with a 4xx
  status. Anything else counts as a fault on our side: it is logged and the device tries again later.
- Each write gets its own session, so one failure changes nothing for the others.

Startup refuses a bad or repeated `kind`, a model that is not a pydantic model, or an `async def` handler.

## Background jobs

Optional (ADR 0019): `jobs = [Job(name="refresh", run=..., interval=600, first_delay=5)]` on the plugin class.

- `run` is an `async def` without arguments. It opens its own session with `get_engine()`.
- It runs on a thread of its own, never in a request. Runs of one job never overlap: `interval` counts in
  seconds from the end of a run.
- A run that raises is logged, and the next one still happens. Tasks a run leaves behind are cancelled when it
  ends. A run that hangs is not stopped, so put a
  timeout on every wait.
- When the app stops, the run is cancelled and gets 5 seconds to clean up. The app may also restart at any time,
  so a run must be safe to repeat.

Startup refuses a bad or repeated `name`, a `run` that is not `async def`, or an `interval` or
`first_delay` that is not from 0 to 30 days (`interval` above 0).

Design note: `/api/summaries` gathers every plugin into one response, so one slow plugin
delays every tile by up to the deadline (5s). If that hurts, the options are a summary
endpoint per plugin, or streaming each result as it arrives.
