# 0009. No docker compose during review or from a scratch checkout

- Status: accepted
- Date: 2026-11-05
- Enforced by: `scripts/live_guard.py` (stdlib Python, the first command of the `up`/`down`/`logs`/`pin-live` recipes in `Makefile`), tested in `api/tests/test_make_guard.py` (stubs `COMPOSE="echo STUB"`, `LIVE_LABELS_FROM=<file>`, `LIVE_PIN`); the guard fails closed; `.claude/settings.json` (deny `docker compose down -v/--volumes` and `docker volume rm/prune`, ask on `docker compose*`). Everything else is the reviewer brief.
- Source: approved review-loop note (2026-11-05 incident; the brief rule); `Makefile`; `.claude/settings.json`; `deploy/docker/compose.yml`; repo audit section 3 (not kept in the repo).

## Context
- `deploy/docker/compose.yml` sets `name: lifeboard`, so compose from any checkout targets the same project and the owner's data volume.
- The first guard checked git topology (linked worktree or no `.git`). A `cp -r` copy of the checkout got through it (PR #5 review round 1, B1).
- Review round 2 of PR #5 found that containers are not the data: the `lifeboard_*` volumes hold it and outlive the containers, so "no container is running" proved nothing. The guard therefore fails closed.
- Review round 3 of PR #5 found that the Make/shell guard failed open under cmd.exe and PowerShell; it moved to `scripts/live_guard.py`, which runs as the first command on the same recipe line as compose (`guard && compose`), so a crash or a missing python stops the recipe and `make -i` cannot skip it.
- On 2026-11-05 a reviewer ran `make up` from a scratch copy. It replaced the owner's running stack and migrated its data volume to the M2 revision, which had to be rolled back by hand.

## Decision
- `scripts/live_guard.py` fails closed. `make up`, `make down` and `make logs` for project `lifeboard` (the guard lowercases and strips the name, and refuses one with whitespace or a leading `-`; compose itself rejects uppercase and other characters) run only from the directory in the pin file `~/.config/lifeboard/live-dir`, only if no container's `com.docker.compose.project.working_dir` label (read-only `docker ps`) names another directory, and only if docker is reachable. No pin, another directory, or an unreachable docker: refuse.
- Only `make pin-live CONFIRM_LIVE=1` writes the pin; `up` never does. Tony pins once after merge, from the main checkout in any shell, then runs `make up`.
- `CONFIRM_LIVE=1` overrides a refusal, but only as a make argument (`make up CONFIRM_LIVE=1`); an exported or prefixed value is ignored. `pin-live` still refuses while the stack runs from elsewhere, even with `CONFIRM_LIVE=1`. `COMPOSE_PROJECT_NAME=<other>` isolates a run into a different project.
- A stubbed `COMPOSE` without a scratch `LIVE_PIN` is refused, so tests never touch the real pin. The test hooks (`LIVE_PIN`, `LIVE_LABELS_FROM`) work only with a stubbed `COMPOSE` that starts with `echo`; the real compose with a test hook is refused. A passing stubbed `make up` writes the gitignored deploy/docker/.env.dev-secrets. Tests stub the container lookup with `LIVE_LABELS_FROM=<stub file>` (or `UNREACHABLE`). `GUARD_PY` picks the interpreter (default `python` on Windows, `python3` elsewhere).
- Reviewer and agent briefs forbid `make up/down/logs/pin-live` and any docker compose, except stubbed guard tests that pass all three stub arguments (`COMPOSE`, `LIVE_PIN`, `LIVE_LABELS_FROM`) as make arguments. Never `make -n`/`-t` on `up` against a real pin.
- Verify with `make e2e` (temp `DATA_DIR`, own `E2E_PORT`) and `make dev` only with ports the brief gives, never against the live stack.

## Rejected
- Prose rule only: the incident happened under a brief that did not mention it (review-loop note).

## Consequences
- The owner runs `make pin-live CONFIRM_LIVE=1` once, and passes `CONFIRM_LIVE=1` as a make argument deliberately when a refusal is wrong.
- `.claude/` changes are routed to the owner by `.github/CODEOWNERS`, which is advisory (no branch protection on this plan; the real gate is CI and Tony's merge; decided by Tony, 2026-11-07); a `Makefile` change goes through a normal reviewed PR.
