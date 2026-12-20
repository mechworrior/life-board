## Summary

<!-- What changed and why, in a few lines. Link the milestone or issue. -->

## Definition of done (docs/WORKFLOW.md)

- [ ] `make check` is green; real output below
- [ ] New behaviour has a test shown failing first (or a mutant shown surviving, then killed)
- [ ] `make api-client` run and committed if models or routes changed
- [ ] Migrations: new revision only; `make release-migrations` run, `released.txt` line and `SCHEMA_HEAD` (`api/lifeboard/core/db.py`) committed in this PR
- [ ] `docs/adr/` or `AGENTS.md` updated if a decision or rule changed
- [ ] `docs/ROADMAP.md` status updated if this completes a milestone
- [ ] No new dependency or plugin-contract change without Tony
- [ ] Adversarial review loop run; last round has no blocker or should-fix

## Gate output

```text
<paste the tail of each `make check` step: pytest, vitest, api-client-check, build, e2e>
```

## Red-first evidence

<!-- Test names, the failure before the change, the pass after. Or the surviving then killed mutant. -->

## Decisions for Tony

<!-- Question, recommendation, what is implemented meanwhile. "None" if none. -->

## Not done / skipped

<!-- Item and reason. "None" if none. -->

## Follow-ups

<!-- Known nits and open work not fixed in this PR. "None" if none. -->
