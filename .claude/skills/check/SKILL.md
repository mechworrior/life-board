---
name: check
description: Run the full Life-Board gate (`make check`) and report its real output. Use before saying a change is done, before pushing, and before opening a PR.
---

# check

1. From the repo root, in Git Bash, run `make check`. On Windows set `UV="python -m uv"` (`UV="python -m uv" make check`).
   It runs lint, test, api-client-check, build and e2e, in that order, and stops at the first failure.
2. Report the real tail of each step: pytest and vitest counts, `make api-client-check` result, build result, e2e count. Paste output, not a summary. Never say "green" or "should pass" without it.
3. On red, read the failure, fix the cause, rerun the failing step, then rerun `make check` in full.
4. `make api-client-check` fails when `web/api-client` is stale: run `make api-client`; commit the result only if you own the change.
5. Never run `make up/down/logs` or `docker compose` (ADR 0009); see AGENTS.md Safety for the full rule and its one stubbed-test exception.

See `docs/WORKFLOW.md` for the rest of the definition of done.
