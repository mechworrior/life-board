# 0002. Stateless signed WebAuthn flow ids

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_auth_routes.py`, `api/tests/test_auth_real_flow.py`
- Source: PR #2 body (design notes, round 2 headline); m2 report round 2 (not in the repo); commits `bb3eb01`, `a9b97a6`; `api/lifeboard/core/auth_routes.py`.

## Context
- The first design stored one challenge row per `begin` call, with a cap on live rows (`a9b97a6`).
- Review round 2 found a blocker: an anonymous flood of `begin` calls evicted the owner's in-flight challenge, so login became unusable (PR #2).

## Decision
- `begin` writes nothing. The flow id is base64url `{kind, challenge, exp}` plus an HMAC-SHA256 (`_new_flow` in `api/lifeboard/core/auth_routes.py`, commit `bb3eb01`).
- The MAC key is derived from `SESSION_SECRET` with the domain label `lifeboard-flow-v1`, so it never equals the session-signing key.
- `finish` checks signature, kind and expiry, then inserts `sha256(flow_id)` into `core_used_flow` (unique; a conflict is 401). Single use is recorded only on a successful finish.
- The `core_auth_challenge` table and its cap are gone (migration `f33490c21f62`).

## Rejected
- Challenge rows with a cap or eviction policy: any anonymous caller can fill or churn them.

## Consequences
- Rotating `SESSION_SECRET` invalidates every in-flight flow (the MAC key derives from it).
- Anonymous `begin` still costs CPU; no rate limit exists (listed as a known follow-up in PR #2).
