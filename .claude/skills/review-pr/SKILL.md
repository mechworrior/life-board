---
name: review-pr
disable-model-invocation: true
description: Run Life-Board's adversarial review loop on a PR with two independent `reviewer` agents, consolidate their findings, and repeat on each new head until a round has no blocker or should-fix.
---

# review-pr

The coordinator runs this. The rules are in `docs/WORKFLOW.md` (adversarial review loop); read it first.

1. Note the PR number and its head SHA (`gh pr view <n> --json headRefOid`). Read the spec (the PR body, the milestone in `docs/ROADMAP.md`).
2. Start two agents with `subagent_type: reviewer` (so `.claude/agents/reviewer.md` and its rules reach them). Its `isolation: worktree` gives each its own worktree, created at spawn on the default branch, so you cannot know its path in advance.
3. Brief each one with the code and the spec, not your conclusions:

   ```
   Review PR #<n> in mechworrior/life-board at head <sha>. Spec: <link or text>.
   You start in an isolated worktree. First `git fetch origin && git checkout --detach <head-sha>`,
   then confirm with `git rev-parse HEAD`; run `make install` before running anything else.
   Read docs/WORKFLOW.md and docs/adr/.
   You are read-only: no edits to tracked files, no commits or pushes. `make api-client-check`
   regenerating web/api-client in your worktree is expected; never commit it.
   No GitHub comments or reviews. Do not delete your worktree; report its path in your result.
   Never run `make up/down/logs/pin-live` or docker compose (ADR 0009). Never touch lifeboard_* docker volumes.
   Run `make e2e` with E2E_PORT=<8301 | 8302> (parallel runs both default to :8300).
   No `make dev` unless this brief gives you ports.
   The guard test is one command: `make up COMPOSE="echo STUB" LIVE_PIN=<tmp>/pin LIVE_LABELS_FROM=<tmp>/labels`
   Create both scratch files first (an empty labels file means no containers; a missing one refuses
   with "is docker running?"). A passing stubbed up writes the gitignored deploy/docker/.env.dev-secrets.
   The scratch pin file must contain <worktree>/deploy/docker to test the passing path;
   an empty or other pin tests refusals.
   Always pass all three as arguments to make, never as an env prefix (`COMPOSE=... make up`): older
   Makefiles ignore the env form and real compose runs. Never `make -n up` or `make -t up` against a real pin.
   Never the real pin path
   (~/.config/lifeboard/live-dir), never a PATH shim (the native `make` binary ignored a shim and real
   compose ran). `scripts/live_guard.py` also refuses a stubbed COMPOSE without a scratch LIVE_PIN.
   Severity: blocker / should-fix / nit as defined in docs/WORKFLOW.md.
   Threat model: plugins are trusted first-party code (ADR 0005); hostile-plugin findings are at most nits.
   Every finding needs executed evidence (command and output) or it is dropped.
   Return findings as ID, severity, file:line, evidence, suggested fix.
   ```
4. Consolidate. Re-run the evidence of each finding yourself before relaying it; drop what does not reproduce and reconcile disagreements between the two reviewers.
5. Send confirmed findings to the owner of the PR. They fix and push.
6. Run a fresh round on the new head. Stop when a round has no blocker or should-fix. If only nits remain, verify that batch yourself (revert each fix and watch its test fail, run the suites, check CI) instead of another round.
7. If rounds keep finding new inputs of one class, ask for a structural fix and a regression corpus (see "Fix the class, not the input").
8. Final step (coordinator): remove each reviewer's worktree, using the path it reported in its result: `git worktree remove --force <path>; git worktree prune`.
