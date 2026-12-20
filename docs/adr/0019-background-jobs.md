# 0019. Background jobs: an optional list on the plugin, one thread per job

- Status: accepted
- Date: 2026-12-20
- Enforced by: `validate_plugins` (`api/lifeboard/core/registry.py`) and `api/tests/test_jobs.py`; Library's retry in `api/tests/library/test_library_retry_job.py`, the GitHub refresh in `api/tests/github/test_github_refresh.py`.
- Source: accepted under the 2026-12-20 handoff's contract rule, which allows contract changes a milestone needs, with an ADR. `docs/ROADMAP.md`, M7 ("cached for the home screens").

This changes the plugin contract (`api/lifeboard/core/plugin.py`). Tony can still reverse it on return.

## Context
- The GitHub plugin has to fetch on a timer, so that no page or summary waits for GitHub.
- Library already had a daily loop of its own, started by its router and running on the app's event loop. There a job that blocks stops every request.

## Decision
- A plugin may have `jobs: list[Job]` (`HasJobs`). A `Job` is a `name`, an `async def run()`, an `interval` and a `first_delay`, both in seconds. Startup refuses a bad or repeated name, a `run` that is not `async def`, and times that are not above zero (`first_delay` may be zero) or over 30 days.
- Each job gets one daemon thread (`api/lifeboard/core/jobs.py`). It waits `first_delay`, runs, waits `interval`, and runs again. So a job never overlaps itself, and one that blocks or hangs stops only itself.
- A run that raises is logged as `<plugin> <job> failed`, and the next one still happens. Each run has an event loop of its own, as with `asyncio.run`: tasks it leaves behind are cancelled when it ends, and nothing a run does to its tasks can end the job.
- When the app stops, every job is cancelled and gets 5 seconds in total to clean up. A thread that is still busy is left behind, with a warning; as a daemon it does not keep the process alive.
- The interval counts from the end of a run, as Library's loop did. Library's retry keeps its times (5 minutes after the start, then daily) and its log lines.
- `run()` takes no arguments. It opens its own session and puts its own limit on every wait.

## Rejected
- APScheduler or a similar package: a new dependency for a loop of a few lines.
- All jobs on the app's event loop: a blocking job would stop every request.
- A deadline in the core: a blocked thread cannot be killed, so the job would still not run again. A job knows its own limits better.
- Cron-like times and a stored "last run": neither job needs them. After a restart a job simply runs again.

## Consequences
- A job must be safe to run at any time, also twice in a short while (after a restart).
- Two processes of the app would each run the jobs. The app runs as one process.
