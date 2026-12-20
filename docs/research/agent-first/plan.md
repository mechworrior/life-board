> Research snapshot, 2026-11-05; the binding decision is [ADR 0013](../../adr/0013-agent-first-repo-structure.md).

# Life-Board as an agent-first project: plan

Sources, in this folder (`docs/research/agent-first/`):
- [`claude-guidance.md`](claude-guidance.md) covers Anthropic's docs and engineering posts.
- [`ecosystem.md`](ecosystem.md) covers AGENTS.md, ADRs, research studies and practitioner teams.
- A repo audit (not kept; most findings are fixed) audited the repo at main, m2-auth `5cd1b61` and m3-library-api `956d700`.

## Your questions, answered

**Does agent-first mean copious documentation?** No, and the evidence points the other way.
- The one controlled study, ETH Zurich's "Evaluating AGENTS.md" (ICLR 2026), found that context files did not generally raise task success and raised cost by over 20%.
  - Files written by an LLM made results slightly worse.
  - Short files written by developers, stating non-obvious requirements, helped by up to about 4%.
- Anthropic says the same thing. Aim for "the smallest possible set of high-signal tokens", and keep CLAUDE.md under 200 lines, because longer files "reduce adherence".
- OpenAI reported that a single big AGENTS.md failed for them. They switched to a roughly 100-line table of contents that points into `docs/`.

**Then is it the right docs in the right places?** Yes. Agent-first rests on three things, and docs are the smallest of them.
1. **Checks the agent can run.** One command that says pass or fail, plus end-to-end tests. Anthropic's headline advice is "give Claude a check to run". Agents declare false success when only unit tests exist.
2. **Rules enforced by machine, not prose.** "If something has to happen every time, make it a hook, a deny rule, or a managed setting. CLAUDE.md is for guidelines." Every prose rule that can become a test should become one.
3. **Short, well-placed context.** Always-loaded files hold only what an agent can't work out from the code. Everything else loads on demand, close to the code it describes.

**What format?** Plain Markdown with headers and bullets, specific and checkable ("handlers live in `api/lifeboard/plugins/<id>/router.py`", not "keep things organised"). No shouting. Machine-edited state such as task lists goes in JSON. Decisions go in short ADRs, one page each, with a status line.

**Is it human-readable? Should human docs be separate?** It's one body of Markdown docs that humans and agents both read, with two different entry points:
- `README.md` for humans: what it is, how to run it, links.
- `AGENTS.md` / `CLAUDE.md` for agents: terse rules, commands and pointers.
- `docs/` is shared by both: architecture, ADRs, runbooks and the plugin guide.

No source recommends keeping two parallel sets of prose, because they drift apart. Notes meant only for human maintainers can sit in HTML comments inside CLAUDE.md, which are stripped before the agent loads the file.

## Where everything should live

| Layer | File(s) | Loaded | Holds |
|---|---|---|---|
| Agent entry point | `AGENTS.md` (~100 lines) + `CLAUDE.md` = `@AGENTS.md` | Always | Commands, a layout map, the plugin contract in 5 bullets, safety rules, a docs map |
| Area rules | `api/AGENTS.md`, `web/AGENTS.md` (or `.claude/rules/*.md` with `paths:`) | When that area is touched | Backend and frontend conventions and gotchas |
| Procedures | `.claude/skills/{add-plugin,review-pr,check}/SKILL.md` | When used | Step-by-step workflows |
| Roles | `.claude/agents/reviewer.md` | When delegated | A read-only adversarial reviewer brief |
| Enforcement | tests, Biome/ruff rules, `.claude/settings.json` hooks and deny rules, CI | Always, without exception | Everything that must hold |
| Decisions | `docs/adr/NNNN-*.md` | On demand | The reason behind each choice, and what was rejected |
| Workflow | `docs/WORKFLOW.md`, `.github/pull_request_template.md` | On demand | Definition of done, the review loop, the session-report template |
| Human docs | `README.md`, `docs/OPERATIONS.md`, `docs/ROADMAP.md` | On demand | Running it, the roadmap |
| Contracts | OpenAPI + the generated client, `api/lifeboard/core/plugin.py`, `web/shell/src/plugin.ts` | Code | Already machine-checked |

AGENTS.md is the source because you also use opencode, which reads AGENTS.md. CLAUDE.md just imports it. Use the import, not a symlink, since symlinks are awkward on Windows.

## What the audit found (most important first)

1. **Live hazard: the next merge will create two migration heads.** M3's migration `1bf00b6d6409` and M2's chain both branch off `25fe0203a888`. I checked this with `git grep`. Whichever of them merges second needs to be re-pointed onto the other's head.
2. **Safety rules live only in the coordinator's private notes, not in the repo.** These include "never run compose from a scratch copy" (it already clobbered your live data once), the trusted-plugin threat model, and "released migrations are immutable".
3. **"Adding a plugin" in CLAUDE.md is wrong**, and the dummy plugin is too thin to copy from. Adding plugins is the main future task. Library (M3) is the real template.
4. **Decisions aren't written down as decisions.** They're scattered across commit messages, the PR #2 body and docstrings. An agent could undo the TypeScript 6 pin, the stateless flow ids or the passkey format limits without realising.
5. **There's no single gate command and no definition of done.** The real gate, `make lint test api-client-check build e2e`, exists only as habit.
6. **Roadmap status is stale** ("M1 in progress"). CLAUDE.md lists a `core/sync` that doesn't exist.
7. **Hardening work had no stopping rule.** Secret validation took about 8 fix commits across review rounds, with no definition of when it was done.
8. **Windows tooling quirks** (`python -m uv`, Git Bash) are only in an untracked launch config under `.claude/`.

## The plan, in phases

These are ordered for value and to avoid conflicts with PR #2 and M3. Phases 1 onward should start after PR #2 merges, because they touch CLAUDE.md, ci.yml and the Makefile, all of which M2 also changes.

**Phase 0, now (rides on existing work):**
- When M2 or M3 merges second, re-point its migration onto the other's head.
- Add a CI step that merges `origin/main` and fails on more than one Alembic head.

**Phase 1, the safety net and gate (one PR):**
- `make check` runs lint, test, api-client-check, build and e2e. CI calls it, and so does a Stop hook.
- A tracked `.claude/settings.json` with:
  - deny reading `.env`, the data dir and volumes;
  - deny `docker compose down -v` and `docker volume rm`;
  - ask before `git push`;
  - a PreToolUse hook that blocks hand edits to `web/api-client/{openapi.json,src/schema.d.ts}`.
- Guard `make up/down/logs` so they refuse to run outside the main checkout unless `CONFIRM_LIVE=1` is set. (Superseded by the fail-closed pin in ADR 0009: the guard now needs the pinned checkout, and `CONFIRM_LIVE=1` is owner-only.)
- Commit the Windows tooling notes (`UV="python -m uv"`, Git Bash) to `docs/OPERATIONS.md`.

**Phase 2, rules enforced by machine (one PR):**
- `api/tests/test_architecture.py`, covering:
  - no cross-plugin imports;
  - every plugin folder registered, with id = folder;
  - every route has a response model;
  - tests never touch the network;
  - released migrations are immutable, checked against an `api/migrations/released.txt` hash list.
- `web/` architecture tests and Biome `noRestrictedImports`, covering:
  - plugins never import the shell or each other;
  - id = folder = package name;
  - both registries are complete;
  - TypeScript stays pinned to 6.0.
- Then delete the matching prose from CLAUDE.md. The rules now live in the tests.

**Phase 3, the docs restructure (one PR):**
- Rewrite CLAUDE.md into `AGENTS.md` of about 100 lines, with CLAUDE.md as `@AGENTS.md`:
  - a Safety section;
  - the correct plugin checklist;
  - a docs map;
  - one line on ADR status ("accepted is binding, superseded is history").
- Split the area rules into `api/AGENTS.md` and `web/AGENTS.md`.
- Add a short human `README.md`.
- Fix ROADMAP status, and say which PR updates it.
- Seed `docs/adr/` from the PR #2 body, the M1 and M2 reports and the coordinator's private notes. About ten ADRs:
  - the TS pin;
  - signed flow ids;
  - setup token and recovery;
  - `/mcp` placement;
  - the trusted-plugin threat model;
  - the read-only summary engine;
  - secret-rule scope with a stopping rule;
  - immutable migrations;
  - no compose during review;
  - passkey format limits.

**Phase 4, the workflow becomes part of the repo (one PR):**
- `docs/WORKFLOW.md` covers:
  - the definition of done;
  - the adversarial loop (two independent reviewers, a fresh round after each fix, merge when there are no blockers or should-fixes, nits don't block);
  - evidence rules (show the test failing first, mutants);
  - a stopping rule for hardening work;
  - a key to the finding ids;
  - the session-report template.
- `.claude/agents/reviewer.md`: the read-only reviewer, with the compose ban and severity calibration built in.
- `.claude/skills/review-pr`, `check`, and later `add-plugin`.
- A PR template with the definition-of-done checklist.
- Once this lands, the coordinator's private notes just point to `docs/WORKFLOW.md`, and the repo is the source of truth.

**Phase 5, the plugin golden path (after M3 merges):** (Done 20 Dec 2026: `make new-plugin`, the authoring guide, ADR 0014.)
- `make new-plugin id=<id>` scaffolds both sides from a template, including the registry lines and `pnpm install`.
- `docs/plugins/authoring.md` uses Library as the annotated example: upserts with last-write-wins, soft delete, recorded fixtures, MCP tools.
- Document the `McpTool` handler signature. Background jobs and per-plugin settings get documented as they appear.
- A plugin definition of done.

**Phase 6, keeping it from rotting (ongoing):**
- Add a rule only after an observed failure. Each rule names the failure behind it, in an HTML comment or the ADR.
- Prefer turning prose into a test over adding more prose.
- Every change to `AGENTS.md`, `.claude/**` or hooks goes through a reviewed PR, so agents can't quietly loosen their own permissions.
- A small CI doc-freshness check: every path and make target named in AGENTS.md must exist.
- Run `/doctor prompt-audit` at each milestone end and prune what it flags.
- Close each milestone with a step that captures what was learned: the session's lessons become a test, an ADR, or a line in AGENTS.md.

## Decisions for you

1. **AGENTS.md as the single source, with CLAUDE.md importing it?** Recommended, because it lets opencode and other tools share the same file.
2. **Architecture tests in Python (AST) or `import-linter`?** `import-linter` is a new dependency. Recommended: AST tests, with no new dependency.
3. **Timing.** Recommended: Phase 0 now, Phases 1–4 right after PR #2 merges and before more plugins, and Phase 5 after M3.
4. **Who approves changes to the contract files and `.claude/`?** Recommended: CODEOWNERS on `api/lifeboard/core/plugin.py`, `web/shell/src/plugin.ts`, `AGENTS.md` and `.claude/`, so they always need you.
