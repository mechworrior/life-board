# Workflow

How a change gets from idea to merge. The review loop below is the one Tony approved (2026-11-05). Decisions behind it are in `docs/adr/`.

## Definition of done (per PR)

- `make check` is green and the real output is pasted in the PR (never "should pass"). It runs lint, test, api-client-check, build and e2e. On Windows use Git Bash and `UV="python -m uv"`.
- Every new behaviour has a test shown failing first. If a test is added after the code, show a mutant of the code surviving, then killed.
- A change to a Pydantic model or route runs `make api-client`, and the result is committed. Never edit `web/api-client` by hand.
- Migrations: add a new revision. Never edit a released one (ADR 0008). Add the migration's line to `api/migrations/released.txt` in the same PR (`make release-migrations`) and bump `SCHEMA_HEAD` in `api/lifeboard/core/db.py`.
- A changed decision updates `docs/adr/` (new record, old one superseded). A changed rule updates `AGENTS.md`.
- The PR that completes a milestone updates the status in `docs/ROADMAP.md`.
- No new dependency and no change to the plugin contract (`api/lifeboard/core/plugin.py`, `web/shell/src/plugin.ts`) without Tony.
- Never run `make up/down/logs` or `docker compose` (ADR 0009); see AGENTS.md Safety for the full rule and its one stubbed-test exception.

## Adversarial review loop

Every PR gets this before merge.

1. Two independent reviewers, each in its own worktree. Use the `reviewer` agent (`.claude/agents/reviewer.md`); the `review-pr` skill has the steps. `review-pr` has `disable-model-invocation`: the user triggers `/review-pr`; a coordinator otherwise reads `.claude/skills/review-pr/SKILL.md` and follows it.
2. Brief them with the code and the spec, not with your conclusions.
3. Every finding needs executed evidence: the command and its output. A finding without it is dropped.
4. Severity (decided by Tony, 2026-11-07):
   - **Blocker:** auth bypass, owner lockout, anonymous 500, broken core flow, or data loss / clobbering the live stack.
   - **Should-fix:** real defect with a plausible trigger, or a test that stays green when the code is broken.
   - **Nit:** everything else.

   Plugins are trusted first-party code (ADR 0005): the attacker is anonymous or holds a stolen cookie/device, and a finding that needs a deliberately hostile plugin is at most a nit, while a plausible honest plugin bug that takes the server down is real.
5. Send confirmed findings to the owner of the PR. Fixes are pushed, then a fresh round runs on the new head.
6. Merge when a round has no blocker and no should-fix. Nits do not block.
7. If the last round leaves only nits, the coordinator verifies that batch itself: revert each fix and watch its test fail, run the green suites, check CI. Do not launch another full round.

### Fix the class, not the input

When rounds keep finding new inputs of one class (for example anonymous 5xx from hostile bodies), stop patching inputs. Demand a structural fix plus a regression corpus. The corpus is the stop rule: a new case is added to it, not patched ad hoc in one route. `api/tests/test_no_5xx.py` is the example (ADR 0011). Delete a fragile mechanism rather than harden it.

### Hardening stop rule

Binding (ADR 0012, decided by Tony, 2026-11-05): for secret and `PUBLIC_URL` validation, add a refusal case only when a real operator hit it. Report a "this odd value passes" finding as a nit unless a real operator hit it.

## Finding IDs

Commit subjects such as `Q1:`, `W4:`, `AA2:`, `BA1:` are review findings: letters, then the finding number in that group. The letters sort later for later review rounds (for example `Q1` is round 2 and `BA1` round 8 in the M2 report) and are not consecutive. IDs can repeat across PRs and rounds: `git log --oneline | grep -c 'BA4'` finds two different commits (`dd8820b`, `fa0e600`), one per fix. The round files live outside the repo, so an ID alone explains nothing: a commit that uses one must say in plain words what it fixes. When you cannot decode an old ID, read the commit body and diff.

## Session report

Every session that ends a unit of work leaves a report (also in `docs/ROADMAP.md`, "Every session ends with a report"). Template:

```markdown
# <task> report
**Branch / PR:** <branch>, #<n>, head `<sha>`
**Status:** <against the done-when, one or two lines>

## What changed
- <behaviour, not file lists>

## Gate output (real)
`make check`: <paste the tail of each step: pytest N passed, vitest N passed, e2e N passed>

## Red-first evidence
- <test> failed with <message> before the change; passed after. Or: mutant <x> survived, then killed.

## Decisions for Tony
- <question, recommendation, what is implemented meanwhile>

## Deviations from the brief
- <what and why>

## Skipped, and why
- <item>: <reason>

## Follow-ups
- <known nits and open work, not fixed in this PR>
```

## Reviewers and compose

A reviewer works in its own worktree, may run `make check` targets, pytest, vitest and e2e, and never commits or pushes and does not edit tracked files (`make api-client-check` regenerates `web/api-client` in its worktree; that is expected and never committed). It gives each `make e2e` its own `E2E_PORT`, never runs `make dev` unless the brief gives ports, never touches `lifeboard_*` docker volumes, posts no GitHub comments or reviews, and tests the Makefile guard only with one command: `make up COMPOSE="echo STUB" LIVE_PIN=<tmp>/pin LIVE_LABELS_FROM=<tmp>/labels` (create both scratch files first (an empty labels file means no containers; a missing one refuses with "is docker running?"); a passing stubbed `up` writes the gitignored deploy/docker/.env.dev-secrets. The scratch pin file must contain `<worktree>/deploy/docker` to test the passing path; an empty or other pin tests refusals. Never the real pin; `scripts/live_guard.py` refuses a stubbed `COMPOSE` without a scratch `LIVE_PIN`). Always pass all three as make arguments, never as an env prefix (`COMPOSE=... make up`): older Makefiles ignore the env form and real compose runs. No `make up/down/logs/pin-live` and no docker compose, except stubbed guard tests that pass all three stub arguments (ADR 0009: a reviewer once replaced the owner's running stack and migrated its volume). Never `make -n`/`-t` on `up` against a real pin. It never touches `~/.config/lifeboard/live-dir`. The coordinator removes the reviewers' worktrees at the end. `make e2e` uses its own temp data directory.
