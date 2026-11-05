---
name: review-pr
disable-model-invocation: true
description: Run Life-Board's adversarial review loop on a PR with two independent `reviewer` agents, consolidate their findings, and repeat on each new head until a round has no blocker or should-fix.
---

# review-pr

The coordinator runs this. The rules are in `docs/WORKFLOW.md` (adversarial review loop); read it first.

1. Note the PR number and its head SHA. Read the spec (the PR body, the milestone in `docs/ROADMAP.md`).
2. Start two `reviewer` agents (`.claude/agents/reviewer.md`) in separate worktrees (`isolation: "worktree"`). An isolated agent cannot check out an existing branch: give it the head SHA and a fresh branch name, `git checkout -b <new> <head-sha>`.
3. Brief each one with the code and the spec, not your conclusions:

   ```
   Review PR #<n> in mechworrior/life-board at head <sha>. Spec: <link or text>.
   Your worktree: <path>, on a new branch off <sha>. Read docs/WORKFLOW.md and docs/adr/.
   You are read-only: no edits to tracked files, no commits or pushes. `make api-client-check`
   regenerating web/api-client in your worktree is expected; never commit it.
   No GitHub comments or reviews.
   Never run make up/down/logs or docker compose (ADR 0009). Never touch lifeboard_* docker volumes.
   Run make e2e with E2E_PORT=<8301 | 8302> (parallel runs both default to :8300).
   No make dev unless this brief gives you ports.
   Test the Makefile guard only with stub variables given as arguments to `make`
   (COMPOSE="echo STUB", LIVE_DIRS_CMD, LIVE_PIN), never a PATH shim: the native `make` binary ignored a shim and real compose ran.
   When done, clean up: git worktree remove --force <path>; git worktree prune
   Threat model: plugins are trusted first-party code (ADR 0005); hostile-plugin findings are at most nits.
   Every finding needs executed evidence (command and output) or it is dropped.
   Return findings as ID, severity (blocker / should-fix / nit), file:line, evidence, suggested fix.
   ```
4. Consolidate. Re-run the evidence of each finding yourself before relaying it; drop what does not reproduce and reconcile disagreements between the two reviewers.
5. Send confirmed findings to the owner of the PR. They fix and push.
6. Run a fresh round on the new head. Stop when a round has no blocker or should-fix. If only nits remain, verify that batch yourself (revert each fix and watch its test fail, run the suites, check CI) instead of another round.
7. If rounds keep finding new inputs of one class, ask for a structural fix and a regression corpus (see "Fix the class, not the input").
8. Remove the reviewers' worktrees when done: `git worktree remove --force <path>; git worktree prune`.
