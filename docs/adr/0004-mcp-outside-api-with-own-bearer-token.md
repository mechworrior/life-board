# 0004. /mcp lives outside /api behind its own bearer token

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_mcp_auth.py`
- Source: PR #2 body, design question 6; m2 report; commits `182beb1`, `7d4f9d7`, `57d2472`; `CLAUDE.md` at f622ae8 (Auth).

## Context
- `AuthMiddleware` (`api/lifeboard/core/auth.py`) is default-deny for every path under `/api` and needs a session cookie unless the path is in `PUBLIC_API_PATHS`.
- An AI agent calls MCP with a bearer token and has no cookie (PR #2 design question 6).

## Decision
- The MCP endpoint is mounted at `/mcp`, not `/api/mcp`. The id `mcp` is reserved for plugins.
- It is protected by `require_mcp_token` (`api/lifeboard/core/mcp_auth.py`, `182beb1`): exactly `Bearer <token>` against `MCP_TOKEN`, constant-time compare, padding rejected (`7d4f9d7`).
- It never accepts the session cookie; `/api` never accepts the bearer token.
- Nothing is mounted at `/mcp` yet; MCP arrives in M5.

## Rejected
- `/api/mcp`: `AuthMiddleware` would answer 401 to bearer-only calls before any dependency ran.

## Consequences
- M5 should add tests that `/mcp` refuses the cookie and `/api` refuses the bearer token (m2 report); `test_mcp_auth.py` covers only the token check today.
- `MCP_TOKEN` and `SESSION_SECRET` must not contain or resemble each other (see 0007).
