# 0003. Setup token for every passkey registration, and recovery

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_auth_routes.py`, `api/tests/test_cli.py`, the `web/e2e` recovery flows (`web/e2e/tests/auth.spec.ts`)
- Source: PR #2 body (design questions 1 and 2, Recovery); m2 report round 1; commits `a9595a6`, `add7d43`, `55e5568`; `api/lifeboard/cli.py`; `CLAUDE.md` at f622ae8 (Auth); decided by Tony, 2026-11-05 (the `--reset-passkeys` default).

## Context
- Life-Board is single-owner and passkey-only, so something must authorise the first passkey and every later one.
- When a session alone could add a passkey, a stolen session could add a permanent one (round 1, fixed in `a9595a6`).
- Recovery has two cases: a lost passkey, and a device that may be stolen.

## Decision
- `register/begin` and `register/finish` always require a one-time setup token from `make issue-setup-token`, even when signed in (`api/lifeboard/core/auth_routes.py`).
- Tokens are stored hashed. The TTL defaults to 15 minutes (`--ttl-minutes`) and is capped at 7 days (`MAX_TTL_MINUTES` in `api/lifeboard/cli.py`, `55e5568`).
- A plain token recovers a LOST passkey: the other passkeys keep working.
- `ARGS=--reset-passkeys` (`add7d43`) is for a STOLEN device: registering with it deletes every other passkey.
- The plain setup token stays the default; `--reset-passkeys` is used deliberately when a device may be stolen (decided by Tony, 2026-11-05).
- Any registration signs out every other session. Signing in replaces the caller's previous session.

## Rejected
- Open registration while no passkey exists: whoever reaches a fresh deploy first would own it (PR #2 body).

## Consequences
- The owner should register two passkeys (phone and laptop) on day one (PR #2 body).
- A minimal CLI to list and revoke credentials and sessions is recommended, with no UI (PR #2 design question 7); it is not built.
