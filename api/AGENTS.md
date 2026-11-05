# Backend rules (api/)

Python 3.12+, FastAPI, SQLModel on SQLite, Alembic, pytest, ruff. Root rules: `../AGENTS.md`.

## Auth

- Default-deny: `AuthMiddleware` (`lifeboard/core/auth.py`) checks the routing path (root_path stripped)
  before routing. Everything under `/api`, `/docs`, `/redoc`, `/openapi.json` needs a session cookie
  unless the path is exactly in `PUBLIC_API_PATHS`. New routes, mounts and websockets are protected for free.
- Anonymous requests to protected `/api` paths get 401 (never 404/405/422) before the body is read.
  `is_api` (`core/api_http.py`) also counts `/API/...` and `//api/...`.
- POST/PUT/PATCH/DELETE under `/api` need header `X-Lifeboard-CSRF: 1`. Websockets under `/api` need
  `Origin` equal to the site origin (from `PUBLIC_URL`).
- Every app response forbids framing (`core/framing.py`); WebAuthn ceremonies with `crossOrigin: true` are rejected.
- Passkeys only. Every registration needs a one-time setup token (`make issue-setup-token`), even when
  signed in. A plain token recovers a lost passkey; `ARGS=--reset-passkeys` also deletes all others
  (use when a device may be stolen). Signing in replaces the caller's previous session; registering signs out all others (ADR 0003).
- Flow ids are signed and stateless (ADR 0002); passkey format limits are in ADR 0010.
- Auth request bodies are checked (base64url tokens, flow and credential ids; no lone surrogates) before
  any hashing or DB lookup; failures are 422.
- MCP uses its own bearer token (`MCP_TOKEN`, `core/mcp_auth.py`) and never accepts the cookie; `/mcp` sits outside `/api` (ADR 0004).

## Request bodies

- `JsonBodyMiddleware` (`core/json_body.py`) covers every `/api` route: JSON or untyped bodies must be
  UTF-8 JSON, finite numbers, no lone surrogates, at most 64 nesting levels (else 422 `Invalid JSON body`)
  and at most 1 MiB (413). Over 16 KiB is checked in the threadpool.
- Without a valid session (public auth paths only) any body is capped at 16 KiB (`ANON_MAX_BODY`, 413).
- A binary upload route needs clients to send a non-JSON `Content-Type` (`application/octet-stream`).
- The 422 handler (`main.validation_error`) never echoes the input. `tests/test_no_5xx.py` fuzzes every route (ADR 0011).

## Config

Env vars only, documented in `../.env.example`; no cloud SDKs. `SESSION_SECRET` and `MCP_TOKEN` are required;
the validation is a typo guard, not a guarantee (ADR 0007). Don't extend it.

## Migrations

- `make migration m="<id> tables"` upgrades, then autogenerates into `migrations/versions`. Review the file.
- Autogenerate ignores tables that exist only in the database (virtual tables, removed plugins): write
  `op.execute("CREATE VIRTUAL TABLE ...")` and `op.drop_table` by hand.
- When a migration ships on main, append its line to `migrations/released.txt`; never edit a released file (ADR 0008).

## Tests

- No network: `tests/conftest.py` autouse fixture refuses non-loopback sockets. Use recorded fixtures.
- `data_dir` (autouse) gives each test a temp `DATA_DIR` and test secrets; `tables` creates the schema.
- `test_architecture.py` and `test_plugin_isolation.py` enforce plugin rules; fix the code, not the test.
- Show a new test failing before the fix.

## API types

Every response uses a Pydantic response model so it reaches the generated client (checked by `test_architecture.py`).
After changing any model or route: `make api-client` and commit `web/api-client`.
