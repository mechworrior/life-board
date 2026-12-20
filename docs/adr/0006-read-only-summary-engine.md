# 0006. Read-only summary engine

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_summary_engine.py`, `api/tests/test_summary_hardening.py`, `api/tests/test_summary_sharing.py`
- Source: commits `5cd573c`, `12a848e`, `27df2f3`, `3c8f36b`; `api/lifeboard/plugins/README.md`; `docs/OPERATIONS.md`; m1 report.

## Context
- `GET /api/summaries` gathers every plugin's `summary()` into one response, so one slow or failing plugin must not break the others.
- A long-lived SQLite reader pins the WAL, which then grows without bound (`27df2f3`).
- Plugin writes belong in the plugin's own router, not in a read path (M1 report).

## Decision
- Each `summary()` call gets its own session on a fresh connection that refuses every write: `PRAGMA query_only=ON` plus an SQLite authorizer with a pragma allowlist (`api/lifeboard/core/db.py`, `12a848e`).
- Each call runs on a daemon thread with its own event loop under a 5s deadline (`SUMMARY_TIMEOUT_S`). At the deadline its running statements are interrupted so it does not pin the WAL.
- The database runs in WAL mode on every connection (`3c8f36b`); backups use `.backup` or `VACUUM INTO` (`docs/OPERATIONS.md`).
- A per-plugin summaries endpoint is deferred, not rejected.

## Rejected
- Worker pool: `5cd573c` moved to daemon threads so there is no pool to join at exit.

## Consequences
- One slow plugin delays every tile by up to 5s. A later version may add per-plugin endpoints or streaming.
- A summary hung in Python (not in SQLite) still pins the WAL until it returns, so plugins must put timeouts on blocking calls.
