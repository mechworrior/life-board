# Life-Board

Personal dashboard that hosts small apps as plugins (Ani Colle, the books, figures and goods app whose plugin id is `library`; GitHub, Food, Fitness, later Email),
shows their notifications, and exposes their data to an AI agent over MCP. Single user (Tony).
Rules below exist because something went wrong once; each comment names the failure.

## Commands

Run `make check` FIRST and before every push; report its real output, not a summary.
<!-- failure: tests-only checks declared false success; the gate was folklore until `make check` (audit gap 5; the audit is not kept in the repo) -->

```
make check        # definition of done: lint, test, api-client-check, build, e2e (CI runs the same)
make install      # api (uv sync) + web (pnpm install)
make dev          # API :8000 + Vite :5173; open http://localhost:5173 (passkeys bind to that origin)
make test         # pytest + pnpm test (unit only)
make test-api     # pytest only
make test-web     # pnpm test only
make lint         # ruff, biome, tsc
make lint-api     # ruff only
make lint-web     # biome + tsc only
make e2e          # Playwright (Chromium) on :8300 against a temp DATA_DIR
make api-client   # regenerate web/api-client from the OpenAPI schema
make new-plugin id=<id>          # scaffold a plugin on both sides; name="<Name>" is optional
make migrate      # alembic upgrade head against $DATA_DIR/lifeboard.db
make migration m="<id> tables"   # autogenerate a revision
make issue-setup-token           # one-time passkey token; ARGS=--reset-passkeys if a device may be stolen
make build        # build the SPA to web/shell/dist
```

Small, testable steps; commit after each working step.
<!-- source: the former root CLAUDE.md working rules -->

In Docker the setup token comes from a `docker compose ... exec app` command (README, "Running in Docker"). It is Tony's (owner-only) command; agents never run it.

Windows: use Git Bash and `UV="python -m uv"` (e.g. `make test UV="python -m uv"`); see `docs/OPERATIONS.md`.
<!-- failure: cmd.exe/PowerShell break the recipes; an old `uv` on PATH rejects the lockfile (commit 9690daf) -->

## Layout

```
api/lifeboard/main.py      FastAPI app
api/lifeboard/core/        settings, db, auth, json_body, writes, days, entries, plugin (contract), registry, mcp_server (/mcp), ...
api/lifeboard/plugins/     one package per plugin (router, tables, summary(), tools)
api/migrations/            Alembic; released.txt lists every migration
api/tests/                 pytest, incl. test_architecture.py
web/shell/                 Vite + React app, plugin.ts contract, registry.ts
web/plugins/<id>/          one folder per plugin
web/api-client/            generated API client (never hand-edited), plus offline.ts (queue, copies), rows.ts (edits), answers.ts, days.ts, goals.ts, ui.tsx and row-form.tsx
web/e2e/                   Playwright
deploy/docker/             Dockerfile, compose.yml, Caddyfile, backup.Dockerfile (opt-in `backup` service, ADR 0020)
docs/                      ROADMAP, OPERATIONS, WORKFLOW, plugins/, adr/
scripts/                   new_plugin.py (scaffold), live_guard.py (live-stack guard), backup.py (snapshots, restore)
.claude/                   settings.json (deny rules, hooks), agents/, skills/
```

Area rules: `api/AGENTS.md` and `web/AGENTS.md`. Claude Code loads them through `api/CLAUDE.md` and
`web/CLAUDE.md` (each imports its AGENTS.md) when working in that directory; other agents read them directly.

## Plugin contract

- Plugin id = route prefix `/api/<id>` = table prefix `<id>_` = folder name = web package suffix.
- The server owns `name` and `description` (`GET /api/plugins`); the web side owns icon and UI.
- `summary()` returns structured data, never HTML, and is read-only.
- Notifications come only from `Summary.attention`.
- MCP tools (`McpTool`) are read-only, typed and named `<id>_<snake_case>`; only a `ToolInputError` message reaches the caller (ADR 0014).
- Optional `entries()` gives the agent the plugin's own records, newest first, through `get_entries` (ADR 0016).
- Optional `sync` handlers apply queued writes sent to `POST /api/sync`, through the same function as the `PUT` route (ADR 0017).
- Optional `jobs` run in the background on a timer, each on its own thread, never in a request (ADR 0019).
- Contract files `api/lifeboard/core/plugin.py` and `web/shell/src/plugin.ts` change only with Tony's approval.
<!-- source: Tony's standing rule (docs/ROADMAP.md escalation) -->

Isolation, registration and response-model rules are enforced by `api/tests/test_architecture.py`,
`web/shell/src/architecture.test.ts` and Biome. Read the failing test, don't work around it.

## Adding a plugin

Guide and plugin definition of done: `docs/plugins/authoring.md` (Library is the example). Rules: `api/lifeboard/plugins/README.md` and `web/plugins/README.md`.

1. `make new-plugin id=<id> name="<Name>"` copies the dummy template (`api/lifeboard/plugins/dummy`, `web/plugins/dummy`; linted and type-checked but not registered) on both sides, renames the copy, registers it and updates `web/pnpm-lock.yaml`. Commit the lockfile with the plugin.
<!-- failure: hand copies kept dummy ids; CI's --frozen-lockfile failed with ERR_PNPM_PACKAGE_MANAGER_NO_IMPORTER -->
2. Replace the example route, summary and UI. Model names stay unique across plugins (`<Id>Hello`).
<!-- failure: same-named models are silently renamed to module-qualified names in OpenAPI, renaming types in web/api-client -->
3. Tables: list each model in the plugin class `tables`, then `make migration m="<id> tables"`; write virtual (FTS5) tables and drops by hand.
<!-- failure: autogenerate dropped FTS tables and their shadow tables (commits cf6389c, 5745d5f) -->
4. With a new migration, after reviewing it: set `SCHEMA_HEAD` in `api/lifeboard/core/db.py` to its revision, then `make release-migrations`. If you change it after that and its line is not on main yet, delete the line and run the target again.
<!-- failure: without the bump the app refuses to start and the migration and architecture tests fail; released.txt must list every migration -->
5. `make api-client`, commit, then `make check`. It passes only once the regenerated `web/api-client` is committed (`make api-client-check`
   diffs git). An uncommitted `web/pnpm-lock.yaml` is caught by CI's frozen install, not by `make check`.

## Safety

- Agents never run `make up`, `make down`, `make logs`, `make pin-live` or `docker compose`, under any project name: project `lifeboard` holds live data, and another name would start a real, unguarded stack on ports 80/443. The one exception is a stubbed guard test that passes all three stub arguments (`COMPOSE`, `LIVE_PIN`, `LIVE_LABELS_FROM`; command in `docs/WORKFLOW.md`). `COMPOSE_PROJECT_NAME`, `CONFIRM_LIVE` and `pin-live` are Tony's tools only; never touch `~/.config/lifeboard/live-dir`. The guard `scripts/live_guard.py` (any shell) fails closed: `make up/down/logs` for project `lifeboard` run only from the directory pinned in that file, only if no container label names another directory, and only if docker is reachable (no pin: refused). `make pin-live CONFIRM_LIVE=1` is the only writer of the pin; with the stack down `CONFIRM_LIVE=1` is the gate, so Tony pins only from the live checkout. `.claude/settings.json` asks before `docker compose` (ADR 0009).
<!-- failure: 2026-11-05 a reviewer's `make up` from a scratch copy replaced the live stack -->
- Plugins are trusted first-party code. Calibrate severity to that (ADR 0005); don't harden against hostile plugins.
<!-- failure: PR #1 review rounds 3-5 chased hostile-plugin "blockers" -->
- Released migrations are immutable. Fix with a new revision; `api/migrations/released.txt` lists every migration and CI allows only added lines (ADR 0008).
<!-- failure: in-place edits to released migration 70171a5ce8cc broke dev databases (commit 4ad436e) -->
- Never leave two Alembic heads on main. CI's `migrations` job merges main and fails on two. To join them on the later branch:
  - If that branch's migration ran on any database you keep: `uv run alembic merge heads -m "<why>"` in `api/`. Re-pointing would silently skip main's migration on that database.
  - Otherwise: point its `down_revision` at main's head, delete its own line from `released.txt`, and recreate dev databases that ran it.
  - Either way, then bump `SCHEMA_HEAD` and run `make release-migrations`.
<!-- failure: M2/M3 both branched off 25fe0203a888 (repo audit, live hazard) -->
- Ask Tony before adding a dependency beyond the stack, changing the plugin contract, or touching secrets, auth or hosting.
<!-- source: Tony's standing rule (docs/ROADMAP.md escalation) -->
- Never hand-edit `web/api-client/openapi.json` or `web/api-client/src/schema.d.ts`; run `make api-client`. A hook blocks edits and CI fails when stale.
<!-- source: CLAUDE.md "API types" rule; the generated files are overwritten by `make api-client` -->
- Fix the class, not the input: when reviews keep finding new bad inputs of one kind, fix it structurally and add the case to a regression corpus (`api/tests/test_no_5xx.py`, ADR 0011). Hardening stop rule: ADR 0012 (accepted).
<!-- failure: secret validation took ~8 fix commits and PUBLIC_URL ~7, with no stopping rule -->

## Docs map

- `README.md`: what it is and how to run it (human entry point).
- `api/AGENTS.md`, `web/AGENTS.md`: area rules; Claude Code loads them via `api/CLAUDE.md` / `web/CLAUDE.md` when working in that directory.
- `docs/ROADMAP.md`: milestones and status. Mirrors Tony's plan; agents can't read the plan, so a doubt goes to Tony.
- `docs/OPERATIONS.md`: database files, backups, Windows notes, live-stack guard, connecting an MCP client.
- `docs/WORKFLOW.md`: definition of done, review loop, session report.
- `docs/plugins/authoring.md`: how to write a plugin, and the plugin definition of done.
- `docs/adr/README.md`: decision index (ADRs 0001 onward).
- `docs/research/agent-first/`: research snapshot (ADR 0013).
- `.env.example`: every env var.
- `.claude/agents/reviewer.md`: read-only adversarial reviewer brief.

ADR status: accepted is binding; proposed is not yet binding (needs Tony); superseded is history.
Add a rule here only after an observed failure, and name it in a `failure` comment.
