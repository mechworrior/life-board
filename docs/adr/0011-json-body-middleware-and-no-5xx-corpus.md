# 0011. JSON body middleware for every /api route, with the no-5xx corpus as stopping rule

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_no_5xx.py`, `api/tests/test_json_body.py`, `api/tests/test_validation_handler.py`
- Source: approved review-loop note ("Fix the class, not the input"); m2 report rounds 14-16; commits `c1f0b31`, `f2c56a9`, `39f6d39`, `1764d2e`, `7be5274`, `96511f0`; `CLAUDE.md` at f622ae8 (Auth).

## Context
- Review rounds kept finding anonymous 5xx responses from hostile bodies (NaN, huge numbers, deep nesting, lone surrogates), one route at a time.
- `c1f0b31` shows the red state at `c27c8c2`: 309 (body, route, auth) requests got a 500 across 63 distinct bodies, on register/begin, register/finish, login/finish and a plugin raw route.

## Decision
- `JsonBodyMiddleware` (`api/lifeboard/core/json_body.py`, `f2c56a9`, scoped to `/api` in `39f6d39`) runs inside `AuthMiddleware` and outside routing, so no route can opt out. A JSON or untyped body must be UTF-8 JSON, finite numbers, no lone surrogate, at most 64 levels deep (else 422 `Invalid JSON body`), at most 1 MiB (else 413).
- `AuthMiddleware` caps an anonymous body at 16 KiB (`1764d2e`). The 422 handler never echoes input and cannot fail (`7be5274`).
- `api/tests/test_no_5xx.py` walks every route, anonymous and signed in, against a fixed corpus of hostile bodies and asserts status below 500.
- It also builds a valid request for every route from the OpenAPI schema and puts one hostile value at a time into each body field and query parameter, so a new route is covered without editing the test (added 2026-12-20, PR #3: path ids filled with `x` had kept every request out of the Library `PUT` handlers).
- Stopping rule: a new failing input class is fixed structurally and its body or shape is added to that corpus. It is not patched ad hoc in one route.

## Rejected
- Per-route validators and per-input patches: each round found another input in the same class (review-loop note).

## Consequences
- A plugin route taking a non-JSON upload must have clients send a non-JSON `Content-Type` (`96511f0`, `api/lifeboard/plugins/README.md`).
