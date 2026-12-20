# Adding a server plugin

1. Copy `api/lifeboard/plugins/dummy` to `api/lifeboard/plugins/<id>`. `<id>` is a lowercase
   slug with no `_` (`^[a-z][a-z0-9]*$`) and not one of the reserved ids (`plugins`,
   `summaries`, `health`, `sync`, `auth`, `core`, `mcp`, `alembic`, `sqlite`).
2. Set `id`, `name` and `description` on the plugin class. Its router is mounted at `/api/<id>`.
   Rename the copied response models too (`DummyHello` -> `<Id>Hello`): OpenAPI schema names
   come from class names, and two models with the same name do not fail; both are silently
   renamed to module-qualified names (`lifeboard__plugins__dummy__DummyHello`), which renames
   the existing type in `web/api-client` and breaks web code that refers to it.
3. Add one line to `PLUGINS` in `api/lifeboard/core/registry.py`.
4. Generated steps:
   - If the plugin adds routes or models: `make api-client` and commit `web/api-client`.
   - If it adds tables (each `__tablename__` starts with `<id>_`):
     `make migration m="<id> tables"`, then review and commit the new file in
     `api/migrations/versions`. List each model in the plugin class's `tables` first, so the
     autogenerate sees it. It upgrades the database first, then autogenerates, against
     `DATA_DIR` (default `<repo>/data`, the same as `make migrate`).
   - Autogenerate ignores tables that exist only in the database. Create an FTS3/4/5 or rtree (or other
     virtual) table in a migration with `op.execute("CREATE VIRTUAL TABLE ...")`; it and its
     shadow tables are left alone. The same goes for a removed plugin's tables: write their
     `op.drop_table` by hand.
   - A new migration also needs, once you have reviewed the file (editing it afterwards changes
     its hash): set `SCHEMA_HEAD` in `api/lifeboard/core/db.py` to its revision (without it the app
     refuses to start and the migration and architecture tests fail), then run `make release-migrations`
     (`api/migrations/released.txt` must list every migration).
5. `make check` passes only once the regenerated `web/api-client` is committed: `make api-client-check`
   diffs git. An uncommitted `web/pnpm-lock.yaml` is caught by CI's frozen install, not by `make check`.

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

`tools` lists `McpTool`s (ADR 0014; the MCP server that serves them arrives in M5):

- The handler is `async def handler(ctx: Ctx, args: <input_model>) -> <output_model>`; both models are
  pydantic models.
- The name is `<id>.<snake_case>`, for example `library.check_owned`. The description tells the agent
  when to call it.
- Tools are read-only: `ctx.session` is the same kind of write-refusing session `summary()` gets.
- Raise `ToolInputError("...")` when the caller can fix the call; that message is shown. Any other
  exception is logged and reported without its message.

Startup refuses a tool with a bad or duplicate name, no description, a model that is not a pydantic
model, or a handler that is not `async def`.

Design note: `/api/summaries` gathers every plugin into one response, so one slow plugin
delays every tile by up to the deadline (5s). If that hurts, the options are a summary
endpoint per plugin, or streaming each result as it arrives.

The web half is in `web/plugins/README.md`.
