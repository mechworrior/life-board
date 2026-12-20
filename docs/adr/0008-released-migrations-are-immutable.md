# 0008. Released migrations are immutable

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/migrations/released.txt` checked by `api/tests/test_architecture.py` (which also requires every migration file to be listed) and `api/tests/test_migrations.py`; CI step "released.txt only gains lines" (`.github/workflows/ci.yml`); `.github/CODEOWNERS` covers `released.txt` (advisory, see `docs/OPERATIONS.md`)
- Source: PR #2 body (dev databases to delete); commits `4ad436e`, `b76aa15`, `add7d43`; `api/migrations/released.txt`; comment in `api/tests/test_migrations.py`.

## Context
- `70171a5ce8cc` was edited in place across many commits of PR #2. Databases created at `57d2472`..`903b154` and `bb3eb01`..`2836823` fail `upgrade head` and must be deleted (PR #2 body).
- `4ad436e` (W4) restored it and moved the changes to `f33490c21f62`. Then `add7d43` edited `f33490c21f62` in place, and `b76aa15` (AA2) had to add the idempotent revision `17d9e7cda4f4`.
- `api/tests/test_migrations.py` carries the comment "as released at b91ecdd; never edit it again" and checks each historical state upgrades to the fresh schema.

## Decision
- A revision that has shipped (merged to `main`, or applied to anyone's database) is never edited. A fix is a new revision, idempotent where an earlier state may or may not have the change.
- `api/migrations/released.txt` lists a hash per released revision; the architecture test fails when a listed file changes.
- `released.txt` must list every migration file (a test fails otherwise). CI rejects changed or removed rows compared with `origin/main`; rows may only be added.
- Two heads: use `alembic merge heads` if the branch's migration ran on any database that is kept. Re-pointing its `down_revision` there skips the other branch's migration without an error, so re-point only a migration no kept database has seen.
- The PR that adds a migration runs `make release-migrations` and commits the new line in the same PR.
- `.github/CODEOWNERS` names the owner for `api/migrations/released.txt`; this is advisory (no branch protection on this plan), the real gate is CI and Tony's merge (decided by Tony, 2026-11-07).

## Rejected
- Editing in place and telling the owner to delete the dev database: it broke dev databases twice, and a deployed database could not be recreated.

## Consequences
- Fixing a released revision means adding a new one, as `17d9e7cda4f4` does.
