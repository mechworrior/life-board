> Research snapshot, 2026-11-05; the binding decision is [ADR 0013](../../adr/0013-agent-first-repo-structure.md).

# 02 - Ecosystem research: documentation for agent-maintained repos

Scope: non-Anthropic ecosystem. "Evidence" means a measurement or primary source. "Opinion" means practitioner advice. Several sources below are secondary blogs; those are flagged. Nothing in the life-board repo was touched.

## Short answer to Tony's questions
- Copious documentation? No. The only controlled study found that more context files do not raise task success and cost 20%+ more.
- Right docs in the right places? Yes. Put in agent context only what the agent cannot discover from the code, and enforce the rest mechanically.
- Human-readable? One set of Markdown files in the repo serves both, with a thin agent entry point that links into it. Do not maintain two parallel doc sets.

## 1. Agent instruction files
**AGENTS.md** (evidence, primary: https://agents.md)
- Plain Markdown, no required fields. Typical sections: overview, build/test commands, code style, testing, security, PR rules.
- Nested files are allowed. The nearest one to the edited file wins, and the user's chat prompt overrides all. OpenAI's main repo reportedly has 88.
- Claims over 60k open-source projects and about 23 supported tools (Codex, Cursor, Copilot agent, Gemini CLI, Aider, opencode, Amp, Factory, Zed, Devin and others). Stewarded by the Agentic AI Foundation under the Linux Foundation. The page does not mention CLAUDE.md.

**Coexisting with CLAUDE.md** (opinion, secondary blogs: https://travis.media/blog/claude-md-import-agents-md, https://wmedia.es/en/tips/claude-code-agents-md-import-symlink, https://unabyss.com/blog/agents-md-vs-claude-md)
- Claude Code reads CLAUDE.md, not AGENTS.md. Common pattern: AGENTS.md as the single source, with a CLAUDE.md containing `@AGENTS.md` plus any Claude-only notes.
- Symlink (`ln -s AGENTS.md CLAUDE.md`) works but needs Developer Mode or admin on Windows, and one source says Claude's edit tools refuse to write through symlinks. Tony is on Windows, so prefer the import.
- Import-depth limits were reported inconsistently (4 vs 5). Verify against Anthropic docs (other researcher's scope).
- opencode reads CLAUDE.md only as a fallback when AGENTS.md is absent, and does not parse `@file` inside AGENTS.md; it has an `instructions` config for extra files (https://opencode.ai/docs/rules/). So keep `@` imports only in CLAUDE.md; AGENTS.md must stay self-contained or use plain "read docs/X.md" links.

**Codex** (https://developers.openai.com/codex/guides/agents-md): per directory it picks `AGENTS.override.md`, then `AGENTS.md`, then configured fallbacks. Default cap 32 KiB. A GitHub issue (https://github.com/openai/codex/issues/36371) says the docs describe the cap inconsistently and the code applies it cumulatively across the chain. Truncation is a real failure mode for long files.

**Cursor** (secondary: https://morphllm.com/cursor-mdc-rules): `.cursor/rules/*.mdc` with frontmatter `description`, `globs`, `alwaysApply`. Four modes: always, auto-attach by glob, agent-requested by description, manual. Plain `.md` there is manual-only. `.cursorrules` is deprecated.

**GitHub Copilot** (https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions): `.github/copilot-instructions.md` for repo-wide rules; `.github/instructions/*.instructions.md` with `applyTo` globs for path-specific ones. The Copilot agent also honours nested AGENTS.md (nearest wins), or a root CLAUDE.md/GEMINI.md. Only size advice: generated instructions under about 2 pages.

Takeaway: all tools converged on "a Markdown file, scoped by directory or glob". Path scoping (Cursor globs, Copilot applyTo, nested AGENTS.md) is the shared answer to "do not load frontend rules when editing the API".

## 2. llms.txt
- Evidence (secondary, SEO-vendor write-ups, loosely sourced): AI search crawlers almost never fetch it. Cited figures: 84 requests in 62,100 AI bot visits, and 97% of files with zero requests in a 137k-domain Ahrefs analysis (https://www.optimizely.com/field-notes/articles/does-llms-txt-work/). I could not verify the primary reports.
- The few real consumers are coding tools reading third-party docs sites. No major provider documents formal support.
- Verdict for in-repo use: low value. An agent in a repo has a filesystem and grep. A short "docs map" section in AGENTS.md (or docs/README.md) does the same job. Skip llms.txt unless life-board publishes docs on the web.

## 3. Human-doc frameworks and agents
**ADRs** (opinion, practitioner blogs; strongest fit). Decisions are what code cannot tell an agent.
- Agents lack memory and infer intent from code, so decision records supply the "why" (https://www.oreilly.com/radar/?p=19867, https://duncandavidson.com/agents-love-decisions).
- Reported failure mode: an agent preserved an obsolete abstraction because an ADR still said "mandatory". Fix: state status rules in AGENTS.md. Accepted is binding, proposed is non-binding, superseded is historical. If a task conflicts with an accepted ADR, stop and propose a change.
- MADR is recommended for its light structure (https://codex.danielvaughan.com/2026/04/28/codex-cli-architecture-decision-records-adr-automated-governance/). Vercel publishes an ADR skill (https://mcpservers.org/agent-skills/vercel/adr-skill).
- For a small repo: a short ADR (context, decision, consequences, status) plus a one-file index.

**Diataxis** (opinion, secondary: https://pasqualepillitteri.it/news/5527/diataxis-framework-documentazione-ai): tutorial / how-to / reference / explanation. The argument is that one-purpose pages are easier to retrieve and load selectively. I found no evaluation showing it improves agent performance. Use it lightly: separate "how to add a plugin" (how-to) from the plugin contract (reference) from "why plugins are isolated" (ADR/explanation). Do not build a four-folder tree for a personal project.

**Docs-as-code, C4, runbooks**: no agent-specific evidence found. Reasonable and cheap: docs in the repo, reviewed in PRs, one ARCHITECTURE.md (C4 level 1-2 in Mermaid), one short runbook for Docker Compose operation.

## 4. Evidence: volume vs performance
- **ETH Zurich / LogicStar, "Evaluating AGENTS.md"** (arXiv 2602.11988, ICLR 2026; https://arxiv.org/abs/2602.11988; summary https://www.themoonlight.io/review/evaluating-agentsmd-are-repository-level-context-files-helpful-for-coding-agents). Evidence:
  - Context files did not generally improve success and raised inference cost over 20% on average, across LLMs and agents.
  - LLM-generated files lowered success about 0.5% (SWE-bench Lite) and 2% (AgentBench). Developer-written files gave up to about 4% gain.
  - Agents obey the files (more exploration, more testing), but repo overviews did not reduce steps to reach relevant files.
  - With existing docs removed, generated files helped, so they largely duplicate docs.
  - Authors advise human-written, minimal requirements; non-standard practices are the useful part. Caveat: mostly Python, test-suite correctness only. Secondary summaries differ on exact figures; check the paper.
- **Context rot** (Chroma, 18 models; secondary: https://www.zenml.io/llmops-database/context-rot-evaluating-llm-performance-degradation-with-increasing-input-tokens): all models degrade as input grows, and distractors hurt. Blog "cliff" numbers are unverified.
- **IFScale** (https://arxiv.org/html/2507.11538v1): 20 models, 10 to 500 simultaneous instructions; best frontier models about 68% accuracy at 500, with bias toward earlier instructions. Keyword task, so only loosely transferable.
- **Lost in the Middle** (Liu et al. 2023): position effect. I could not retrieve the primary source; the often-quoted 30% drop is unverified.
- Interpretation (mine): every always-loaded line competes with the task and costs tokens every session. Keep always-loaded context small and make the rest load on demand.

## 5. Teams running agent-maintained codebases
- **OpenAI harness engineering** (Feb 2026, https://openai.com/index/harness-engineering/; my fetch was blocked, details are from search excerpts quoting the post):
  - "One big AGENTS.md" failed: it crowds out the task and rots. They use roughly 100 lines as a table of contents pointing into a `docs/` tree treated as the system of record.
  - Layout: AGENTS.md, ARCHITECTURE.md, docs/ with design-docs, exec-plans, generated, product-specs, references, plus QUALITY_SCORE.md, RELIABILITY.md, SECURITY.md.
  - A single blob cannot be checked mechanically (coverage, freshness, ownership, cross-links), so drift is inevitable.
  - Knowledge in chat or Google Docs is invisible to the agent.
  - Doc-gardening agents and golden-path examples are also associated with this approach in secondary write-ups; I did not confirm them in the primary text.
- **Factory** (https://www.factory.ai/using-linters-to-direct-agents, https://www.factory.ai/agents-md): AGENTS.md states intent; linters enforce the law. Their Agent Readiness model checks linter config, enforced module boundaries, documented build commands.
- **Simon Willison** (https://simonwillison.net/2026/feb/23/agentic-engineering-patterns): red/green TDD and running tests first make agents more reliable. Claims about him hoarding AGENTS.md and skills come from secondary summaries.
- **Sourcegraph/Amp, Aider CONVENTIONS.md**: my searches found nothing specific. Aider can load AGENTS.md via `read:` in `.aider.conf.yml` (agents.md).

## 6. Machine-checkable contracts as docs
- A Thoughtworks-style field report lists dependency-cruiser as a deterministic layering check (https://news.lavx.hu/article/maintainability-sensors-for-coding-agents-a-pragmatic-field-report). One practitioner measured 12% wrong-direction dependencies across 25 agent-built backends, falling to 0% with a checker in the loop (single author, opinion-grade; surfaced via search, not independently fetched).
- Tools: import-linter (Python), dependency-cruiser (TS), archagent which generates both from a Markdown invariants table (https://pypi.org/project/archagent/0.3.0/).
- FastAPI's OpenAPI is free, always-fresh reference docs. Typed Pydantic/SQLModel schemas plus generated TS types make API drift a compile error.
- Doc freshness: no standard tool found. A small CI script that fails when a doc references a path, command or env var that no longer exists is cheap and matches OpenAI's "mechanical checks" point.

## 7. One doc set or two?
- Evidence: none directly compares. The ETH result suggests agents gain little from duplicated prose that already exists in README/docs.
- Practice: AGENTS.md is explicitly "README for agents" (agents.md); OpenAI's pattern is a thin file pointing to the same docs humans read.
- For two sets: README stays friendly, agent file stays terse and command-focused. Against: two prose sets drift, double maintenance. Resolution: two entry points, one body of docs, plus generated reference.

## Recommended layout for a small FastAPI + React plugin host
`AGENTS.md` (under 100 lines), `CLAUDE.md` (`@AGENTS.md` only), `README.md` (human intro), `docs/ARCHITECTURE.md`, `docs/adr/`, `docs/runbook.md`, `docs/plugins.md` (how to add a plugin), one reference plugin as golden path.

## Top 10 recommendations
1. Make AGENTS.md the single agent entry file, about 100 lines: commands, layout map, non-obvious conventions, links (harness engineering plus the ETH study).
2. Create CLAUDE.md containing `@AGENTS.md` (not a symlink on Windows). Keep AGENTS.md free of `@` imports for opencode and Codex.
3. Include only what cannot be inferred from code: exact test/lint/run commands, plugin contract, gotchas. Drop repo tours and generic style advice.
4. Write MADR-lite ADRs for non-obvious decisions (plugin isolation, DB, auth), with status rules stated in AGENTS.md.
5. Keep one reference plugin as the golden path and point the "add a plugin" how-to at it.
6. Enforce rules mechanically: ruff and eslint, import-linter contracts (plugins may not import each other or core internals), and a test that every plugin satisfies the manifest schema.
7. Lean on generated docs: FastAPI OpenAPI plus generated TS client types, checked in CI so drift fails.
8. Add a doc-freshness CI script and one `make check` command agents run before finishing.
9. Scope with nested `api/AGENTS.md` and `web/AGENTS.md` instead of growing the root file.
10. Keep one body of docs for humans and agents. Add exec-plan files only for multi-session work, a doc-gardening agent later, and prune AGENTS.md lines that never change agent behaviour.
