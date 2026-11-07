# 0013. Agent-first repo structure

- Status: accepted
- Date: 2026-11-05
- Enforced by: `api/tests/test_docs.py` (CLAUDE.md files import AGENTS.md, AGENTS.md at most 200 lines, named paths exist), `api/tests/test_architecture.py`, `web/shell/src/architecture.test.ts`, `.claude/settings.json`, review.
- Source: Tony, 2026-11-05 (plan approval) and 2026-11-07.

## Context
- ETH Zurich, "Evaluating AGENTS.md" (ICLR 2026, https://arxiv.org/abs/2602.11988): context files did not generally raise task success and raised cost by over 20%. LLM-written files made results slightly worse; short developer-written files stating non-obvious requirements helped by up to about 4%.
- Anthropic: keep each CLAUDE.md under about 200 lines, because longer files reduce adherence (https://code.claude.com/docs/en/memory). "If something has to happen every time, make it a hook, a deny rule, or a managed setting. CLAUDE.md is for guidelines." (https://code.claude.com/docs/en/best-practices).
- OpenAI: one big AGENTS.md failed; a roughly 100-line table of contents pointing into `docs/` worked (https://openai.com/index/harness-engineering/; the research notes quote search excerpts because the fetch was blocked).

## Decision
- A short hand-written `AGENTS.md` is the single agent entry point.
- Every `CLAUDE.md` (root, `api/`, `web/`) only imports its `AGENTS.md` with `@AGENTS.md`.
- Rules are enforced by tests, lint and hooks rather than prose.
- One Markdown doc set serves humans and agents: `README.md`, `AGENTS.md`, `docs/`.
- Decisions are ADRs in `docs/adr/`; the review loop lives in `docs/WORKFLOW.md`.

## Rejected
- Copious documentation or one long context file: the evidence above shows no success gain and higher cost.
- Parallel human and agent doc sets: two prose sets drift apart.

## Consequences
- Add a rule to `AGENTS.md` only after an observed failure, and name it in a `failure` comment. Prefer a test to prose.
- Changes to `AGENTS.md` or `.claude/` go through a reviewed PR. CODEOWNERS is advisory on this plan; the real gate is CI plus Tony's merge (decided by Tony, 2026-11-07).
- Research snapshot: [plan](../research/agent-first/plan.md), [Claude guidance](../research/agent-first/claude-guidance.md), [ecosystem](../research/agent-first/ecosystem.md).
