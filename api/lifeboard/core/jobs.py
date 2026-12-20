"""Runs the plugins' background jobs (ADR 0019).

Each job has a daemon thread, which waits, runs the job, and waits again. So a job can't overlap
itself, and one that fails, blocks or hangs holds up nobody else. Every run gets an event loop of
its own, as asyncio.run gives: whatever a run leaves behind ends with it.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager

from lifeboard.core.plugin import HasJobs, Job, ServerPlugin

logger = logging.getLogger(__name__)

# How long shutdown waits, for all jobs together, before it leaves the threads behind.
STOP_TIMEOUT_S = 5.0

Wait = Callable[[threading.Event, float], object]
WAIT: Wait = threading.Event.wait  # until the app stops, or so many seconds; tests fake it


class _Runner:
    """One job on its own thread."""

    def __init__(self, plugin_id: str, job: Job, wait: Wait) -> None:
        self._label = f"{plugin_id} {job.name}"
        self._job = job
        self._wait = wait
        self._stop = threading.Event()
        self._running: tuple[asyncio.AbstractEventLoop, asyncio.Task[None]] | None = None
        name = f"job-{plugin_id}-{job.name}"
        self.thread = threading.Thread(target=self._repeat, name=name, daemon=True)

    def _repeat(self) -> None:
        self._wait(self._stop, self._job.first_delay)
        while not self._stop.is_set():
            self._run_once()
            self._wait(self._stop, self._job.interval)

    def _run_once(self) -> None:
        try:
            # Not inside _main: a SystemExit in a child task skips the main task and comes out here.
            with asyncio.Runner() as runner:
                runner.run(self._main())
        except BaseException as exc:
            if not (self._stop.is_set() and isinstance(exc, asyncio.CancelledError)):
                logger.exception("%s failed", self._label)

    async def _main(self) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._running = asyncio.get_running_loop(), task
        if not self._stop.is_set():  # checked after _running is set; stop() does the reverse
            await self._job.run()

    def stop(self) -> None:
        self._stop.set()
        if self._running:
            loop, task = self._running
            with contextlib.suppress(RuntimeError):  # that run is over and its loop closed
                loop.call_soon_threadsafe(task.cancel)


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
    plugins: Sequence[ServerPlugin], wait: Wait | None = None
) -> AsyncIterator[None]:
    """Run every plugin's jobs until the block ends."""
    runners = [
        _Runner(plugin.id, job, wait or WAIT)
        for plugin in plugins
        if isinstance(plugin, HasJobs)
        for job in plugin.jobs
    ]
    started: list[_Runner] = []
    try:
        for runner in runners:
            runner.thread.start()
            started.append(runner)
        yield
    finally:
        await asyncio.to_thread(_stop, started)
