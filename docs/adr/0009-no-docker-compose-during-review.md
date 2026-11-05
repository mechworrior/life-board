# 0009. No docker compose during review or from a scratch checkout

- Status: accepted
- Date: 2026-11-05
- Enforced by: the `up`/`down`/`logs` guard in `Makefile`, tested in `api/tests/test_make_guard.py` (stubs `COMPOSE="echo STUB"`, `LIVE_DIRS_CMD`, `LIVE_PIN`); the guard fails closed; `.claude/settings.json` (deny `docker compose down -v/--volumes` and `docker volume rm/prune`, ask on `docker compose*`). Everything else is the reviewer brief.
- Source: approved review-loop note (2026-11-05 incident; the brief rule); `Makefile`; `.claude/settings.json`; `deploy/docker/compose.yml`; repo audit section 3.

## Context
- `deploy/docker/compose.yml` sets `name: lifeboard`, so compose from any checkout targets the same project and the owner's data volume.
- The first guard checked git topology (linked worktree or no `.git`). A `cp -r` copy of the checkout got through it (PR #5 review round 1, B1).
- Review round 2 of PR #5 found that containers are not the data: the `lifeboard_*` volumes hold it and outlive the containers, so "no container is running" proved nothing. The guard therefore fails closed.
- On 2026-11-05 a reviewer ran `make up` from a scratch copy. It replaced the owner's running stack and migrated its data volume to the M2 revision, which had to be rolled back by hand.

## Decision
- The `Makefile` fails closed. `make up`, `make down` and `make logs` for project `lifeboard` (name normalised like compose: lowercase, only `[a-z0-9_-]`) run only from the directory in the pin file `~/.config/lifeboard/live-dir`, only if no container's `com.docker.compose.project.working_dir` label (read-only `docker ps`, `LIVE_DIRS_CMD`) names another directory, and only if docker is reachable. No pin, another directory, or an unreachable docker: refuse.
- Tony pins once after merge: `make pin-live CONFIRM_LIVE=1` from the live checkout, then `make up`.
- `CONFIRM_LIVE=1` overrides a refusal. `pin-live` still refuses while the stack runs from elsewhere, even with `CONFIRM_LIVE=1`. `COMPOSE_PROJECT_NAME=<other>` isolates a run into a different project.
- A stubbed `COMPOSE` without a scratch `LIVE_PIN` is refused, so tests never touch the real pin.
- Reviewer and agent briefs forbid `make up`, `make down` and any `docker compose up/down/stop` without a unique `-p <name>`.
- Verify with `make dev` (own `DATA_DIR`) and `make e2e` (temp `DATA_DIR`, port 8300), never against the live stack.

## Rejected
- Prose rule only: the incident happened under a brief that did not mention it (review-loop note).

## Consequences
- The owner runs `make pin-live CONFIRM_LIVE=1` once, and sets `CONFIRM_LIVE=1` deliberately when a refusal is wrong.
- `.claude/` changes are routed to the owner by `.github/CODEOWNERS`, which is advisory (no branch protection on this plan; the real gate is CI and Tony's merge); a `Makefile` change goes through a normal reviewed PR.
