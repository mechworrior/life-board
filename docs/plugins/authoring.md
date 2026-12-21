# Writing a plugin

The golden path from nothing to a merged plugin, with Library as the worked example. The rules are in the [server README](../../api/lifeboard/plugins/README.md) and the [web README](../../web/plugins/README.md); this page says what to do, in order, and where to see it done.

Library's server half is `api/lifeboard/plugins/library/`, its web half is `web/plugins/library/`. File names below are relative to those.

## 1. Scaffold

```sh
make new-plugin id=food name="Food log"    # name is optional
```

It copies the dummy template (`api/lifeboard/plugins/dummy` and `web/plugins/dummy`) on both sides, renames everything, adds the copy to both registries and updates `web/pnpm-lock.yaml`. It refuses an id that would break something before it writes anything. If a later step fails, it says what it wrote and how to undo it.

The result works at once: a route, a tile, a page and a quick action, all with example data. Replace them with your own, starting with the plugin's `description`.

The dummy folders themselves are only the template: they stay in the repo, so lint, type checks and the scaffold test cover them, but neither registry lists them and the app shows no Dummy tile. The template's web `useHello.ts` reads the route through a local type, because an unregistered plugin has no path in the generated client; `make new-plugin` writes your copy with the typed call `.GET("/api/<id>/hello")` instead, which type-checks once `make api-client` has run.

## 2. Tables

Put the tables and the API models in `models.py` (Library: `LibraryItem`, `LibraryItemIn`, `LibraryItemOut`). Split `routes.py` and `summary.py` out of `__init__.py` when it grows; `LibraryPlugin` in `__init__.py` only ties them together.

- Every `__tablename__` starts with `<id>_`, and every table is listed in the plugin's `tables`.
- Prefix model names with the plugin's name too. Two models with one name get renamed in the generated client.
- Annotate time columns with plain `datetime`, as `api/lifeboard/core/auth_models.py` does. SQLModel then stores them as its own `UTCDateTime`, which refuses naive values, and the generated migration runs as written. Do not copy Library's `sa_column=Column(UTCDateTime)`: the generated migration names `lifeboard.plugins.library.models.UTCDateTime()` without importing it, so it crashes, and a plugin may not import Library anyway.
- Bound your inputs to what SQLite can hold: use `UtcDatetime` and `SqliteInt` from `api/lifeboard/core/writes.py` in the `PUT` bodies and query parameters.
- Do not add foreign keys between synced rows: they may arrive in any order (`LibraryItemCollection`).

Then migrate:

1. `make migration m="<id> tables"`, and review the new file in `api/migrations/versions/`.
2. Write virtual tables (FTS5) by hand. See `library_items_fts` in `20261103_1bf00b6d6409_library.py`.
3. Set `SCHEMA_HEAD` in `api/lifeboard/core/db.py` to the new revision.
4. `make release-migrations` adds the line to `api/migrations/released.txt`. Once that line is on main, the migration never changes again ([ADR 0008](../adr/0008-released-migrations-are-immutable.md)).

## 3. Writes that are safe to send twice

The phone may send a write again after losing the answer, and two devices may edit one row. `put_item` in `routes.py` handles both:

- **The client makes the id.** It is a UUID (`crypto.randomUUID()`), so a repeated create hits the same row. There is no `POST`; create and edit are one `PUT /items/{item_id}`.
- **Last write wins.** `_upsert_item` returns the stored row unchanged when the body's `updated_at` is not newer. The client compares the answer with what it sent (`editRow`, section 7).
- **`updated_at` is the client's clock, `received_at` the server's.** Filter "changed since" by `received_at` (`list_items`), or a late offline write is missed.
- **Deletes are soft.** A delete is a `PUT` with `deleted_at` set. The row stays as a tombstone, so an older copy from another device cannot bring it back. Every list, summary and tool filters `deleted_at`.
- **Use `put_row`** (`api/lifeboard/core/writes.py`) when nothing else has to happen in the write, as Food and Fitness do: it does the whole upsert, lock included, for a body that extends `RowBody`.
- **Read and write under one lock.** Wrap the whole read-then-write in `write_transaction` (`api/lifeboard/core/writes.py`). It runs `BEGIN IMMEDIATE`, so nobody can write between your read and your write. Never `await` inside it.

## 4. summary()

`summary.py` feeds the tile, the badge, the attention list and the agent.

- Return data, never HTML or UI text. Numbers must be finite.
- It is read-only and has 5 seconds. Read your own tables; never call the network here.
- Use the `range` you are given, not the current time. Ignore deleted rows.
- An `AttentionItem` id is stable and unique, for example `library-lent-<item id>`. Use `action="quick"` with a `quick_action` id to open a sheet.

The server README has the full rules (deadline, `busy`, number limits).

## 5. Outside HTTP

`ndl.py` is the example.

- Give every client a timeout (`new_http_client`). Pass it in as a FastAPI dependency (`get_ndl_client`), so tests can replace it.
- Hold no transaction across the call. `lookup` rolls back, fetches, then writes in `write_transaction`.
- A failed call is an answer, not a 500: `lookup` returns `unavailable`. Saving never waits for it; `retry_job.py` fills the gaps later.
- Keep "the service does not have it" apart from "no usable answer". Only a complete search result without the book is `not_found`, and ends the retries; a timeout, an error or an unreadable page is `unavailable` and is tried again.
- Work on a timer is a `Job` in the plugin's `jobs` ([ADR 0019](../adr/0019-background-jobs.md)). It runs on its own thread, so it never holds up a request. Library retries its lookups once a day this way.
- Cache the raw response, so a better parser can read it again.
- **Tests never touch the network.** Record real responses in a `fixtures` folder next to the plugin's tests and serve them with `httpx.MockTransport` (`make_ndl_client` in `api/tests/library/conftest.py`). A guard in `api/tests/conftest.py` refuses any other connection.

A plugin that shows data from a service keeps a copy. The GitHub plugin is the example (`api/lifeboard/plugins/github/`):

- A job fills the plugin's tables (`refresh.py`). Routes, `summary()` and `entries()` read only those.
- When a refresh fails, the last good data stays. Store why it failed and when the data is from, and show both.
- Treat the answer as untrusted: check it with pydantic models, cap its size, and build links yourself (`client.py`).
- Obey rate limits: after a 429, ask nothing until the time the service gives.
- A missing or refused key is a state the page explains, not an error. A refused one is also an attention item until a refresh works; a missing key or a passing network problem is not. Never log the key, and never log an HTTP library's message about a bad header: it can quote the key.
- Use a fake clock in job tests (`api/tests/test_jobs.py`), never a sleep.

Ask Tony before adding a dependency or a service that needs a key.

## 6. MCP tools

`check_owned_tool` and `series_status_tool` in `matching.py` are the examples; `__init__.py` declares them. The rules are in the server README and [ADR 0014](../adr/0014-mcp-tool-contract.md).

- Share the logic with the HTTP route (`check_owned_for_session`), so a tool and its route use one matching. They can still differ: the route looks up an unknown ISBN at NDL and a read-only tool cannot, so a tool may answer `not_found` where the route finds the book.
- Tools only read. Raise `ToolInputError` for a mistake the agent can fix, such as an invalid ISBN.
- Refuse what the route refuses. A call with nothing to search for (`check_owned_tool`) or an empty `series` (`series_status_tool`) raises `ToolInputError` with the route's message. An empty answer would read as "you own nothing". For the same reason `series_status_tool` refuses a series no book is in, where the route answers with empty lists.
- Set `model_config = ConfigDict(extra="forbid")` on the args model, so a misspelled field fails instead of being dropped and the call running without it.
- Write the description for the agent: what it answers, not how.

To let the agent read the records themselves, add `entries()` to the plugin class. Library's is in `entries.py`: not deleted, newest first by `created_at`, one page at a time by `(created_at, id)`, with the search the page uses. The rules are in the server README and [ADR 0016](../adr/0016-entries-contract.md). A plugin that searches its rows in Python needs only `entries_page` (`api/lifeboard/core/entries.py`), as Food and Fitness show. A plugin without `entries()` still works; the agent is told it has no entries.

## 7. Web

`web/plugins/<id>/src/index.ts` declares everything the shell shows.

- **Tile** gets the `summary`. Metrics are untyped JSON, so check them before use (`recentLabel` in `Tile.tsx`).
- **Page** is the desktop page. **MobilePage** is the phone one; without it the phone shows `Page`.
- **Quick actions** open a lazy `Sheet` from the phone's home screen, or from an attention item. The shell draws the frame and the title and refetches the summaries after a save; you draw the form.
- **The phone tab bar** is fixed at the bottom at `z-40`, and the layout pads normal pages for it. A full-screen overlay needs `z-50` and bottom padding with `env(safe-area-inset-bottom)`, or the bar covers its buttons. See the `fixed inset-0` block in `MobilePage.tsx`.
- **Data** goes through `@lifeboard/api-client` and TanStack Query, with query keys that start with the plugin id (`api.ts`). To use TanStack Query, add it to `package.json` at Library's version and run `pnpm install` in `web/`.
- Describe each kind of row once, as a `RowKind` (`ITEMS` in `items.ts`). The shared functions in `web/api-client/src/rows.ts` then do the rest: `editRow` re-reads a row and changes only the edited fields, `readRow` gets its current version. Both know about rows that still wait in the queue.
- Give a save a timeout (`editRow` has one) and `networkMode: "always"` (`useEditItem` in `api.ts`), so it fails at once when offline instead of hanging, or queue it (next section).

Run `make api-client` after every change to a route or model. Add short type names to `web/api-client/src/index.ts` if you use them often.

### Offline (optional)

See [ADR 0017](../adr/0017-offline-queue-and-sync-contract.md). Writes that follow section 3 can be queued with little work:

1. Server: declare a `SyncHandler` per kind of row (`SYNC` in `routes.py`). Its `apply` calls the function the `PUT` route calls.
2. Web: save through `sendOrQueue` (`useSaveItem` in `api.ts`) and tell the user which it was: saved, or saved on this device.
   - After a save or an edit that reached the server, call `refreshCopy(<your pull>)` and don't await it. The shell pulls only after a sync and when the app wakes up, so without it the copy lacks what was just saved.
3. Show waiting rows in your lists with `withUnsent` (`rows.ts`), and filter its result: it also returns deleted rows and rows outside the list you asked for. Edit and delete with `editRow`. It changes a waiting row in the queue, with the time ADR 0017 asks for. Any other row needs a connection; say so when it fails.
4. Set `worksOffline` on the quick actions this covers, and `offlineWrites: true` when it covers every write.

To answer questions offline, keep a copy: a route that pages through changes by `received_at`, tombstones included (`list_changes`), and a `pullOffline` that stores them (`pullItems`). An answer from the copy says so and how old it is, and never claims more than the copy knows.

## 8. Tests

| What | Library's example |
|---|---|
| Registered, protected, summary served | `api/tests/library/test_library_app.py` |
| Migration matches the models | `api/tests/library/test_library_migration.py` |
| Routes: repeat, older write, delete | `api/tests/library/test_library_routes.py` |
| Two writers at once | `api/tests/library/test_library_concurrency.py` |
| `summary()` with a fixed range | `api/tests/library/test_library_summary.py` |
| Outside HTTP from fixtures, and when it fails | `api/tests/library/test_library_ndl.py` |
| A job's times and failures | `api/tests/library/test_library_retry_job.py` |
| A refresh from a fake service, and every way it fails | `api/tests/github/test_github_refresh.py` |
| Tools, including bad input | `api/tests/library/test_library_matching.py` |
| Tools and entries as an agent calls them | `api/tests/library/test_library_mcp.py` |
| Pages and sheets with a fake API | `web/plugins/library/src/library.test.tsx` |
| Queued writes: repeat, mixed results, refusals | `api/tests/library/test_library_sync.py` |
| Queue and offline copy in the browser | `web/plugins/library/src/offline.test.tsx`; for a simpler plugin `web/shell/src/offline/rows.test.ts` |
| The main flow on phone and desktop | `web/e2e/tests/library.spec.ts` |

The scaffold has no web tests. To add them, copy `vitest.config.ts`, the `test` script and the test dependencies from Library, and set `types` and `include` in `tsconfig.json` as Library does (`types` names the vitest and jest-dom globals, `include` adds `vitest.config.ts`), then run `pnpm install` in `web/`. `api/tests/test_no_5xx.py` fuzzes your routes without any work from you.

## Plugin definition of done

On top of the [definition of done](../WORKFLOW.md) for every PR:

- [ ] No example data is left: description, route, metrics, attention items, quick action, icon.
- [ ] Every write is a `PUT` with a client-made UUID, last write wins, inside `write_transaction`. Tests cover a repeat, an older write and two writers.
- [ ] Deletes are soft, and every list, summary and tool skips deleted rows.
- [ ] Migration reviewed, `SCHEMA_HEAD` set, `released.txt` line added. One Alembic head.
- [ ] `summary()` reads only its own tables, and its attention ids are stable.
- [ ] Outside calls have timeouts, fail softly and are tested from recorded fixtures.
- [ ] Tools are typed, read-only and have descriptions an agent can act on.
- [ ] The page works on a phone: nothing under the tab bar, and offline it works or says what needs a connection.
- [ ] `make api-client` run; `web/api-client` and `web/pnpm-lock.yaml` committed.
- [ ] `make check` passes on the committed tree.
