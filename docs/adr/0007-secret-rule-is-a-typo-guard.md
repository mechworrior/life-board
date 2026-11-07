# 0007. Secret rule scope: a typo guard, not a strength guarantee

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_startup.py`; the rule text lives in `api/lifeboard/core/settings.py` (`require_secrets`) and `.env.example`
- Source: `CLAUDE.md` at f622ae8 (Config); `.env.example`; PR #2 body (Startup check); m2 report (rounds 6 and 7); commits `72ff4bd`, `3a1fb76`, `129c31d`, `202e65d`, `2ff6a4d`, `7d4f9d7`, `dde8d4e`, `fcba208`, `2060f24`; repo audit section 4 (not kept in the repo).

## Context
- `SESSION_SECRET` and `MCP_TOKEN` are required at startup. The rule grew over about eight fix commits in PR #2 review: `72ff4bd` (16 distinct chars), `3a1fb76` (entropy estimate), `129c31d` (patterned secrets), then `202e65d`, `2ff6a4d`, `7d4f9d7`, `dde8d4e` (similarity, near-duplicates, shared blocks), and `fcba208` (docs).
- The m2 report records hex secrets being refused in round 6 (which led to a bits estimate) and patterned secrets passing it in round 7.

## Decision
- The rule is a typo guard: 32 to 1024 printable ASCII chars, whitespace stripped, the two secrets not containing or resembling each other, enough distinct chars, no repeated block. Operators generate secrets with `secrets.token_urlsafe(32)` or `openssl rand -hex 32`.
- Explicitly not checked: keyboard walks, dictionary words and passphrases (the operator's job). Reversed prefix/suffix similarity is not caught. A base32 value is refused about 1 time in 350 (`fcba208`).
- `.env.example` and the old `CLAUDE.md` both said "typo guard" (`2060f24`).

## Rejected
- A strength guarantee (entropy estimators, dictionaries): the m2 report shows each iteration either refused valid secrets or let patterned ones through.

## Consequences
- The rule is written in `.env.example` and `api/lifeboard/core/settings.py`; keep them equal when it changes.
- Whether to stop adding cases is ADR 0012 (accepted): add a case only when a real operator hit it.
