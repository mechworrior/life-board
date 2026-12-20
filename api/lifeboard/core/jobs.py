"""Runs the plugins' background jobs (ADR 0019).

Each job has a daemon thread with its own event loop, which waits, runs the job, and waits again.
So a job can't overlap itself, and one that fails, blocks or hangs holds up nobody else.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager

from lifeboard.core.plugin import HasJobs, Job, ServerPlugin

logger = logging.getLogger(__name__)

# How long shutdown waits, for all jobs together, before it leaves the threads behind.
STOP_TIMEOUT_S = 5.0

Sleep = Callable[[float], Awaitable[object]]
SLEEP: Sleep = asyncio.sleep  # tests put a fake clock here


class _Runner:
    """One job on its own thread."""

    def __init__(self, plugin_id: str, job: Job, sleep: Sleep) -> None:
        self._label = f"{plugin_id} {job.name}"
        self._job = job
        self._sleep = sleep
        self._stopping = False  # a flag too: a blocked run can finish before the cancel arrives
        self._loop = asyncio.new_event_loop()
        self._task = self._loop.create_task(self._repeat())
        name = f"job-{plugin_id}-{job.name}"
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)

    async def _repeat(self) -> None:
        await self._sleep(self._job.first_delay)
        while True:
            try:
                await self._job.run()
            except BaseException:  # SystemExit too: it must not end the thread
                if self._stopping:
                    raise
                logger.exception("%s failed", self._label)
            if self._stopping:  # it was told to stop and finished its run instead
                return
            await self._sleep(self._job.interval)

    def _run(self) -> None:
        try:
            with contextlib.suppress(asyncio.CancelledError):
                self._loop.run_until_complete(self._task)
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        finally:
            self._loop.close()

    def stop(self) -> None:
        self._stopping = True
        with contextlib.suppress(RuntimeError):  # its loop is closed already
            self._loop.call_soon_threadsafe(self._task.cancel)


def _stop(runners: list[_Runner]) -> None:
    for runner in runners:
        runner.stop()
    give_up = time.monotonic() + STOP_TIMEOUT_S
    for runner in runners:
        runner.thread.join(max(0.0, give_up - time.monotonic()))
        if runner.thread.is_alive():
            logger.warning("%s did not stop in time", runner.thread.name)


@asynccontextmanager
async def run_jobs(
    plugins: Sequence[ServerPlugin], sleep: Sleep | None = None
) -> AsyncIterator[None]:
    """Run every plugin's jobs until the block ends."""
    runners = [
        _Runner(plugin.id, job, sleep or SLEEP)
        for plugin in plugins
        if isinstance(plugin, HasJobs)
        for job in plugin.jobs
    ]
    for runner in runners:
        runner.thread.start()
    try:
        yield
    finally:
        await asyncio.to_thread(_stop, runners)
