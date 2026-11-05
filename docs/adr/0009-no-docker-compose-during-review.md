# 0009. No docker compose during review or from a scratch checkout

- Status: accepted
- Date: 2026-11-05
- Enforced by: the `up`/`down`/`logs` guard in `Makefile`, tested in `api/tests/test_make_guard.py`. The deny rules in `.claude/settings.json` cover only `docker compose down -v/--volumes` and `docker volume rm/prune`. Everything else is the reviewer brief.
- Source: approved review-loop note (2026-11-05 incident; the brief rule); `Makefile`; `.claude/settings.json`; `deploy/docker/compose.yml`; repo audit section 3.

## Context
- `deploy/docker/compose.yml` sets `name: lifeboard`, so compose from any checkout targets the same project and the owner's data volume.
- On 2026-11-05 a reviewer ran `make up` from a scratch copy. It replaced the owner's running stack and migrated its data volume to the M2 revision, which had to be rolled back by hand.

## Decision
- The `Makefile` refuses `make up`, `make down` and `make logs` outside the main git checkout (a linked worktree, or a copy with no `.git`) unless `CONFIRM_LIVE=1`. The check runs at parse time, so nothing else runs first.
- Reviewer and agent briefs forbid `make up`, `make down` and any `docker compose up/down/stop` without a unique `-p <name>`.
- Verify with `make dev` (own `DATA_DIR`) and `make e2e` (temp `DATA_DIR`, port 8300), never against the live stack.

## Rejected
- Prose rule only: the incident happened under a brief that did not mention it (review-loop note).

## Consequences
- The owner sets `CONFIRM_LIVE=1` deliberately when operating from a worktree.
- `.claude/` changes need the owner through `.github/CODEOWNERS`; a `Makefile` change goes through a normal reviewed PR.
