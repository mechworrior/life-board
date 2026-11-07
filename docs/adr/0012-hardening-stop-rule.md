# 0012. Hardening stop rule for input and secret validation

- Status: accepted
- Date: 2026-11-05
- Enforced by: review only
- Source: repo audit section 4 (not kept in the repo; fix-after-fix histories) and its lesson 7 (no stop rule recorded); the commit histories below. Decided by Tony, 2026-11-05.

## Context
- Secret validation grew over `72ff4bd`, `3a1fb76`, `129c31d`, `202e65d`, `2ff6a4d`, `7d4f9d7`, `dde8d4e`, `fcba208` (ADR 0007).
- `PUBLIC_URL` validation grew over `0eafce2`, `0534e5d`, `b460759`, `ccf8b29`, `975c722`, `dd8820b`, `216c795` (`example.123`, IPvFuture, `@` look-alikes).
- Each review round found a new gap because neither rule states a purpose or a stopping point (audit section 4).

## Decision
- For secret and `PUBLIC_URL` validation, add a new refusal case only when a real operator hit it. A finding of the form "this weak or odd value passes" is a nit.
- Refuse a malformed input class once, structurally, instead of keeping a list of exceptions (ADR 0011 is the model for request bodies).

## Rejected
None recorded.

## Consequences
- Reviewers rate such findings as nits unless a real operator hit the value, and `docs/WORKFLOW.md` treats this as binding.
