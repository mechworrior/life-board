# Adding a server plugin

1. Copy `api/lifeboard/plugins/dummy` to `api/lifeboard/plugins/<id>`. `<id>` is a lowercase
   slug with no `_` (`^[a-z][a-z0-9]*$`) and not one of the reserved ids (`plugins`,
   `summaries`, `health`, `sync`, `auth`, `alembic`, `sqlite`).
2. Set `id`, `name` and `description` on the plugin class. Its router is mounted at `/api/<id>`.
3. Add one line to `PLUGINS` in `api/lifeboard/core/registry.py`.
4. Generated steps:
   - If the plugin adds routes or models: `make api-client` and commit `web/api-client`.
   - If it adds tables (each `__tablename__` starts with `<id>_`):
     `make migration m="<id> tables"`, then review and commit the new file in
     `api/migrations/versions`. It upgrades the database first, then autogenerates, against
     `DATA_DIR` (default `<repo>/data`, the same as `make migrate`).

Startup fails if an id is reserved, duplicated or not a slug, or if any table in the metadata
lacks a registered `<id>_` prefix.

`summary()` gets its own `Ctx.session` (never shared with other plugins, closed afterwards). It
runs in a worker thread with its own event loop and a deadline (`SUMMARY_TIMEOUT_S`, 5s). After
the deadline the response reports `timeout` and the thread is abandoned, not killed, so never
assume you can block forever or rely on cancellation to stop you. `metrics` must be finite JSON
(NaN/inf are rejected as `invalid`).

The web half is in `web/plugins/README.md`.
