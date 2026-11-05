# Life-Board

Personal dashboard that hosts small apps as plugins (Library, GitHub, Food, Fitness, later Email),
shows their notifications, and exposes their data to an AI agent over MCP.

Read `docs/ROADMAP.md` before starting milestone work; the plan doc wins if they disagree.

## Stack

- **Backend** (`api/`): Python 3.12+, FastAPI, uv project, SQLite via SQLModel, Alembic, pytest, ruff.
- **Frontend** (`web/`): TypeScript 6.0 (7.x breaks openapi-typescript 7.13, which calls the TS API), Vite + React SPA, TanStack Router (file-based) + TanStack Query,
  Tailwind v4 + shadcn/ui, lucide-react (icons), Vitest, Biome (lint/format), pnpm 12 workspace.
- **API types:** Pydantic models are the single source of truth. FastAPI's OpenAPI schema is exported
  to `web/api-client/openapi.json`, and openapi-typescript generates `web/api-client/src/schema.d.ts`.
  Never edit those two files by hand; run `make api-client`. CI fails when they are stale.
- **Packaging:** Docker Compose (`deploy/docker/`): `app` (uvicorn serves the API and the built SPA) and
  `caddy` (HTTPS: local CA for `localhost`, Let's Encrypt for a real domain). Images build for amd64 + arm64.
- **Config:** env vars only, all documented in `.env.example`. No cloud SDKs in app code.
  `SESSION_SECRET` and `MCP_TOKEN` are required (32 to 1024 printable ASCII chars, surrounding
  whitespace stripped, neither containing the other ignoring case); startup refuses otherwise.
  Each needs at least 16 distinct chars (8 if only digits, or hex in one case),
  at least 39 chars if digits only, and must not be one block repeated (`abcdabcd...`).
  This is a typo guard, not a guarantee: structured low-entropy values can still pass.
  Not checked: keyboard walks, dictionary words and passphrases (the operator's job); a base32
  value is refused about 1 time in 350 (too few distinct chars).
  Also refused as too similar: shared prefix+suffix or block over half (reversals not caught).
  Generate with `secrets.token_urlsafe(32)` or `openssl rand -hex 32`.
  `make dev` and `make up` generate throwaway values when they are unset.
- Ask the user before adding dependencies beyond this stack or changing the plugin contract.

## Layout

```
web/                  pnpm workspace
  shell/              Vite app: layout, home screens, routing, auth UI, offline queue; plugin.ts contract
  api-client/         generated from OpenAPI (never edited by hand)
  plugins/            one folder per plugin (Tile, Page, MobilePage, quick actions)
  e2e/                Playwright end-to-end tests (`make e2e`); builds the SPA into each run's temp DATA_DIR
api/                  uv project
  lifeboard/main.py   FastAPI app
  lifeboard/core/     settings, db session, auth, sync, plugin contract + registry
  lifeboard/plugins/  one package per plugin (router, tables, summary(), tools)
  migrations/         Alembic (SQLite file in $DATA_DIR)
  tests/
deploy/docker/        Dockerfile, compose.yml, Caddyfile
```

## Plugin contract

Server side: `api/lifeboard/core/plugin.py` (`ServerPlugin`, `Summary`, `AttentionItem`).
Web side: `web/shell/src/plugin.ts` (`WebPlugin`).

- Plugin id = route prefix (`/api/<id>`) = table prefix (`<id>_`). Ids are unique; startup fails on a
  duplicate id or an unprefixed table.
- Adding a plugin = one folder + one registry line on each side
  (`api/lifeboard/core/registry.py`, `web/shell/src/registry.ts`).
- The server owns plugin metadata: `ServerPlugin.name` and `description` are served by
  `GET /api/plugins`. `WebPlugin` has no name; the shell joins both registries by id and skips
  (with a console warning) a plugin missing on either side.
- Icons are lucide components (`LucideIcon`), not strings.
- A `QuickAction` opens its lazy `Sheet`: from the quick actions row on phone, and from an
  attention item with `action == "quick"` (matched via `quick_action`) on desktop.
  `worksOffline` is stored for the M4 offline queue.
- Web plugin packages depend on `@lifeboard/api-client`, never on `@lifeboard/shell`.
- `summary()` returns structured data, never HTML or UI strings.
- Plugins never import each other. Shared code lives in `web/shell` and `api/lifeboard/core`.
- Notifications come only from `Summary.attention`.

## Auth

- Default-deny: `AuthMiddleware` (`api/lifeboard/core/auth.py`) checks the routing path
  (root_path stripped) before routing, so every route type under `/api` (and `/docs`, `/redoc`,
  `/openapi.json`) needs a session cookie unless the path is exactly in `PUBLIC_API_PATHS`.
  New routes, mounts and websockets are protected automatically.
- `AuthMiddleware` wraps `JsonBodyMiddleware`, `ApiHttpMiddleware` and routing (only the
  header-only `FramingMiddleware` is outside it), so anonymous requests to protected `/api` paths
  get 401 (never 404/405/422) before their body is read. Auth and `ApiHttpMiddleware` use
  `is_api` (`core/api_http.py`), which also counts `/API/...` and `//api/...` as API.
- Unsafe methods (POST/PUT/PATCH/DELETE) under `/api` also need the header `X-Lifeboard-CSRF: 1`.
  Websockets under `/api` also need `Origin` equal to the site origin (from `PUBLIC_URL`).
- Every app response (not Starlette's bare 500 error page) forbids framing (`X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`,
  `core/framing.py`); WebAuthn ceremonies with `crossOrigin: true` are rejected.
- Passkeys (WebAuthn) only. Every passkey registration needs a one-time setup token from
  `make issue-setup-token`, even when signed in (first passkey, another device, or recovery).
  Signing in replaces the caller's previous session; registering a passkey also signs out
  every other session (recovery).
- A plain setup token recovers a LOST passkey: the other passkeys keep working. If a device or
  passkey may be STOLEN, use `make issue-setup-token ARGS=--reset-passkeys`: registering with
  that token also deletes every other passkey.
- Auth request bodies are checked before any hashing or DB lookup: tokens, flow ids and credential
  ids must be base64url, and no string may hold a lone surrogate. A body that fails gets 422.
- Every `/api` route (same `is_api` routing-path check) gets `JsonBodyMiddleware`
  (`core/json_body.py`): a body typed as JSON, or untyped, must be UTF-8 JSON with finite
  numbers, no lone surrogate and at most 64 levels of nesting (else a fixed 422
  `Invalid JSON body`), and at most 1 MiB (else 413); bodies over 64 KiB are checked in the
  threadpool. Non-API paths (SPA, docs) take no body and pass through unread. A request without
  a valid session (so only a public auth path) has any body capped at 64 KiB (`ANON_MAX_BODY`,
  413) by `AuthMiddleware`. The 422 handler (`main.validation_error`) never echoes the input.
  `tests/test_no_5xx.py` fuzzes every route.
- MCP uses its own bearer token (`MCP_TOKEN`, `core/mcp_auth.py`); it never accepts the cookie.

## Commands

```
# per-side: test-api test-web lint-api lint-web; override tools with UV=... PNPM=...
make install      # api (uv sync) + web (pnpm install)
make dev          # API on :8000 (reload) + Vite on :5173 (proxies /api); open http://localhost:5173
                  # (PUBLIC_URL defaults to that origin, which passkeys are bound to)
make test         # pytest + pnpm test (unit tests only)
make e2e          # Playwright (Chromium) auth flows against a fresh server on :8300 and a temp DB;
                  # passkeys come from a Chromium virtual authenticator (context.credentials)
make lint         # ruff check/format --check, biome, tsc
make api-client   # regenerate web/api-client from the OpenAPI schema
make api-client-check  # fail if web/api-client is stale
make migrate      # alembic upgrade head against $DATA_DIR/lifeboard.db
make issue-setup-token  # one-time passkey setup/recovery token; ARGS=--reset-passkeys if one may be stolen
                        # (docker: compose exec app python -m lifeboard.cli issue-setup-token [--reset-passkeys])
make build        # build the SPA to web/shell/dist
make up           # docker compose up --build (https://localhost); make down / make logs
```

## Working rules

- Small, testable steps; commit after each working step.
- Every API response uses a Pydantic response model so it appears in the generated client.
- After changing any API model or route, run `make api-client` and commit the result.
