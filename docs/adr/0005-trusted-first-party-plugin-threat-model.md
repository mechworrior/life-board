# 0005. Trusted first-party plugin threat model

- Status: accepted
- Date: 2026-11-05
- Enforced by: review only
- Source: approved review-loop note (calibration rule, PR #1 rounds 3-5); repo audit section 4 (not kept in the repo; threat-model drift); commit `5cd573c`; `api/lifeboard/plugins/README.md`.

## Context
- Plugins are Python packages in `api/lifeboard/plugins/` that run in-process with the server's privileges; the owner writes or approves each one.
- On PR #1, review rounds 3 to 5 produced "blockers" that needed deliberately hostile plugin code, and led to the thread-per-call summary engine (`5cd573c`).
- The calibration rule was recorded afterwards in the adversarial-review notes; it was not in the repo.

## Decision
- Plugins are trusted first-party code. Plugin isolation guards against honest bugs; it is not a security boundary.
- A finding that needs a deliberately hostile plugin is at most a nit.
- A plausible honest plugin bug that takes the whole server down (hang, crash, unbounded growth) is a real finding.
- Reviewer briefs state this threat model and rate severity against it.

## Rejected
None recorded.

## Consequences
- Plugin rules in `api/lifeboard/plugins/README.md` are written for honest mistakes, for example a timeout on every blocking call.
