# Adding a server plugin

1. Copy `api/lifeboard/plugins/dummy` to `api/lifeboard/plugins/<id>`. `<id>` is a lowercase
   slug with no `_` (`^[a-z][a-z0-9]*$`) and not one of the reserved ids (`plugins`,
   `summaries`, `health`).
2. Set `id`, `name` and `description` on the plugin class. Its router is mounted at `/api/<id>`.
3. Add one line to `PLUGINS` in `api/lifeboard/core/registry.py`.
4. Generated steps:
   - If the plugin adds routes or models: `make api-client` and commit `web/api-client`.
   - If it adds tables (each `__tablename__` starts with `<id>_`):
     `cd api && uv run alembic revision --autogenerate -m "<id> tables"`, then review and
     commit the migration.

Startup fails if an id is reserved, duplicated or not a slug, or if a table lacks the prefix.
The web half is in `web/plugins/README.md`.
