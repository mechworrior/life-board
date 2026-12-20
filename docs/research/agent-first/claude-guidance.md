> Research snapshot, 2026-11-05; the binding decision is [ADR 0013](../../adr/0013-agent-first-repo-structure.md).

# Anthropic/Claude guidance: making Life-Board agent-first

Researcher 1 of 3. Scope: Anthropic official docs and engineering posts only. Read-only; nothing in the repo was touched.
Claims carry the URL I fetched. "Inference" marks my own reasoning. Docs were fetched on 2026-11-05 and the Claude Code docs change often.

URL key:
- MEM = https://code.claude.com/docs/en/memory
- BP = https://code.claude.com/docs/en/best-practices (the old anthropic.com/engineering/claude-code-best-practices now 308-redirects here)
- HOOKS = https://code.claude.com/docs/en/hooks-guide
- SKILLS = https://code.claude.com/docs/en/skills
- SUB = https://code.claude.com/docs/en/sub-agents
- SEC = https://code.claude.com/docs/en/security
- CTX = https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- HARNESS = https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- SKILLBLOG = https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills
- TOOLS = https://www.anthropic.com/engineering/writing-tools-for-agents
- MAR = https://www.anthropic.com/engineering/multi-agent-research-system

Not fetched: the "building effective agents" post, anthropics/skills, and the "how Anthropic teams use Claude Code" post (404 at the guessed URL). Nothing below leans on them.

## Short answer to Tony

Neither "copious" nor "minimal for its own sake". Anthropic's line is the smallest set of high-signal information, put where it loads only when relevant, and enforced by tooling wherever a rule cannot bend.
- CTX: aim for "the smallest possible set of high-signal tokens", and "minimal doesn't necessarily mean short".
- BP: CLAUDE.md should hold only what Claude "couldn't work out from the code itself".

Human-readable docs: the format is the same plain Markdown for both audiences, so they do not need to be a separate item. Two pieces are separate by purpose, not by format:
- Agent instructions: terse, imperative, short, always loaded.
- Human-facing narrative (README, architecture, decision records): longer and explanatory. The agent reads it on demand, via pointers.

Anthropic does not describe a dual-format scheme. Stripped HTML comments are the one built-in nod to human maintainers (MEM).

## 1. Where things belong

| Mechanism | Holds | Source |
|---|---|---|
| Root `CLAUDE.md` (or `.claude/CLAUDE.md`) | Facts and rules needed every session: build/test/lint commands, layout, "always do X", gotchas | MEM: "Keep it to facts Claude should hold in every session: build commands, conventions, project layout, 'always do X' rules." |
| Nested `CLAUDE.md` in subdirs | Rules for that subtree. MEM says subdirectory CLAUDE.md and rules load on demand | MEM (managed-only table row) and BP |
| `.claude/rules/*.md` with `paths:` frontmatter | Rules for one part of the codebase, loaded only when matching files are touched. Example: `paths: ["src/api/**/*.ts"]` | BP "Scope rules to one part of the codebase"; MEM |
| Skills (`.claude/skills/<name>/SKILL.md`) | Multi-step procedures and checklists. Body loads only on use | SKILLS: "Create a skill when... a CLAUDE.md section has become a procedure rather than a fact." |
| Subagents (`.claude/agents/*.md`) | Isolated workers with restricted tools and their own model, e.g. a read-only reviewer. Commit them | SUB, BP |
| Hooks and settings (`.claude/settings.json`) | Anything that must happen every time, and permission deny/allow rules | BP, HOOKS |
| Slash commands | Now folded into skills; `.claude/commands/` still works. Use `disable-model-invocation: true` for side-effecting actions like `/deploy` | SKILLS |
| `AGENTS.md` | Claude Code reads it only when no CLAUDE.md exists. If both exist, only CLAUDE.md is read, so import it: `@AGENTS.md` | MEM, AGENTS.md section |

Sizes:
- CLAUDE.md: "target under 200 lines per CLAUDE.md file. Longer files consume more context and reduce adherence" (MEM).
- `@imports` do not cut context cost. Imported files load with the importer, up to 4 hops (MEM).
- SKILL.md: under 500 lines, with detail split into `reference.md`, `examples.md` and `scripts/` (SKILLS).
- The skill description plus `when_to_use` is truncated at 1,536 characters in the listing, so put the trigger first (SKILLS).
- Auto-memory `MEMORY.md`: first 200 lines or 25KB load (MEM).

Progressive disclosure is the central design idea:
- SKILLBLOG describes three levels: metadata, then body, then linked files. Scripts run without their code entering context.
- CTX recommends keeping lightweight references (paths, links) and retrieving just in time. It names Claude Code's hybrid of up-front CLAUDE.md plus glob/grep.
- Inference: a `docs/` folder is fine and even good, provided root CLAUDE.md only points to it. The agent pulls a doc when the task touches that area.

## 2. Amount: more is worse past a point

- Context rot: "As the token count in the context window grows, the model's ability to accurately recall information from it decreases" (CTX).
- BP: every CLAUDE.md line "takes a little of Claude's attention on every task, whether it's relevant or not."
- Ignored instructions: when Claude ignores a line, adding IMPORTANT "probably won't fix it". Either the file is too long or the rule belongs in a hook (BP). BP also says emphasis now mostly causes over-application.
- Staleness and conflict: "if two instructions contradict each other, Claude may pick one arbitrarily". Review CLAUDE.md, nested files and `.claude/rules/` periodically (MEM). `/doctor prompt-audit` finds instructions for older models, references to nonexistent files or commands, and contradictions. It proposes edits and changes nothing until you ask (MEM).
- Prompt altitude: avoid both brittle if-else rules and vague guidance. Start minimal and add instructions for observed failures. Prefer a few canonical examples over lists of edge cases (CTX).
- Add-an-entry triggers: Claude errs twice, a review catches something, you retype the same correction (MEM, "When to add to CLAUDE.md").
- Inference: an accurate, short CLAUDE.md plus a fast, trustworthy test command beats a 2,000-line architecture essay. Documentation that duplicates what the code or types already say is pure staleness risk. Code that is easy to read, tested and typed is itself the best agent documentation.

## 3. Format

- Markdown headers and bullets: "Organized sections are easier for Claude to follow than dense paragraphs" (MEM).
- Specific and verifiable, not vague. MEM's contrast: "API handlers live in `src/api/handlers/`" instead of "Keep files organized".
- Commands as bare commands, with rationale only where non-obvious. BP's example lists the typecheck command alone.
- Include what is misleading in the code: legacy patterns not to copy, directories that look unused but aren't (BP).
- Plain wording over shouting (BP, "What you can stop doing").
- Human and agent audiences:
  - MEM: block-level HTML comments (`<!-- maintainer notes -->`) are stripped before injection, so humans can leave notes at zero token cost.
  - TOOLS: write descriptions "as you would brief a new hire" and make implicit context explicit. The same applies to docs.
  - Inference: the format overlaps heavily, so one root README for humans plus a short CLAUDE.md that links to it is the usual split.
- JSON for machine-edited state. In HARNESS the feature list is JSON because the model "is less likely to overwrite it inappropriately than Markdown".

## 4. Feedback loops for autonomy

- BP's headline: "give it a check to run". CLAUDE.md should state the exact test, typecheck and lint commands, and how to run a single test file.
- Stop hook: exit code 2 sends Claude back to work until typecheck/tests pass. After eight consecutive blocks with no tool call, Claude Code overrides the block (BP).
- Deterministic vs advisory:
  - BP: "If something has to happen every time, make it a hook, a deny rule, or a managed setting. CLAUDE.md is for guidelines."
  - A PostToolUse hook runs the formatter after every Edit/Write. A PreToolUse hook blocks edits to protected paths such as `migrations/`.
  - Prompt and agent hooks use a model, so they are not deterministic. Use `command` hooks for real enforcement (BP).
  - Keep the enforced set small: "If you ever find yourself at forty of them, most are probably preferences" (BP).
- End-to-end checks matter more than unit tests alone. In HARNESS, Claude "often marked features complete after only unit tests or curl checks"; browser automation (Puppeteer MCP) "substantially improved" results. Claude Code also has `/verify`, which builds and runs the app (BP).
- Independent review: "a second session is also the easiest independent reviewer you can get" (BP). Tell the reviewer to skip style, because a reviewer asked for problems always finds something (BP).

## 5. Long-running and multi-session work

- Each session starts fresh. Persist state in files and git (MEM, HARNESS).
- HARNESS pattern:
  - An initializer session writes `init.sh`, a progress file and a git commit, plus a JSON feature list with every item initially failing.
  - Later sessions do one feature at a time. They start by reading progress and git log and running a smoke test, and end with a commit and a progress update.
  - Agents may flip only the `passes` field, and tests must never be edited or removed.
  - `init.sh` saves tokens that would go on working out how to run the app.
- Structured note-taking, such as NOTES.md or a to-do list persisted outside context, is recommended in CTX.
- Compaction summarises, and sub-agents return condensed 1-2k-token summaries (CTX).
- MAR: save the plan externally; hand off via memory; delegation briefs need "an objective, an output format, guidance on the tools and sources to use, and clear task boundaries". It also says that coding work, with its shared context and many dependencies, is currently a poor fit for heavy multi-agent setups. Cost is about 4x tokens for agents and 15x for multi-agent.
- BP: write a `SPEC.md` first and build from it in a fresh session. Use a second session as reviewer. Use worktrees for parallel sessions, with `.worktreeinclude` to copy gitignored files.
- Auto memory is machine-local, per repo, and shared across worktrees. It is not shared across machines or cloud (MEM). Inference: anything that must survive for other agents or machines has to be committed.
- Planner/implementer/reviewer: BP supports a fresh, read-only reviewer subagent (`tools: Read, Grep, Glob`) and a writer/reviewer split. HARNESS lists a dedicated testing or QA agent as an open question. Inference: for a small repo, a single implementer plus a fresh-context reviewer is enough.

## 6. Guardrails

- `deny` rules hold in every permission mode, including auto. Put "never" rules there or in hooks, because the auto-mode classifier "can be wrong" (BP).
- Example: `"deny": ["Read(./.env)", "Read(./secrets/**)"]` and `"ask": ["Bash(git push *)"]` (BP).
- Limits: a Read deny won't catch a script that opens the file. A WebFetch deny doesn't stop `curl`. Turn on the sandbox (`/sandbox`) for OS-level filesystem and network confinement (BP, SEC).
- SEC also recommends dev containers or the sandbox runtime for extra isolation, checking `/permissions` regularly, and a `ConfigChange` hook to audit settings changes. Network commands like `curl` are not auto-approved.
- Scope: committed `.claude/settings.json` applies to everyone. Its deny rules apply immediately and its allow rules wait for the trust dialog (BP).
- Deploys: use `disable-model-invocation: true` on deploy skills so only a human can invoke them (SKILLS), plus `ask` or `deny` on push and deploy commands.
- Cloud sessions reject branch deletions and non-branch pushes, and branch protection decides which branches can be updated (SEC).
- Skills can exfiltrate data or add vulnerabilities, so only install trusted ones (SKILLBLOG).
- Inference for Life-Board, which has live personal data and Docker Compose:
  - Deny reads of `.env`, the DB file and volumes.
  - Deny `docker compose down -v` and `docker volume rm`.
  - Deny writes to the production data directory.
  - Run agents against a seeded copy.

## 7. Self-improvement without rot

- MEM: update CLAUDE.md on the second repeated mistake, not speculatively. Treat it as the place for "what you'd otherwise re-explain".
- SKILLBLOG: "Have Claude capture successful approaches and common mistakes into the skill", and reflect when it goes off track. Build skills from observed failures, not guessed ones.
- Prune on a schedule: run `/doctor prompt-audit` (MEM). Delete preference-only hooks (BP).
- Auto memory handles Claude's own learnings, but it is per machine and unreviewed (MEM). Instructions that are team-binding belong in committed files.
- Subagent memory scope `project` is committable at `.claude/agent-memory/<name>/` (SUB).
- Review gates (inference, consistent with the above):
  - Treat changes to CLAUDE.md, `.claude/**` and hooks as ordinary PRs. Agents may propose them and humans approve them.
  - Add a deny rule or `ConfigChange` hook so agents can't silently loosen their own permissions.
  - Every rule should name the failure that justified it.
  - Prefer replacing a prose rule with a test or hook over adding more prose.

## Recommendations for a small FastAPI + React plugin-host repo (inference built on the above)

- Root `CLAUDE.md` of 60-120 lines: purpose in 3 lines, exact commands (API tests, web tests, lint, typecheck, `docker compose up`), layout map, plugin contract in 5 bullets, and gotchas.
- `.claude/rules/` with `paths:` for `api/**/*.py`, `web/**/*.{ts,tsx}` and `plugins/**`.
- `docs/` for human narrative (architecture, plugin authoring guide, ADRs). Link from CLAUDE.md; keep it out of always-loaded context.
- Skills: `add-plugin`, `add-migration`, `release/deploy` (with `disable-model-invocation: true`).
- One read-only `reviewer` subagent.
- Hooks: PostToolUse formatter/linter; Stop hook running fast tests and typecheck; PreToolUse block on data and migration paths.
- A fast `make check` (or equivalent) as the single verification entry point, plus a seeded dev database and an `init`-style script.
- A plugin contract test, so every plugin is validated automatically.

## Top 10 recommendations

1. Keep root CLAUDE.md under 200 lines, ideally about 100, and put only non-derivable facts in it (MEM, BP).
2. Make "how to verify" the first thing in CLAUDE.md: exact test, lint, typecheck and single-test commands (BP).
3. Enforce non-negotiables with hooks and deny rules, not prose: protected data paths, formatting, and a Stop hook that runs checks (BP, HOOKS).
4. Move area-specific rules to path-scoped `.claude/rules/`, and procedures to skills (MEM, SKILLS). Imports alone don't save context.
5. Use one Markdown format for humans and agents. Keep short agent rules in CLAUDE.md, longer human docs in `docs/` with pointers, and use HTML comments for maintainer notes (MEM). Inference: no separate dual-format doc set.
6. Build end-to-end verification (browser or API smoke tests), because unit tests alone let agents declare false success (HARNESS).
7. For multi-session work, keep a committed progress file, a JSON feature/task list with a `passes` flag, commit per task, and an `init` script (HARNESS).
8. Use a fresh-context, read-only reviewer subagent or second session before merge, and tell it to skip style (BP, SUB).
9. Lock down live data: deny `.env` and data volumes, ask on push, make deploy skills human-only, and turn on the sandbox or run in a dev container (BP, SKILLS, SEC).
10. Evolve instructions only from observed failures. Route changes to `.claude/` and CLAUDE.md through PR review, and audit periodically with `/doctor prompt-audit` (MEM, SKILLBLOG).
