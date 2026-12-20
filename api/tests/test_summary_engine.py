import contextlib
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from lifeboard.core import plugin_routes
from lifeboard.core.auth import SESSION_COOKIE
from lifeboard.core.db import get_engine, summary_connections
from lifeboard.core.plugin import Ctx, DateRange, Summary
from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests import fakes
from tests.clients import auth_client, session_cookie
from tests.fakes import FakePlugin

API_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    """Event a hung plugin waits on; set in teardown so no thread outlives the test."""
    event = threading.Event()
    yield event
    event.set()


def _hang_on(event: threading.Event):
    async def hang(_: DateRange) -> Summary:
        event.wait()
        return Summary(metrics={})

    return hang


def _until(check, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return check()


# T1: BaseException from a plugin is an ordinary failure.


@pytest.mark.parametrize(
    "exc",
    [lambda: SystemExit(0), KeyboardInterrupt, GeneratorExit],
    ids=["SystemExit", "KeyboardInterrupt", "GeneratorExit"],
)
def test_base_exception_is_failed(exc) -> None:
    async def boom(_: DateRange) -> Summary:
        raise exc()

    client = auth_client(create_app([FakePlugin("good"), FakePlugin("bad", handler=boom)]))
    for _ in range(2):
        response = client.get("/api/summaries")
        assert response.status_code == 200
        results = response.json()["results"]
        assert results["good"]["status"] == "ok"
        assert results["bad"] == {"status": "error", "kind": "failed", "error": "Summary failed"}
    assert client.get("/api/health").json() == {"status": "ok"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, response.read().decode()


@pytest.mark.parametrize(
    ("factory", "kind"),
    [
        ("system_exit_app", "failed"),
        ("computed_interrupt_app", "invalid"),
        # Their str()/repr() never returns: logging must not format them (deadline is 1s).
        ("hanging_str_app", "failed"),
        ("hanging_repr_app", "invalid"),
    ],
)
def test_bad_plugin_does_not_stop_uvicorn(data_dir: Path, factory: str, kind: str) -> None:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    # Same DATA_DIR as the server: tables plus a session it accepts (secrets come from env).
    session = {"Cookie": f"{SESSION_COOKIE}={session_cookie()}"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", f"tests.fakes:{factory}", "--factory"]
        + ["--port", str(port), "--log-level", "warning"],
        cwd=API_DIR,
        env={**os.environ, "DATA_DIR": str(data_dir)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:

        def up() -> bool:
            try:
                return _get(f"{base}/api/health")[0] == 200
            except OSError:
                return False

        assert _until(up, timeout=60), "uvicorn did not start"
        for _ in range(2):
            # The plugin's deadline is 1 s; a response that waited for the hung call or its
            # log formatting would never come, which _get's timeout reports.
            status, body = _get(f"{base}/api/summaries", session)
            assert status == 200
            assert f'"kind":"{kind}"' in body
            assert '"good":{"status":"ok"' in body
            assert _get(f"{base}/api/health") == (200, '{"status":"ok"}')
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=30)


@pytest.fixture
def release_hang() -> Iterator[None]:
    fakes.HANG.clear()
    yield
    fakes.HANG.set()


@pytest.mark.parametrize(
    ("handler", "kind", "error", "frame"),
    [
        (fakes.raise_hanging_str, "failed", "HangingStrError", "raise_hanging_str"),
        (fakes.return_hanging_repr, "invalid", "ValidationError", "_plain"),
    ],
)
def test_log_names_the_error_without_formatting_it(
    release_hang: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    handler,
    kind: str,
    error: str,
    frame: str,
) -> None:
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 5.0)
    caplog.set_level(logging.WARNING, logger="lifeboard")
    client = auth_client(create_app([FakePlugin("aa", handler=handler)]))
    out: list[str] = []
    thread = threading.Thread(
        target=lambda: out.append(client.get("/api/summaries").json()["results"]["aa"]["kind"]),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=30)
    assert out == [kind]
    # The future settles before the log call, so wait for the record.
    assert _until(lambda: any(r.name == plugin_routes.__name__ for r in caplog.records))
    [record] = [r for r in caplog.records if r.name == plugin_routes.__name__]
    assert record.levelno == logging.ERROR
    assert record.exc_info is None
    message = record.getMessage()
    assert f"plugin aa: {error}" in message
    assert f", in {frame}\n" in message
    assert "hanging str" not in message
    assert "hanging repr" not in message


# T2: at most one call in flight per plugin.


def test_hung_plugin_reports_busy_until_it_ends(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.2)
    calls = 0

    async def stalls_once(_: DateRange) -> Summary:
        # A healthy plugin that once runs past the 0.2 s that `hung` gets, as a loaded CI
        # runner can make any plugin do.
        nonlocal calls
        calls += 1
        if calls == 2:
            time.sleep(0.3)
        return Summary(metrics={})

    real_acquire = plugin_routes._acquire

    def acquire(plugin, *args):
        # The 0.2 s timeout is for `hung`; `good` gets a deadline no stall can reach, so the
        # test asserts only that `hung` never blocks or busies it.
        call, started, others = real_acquire(plugin, *args)
        if plugin.id == "good" and started:
            call.started += 10
        return call, started, others

    monkeypatch.setattr(plugin_routes, "_acquire", acquire)
    client = auth_client(
        create_app(
            [FakePlugin("good", handler=stalls_once), FakePlugin("hung", handler=_hang_on(gate))]
        )
    )
    caplog.set_level(logging.WARNING, logger=plugin_routes.__name__)
    kinds = []
    for _ in range(40):
        results = client.get("/api/summaries").json()["results"]
        assert results["good"]["status"] == "ok"
        kinds.append(results["hung"]["kind"])
    assert kinds == ["timeout"] + ["busy"] * 39
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("timed out" in m and "hung" in m for m in messages)
    assert sum("still running" in m and "hung" in m for m in messages) == 39

    gate.set()
    assert _until(lambda: "hung" not in plugin_routes._inflight)
    assert client.get("/api/summaries").json()["results"]["hung"]["status"] == "ok"


# T3: a hung summary thread does not block interpreter exit.


def test_hung_summary_does_not_block_exit(data_dir: Path) -> None:
    script = """
import threading, time
from lifeboard.core import plugin_routes
from lifeboard.core.plugin import Summary
from lifeboard.main import create_app
from tests.clients import auth_client
from tests.fakes import FakePlugin

async def hang(_):
    threading.Event().wait()
    return Summary(metrics={})

plugin_routes.SUMMARY_TIMEOUT_S = 0.2
app = create_app([FakePlugin("hung", handler=hang)])
kind = auth_client(app).get("/api/summaries").json()["results"]["hung"]["kind"]
print(kind, time.time(), flush=True)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=API_DIR,
        env={**os.environ, "DATA_DIR": str(data_dir)},
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        out, _ = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("interpreter did not exit")
    exited = time.time()
    kind, printed = out.split()
    assert kind == "timeout"
    assert exited - float(printed) < 20


# T4: summaries are read-only and clean up their session.


@pytest.fixture
def probe_table() -> None:
    with get_engine().begin() as conn:
        conn.execute(text("create table probe (id integer primary key)"))


def test_summary_write_fails(probe_table: None) -> None:
    async def writer(ctx: Ctx) -> Summary:
        ctx.session.execute(text("insert into probe values (1)"))
        ctx.session.commit()
        return Summary(metrics={})

    results = auth_client(create_app([FakePlugin("aa", ctx_handler=writer)])).get("/api/summaries")
    assert results.json()["results"]["aa"]["kind"] == "failed"
    with get_engine().connect() as conn:
        assert conn.execute(text("select count(*) from probe")).scalar() == 0


def test_hung_reader_does_not_block_writer(
    probe_table: None, monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    entered = threading.Event()

    with get_engine().begin() as conn:
        conn.execute(text("insert into probe values (1), (2), (3)"))

    async def reader(ctx: Ctx) -> Summary:
        rows = ctx.session.execute(text("select id from probe"))
        rows.fetchone()  # statement still open: holds a read lock while it hangs
        with contextlib.suppress(Exception):
            ctx.session.execute(text("insert into probe values (9)"))
        entered.set()
        gate.wait()
        return Summary(metrics={})

    # The reader must be hung with its statement open before the deadline interrupts it.
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 1.0)
    results = auth_client(create_app([FakePlugin("aa", ctx_handler=reader)])).get("/api/summaries")
    assert results.json()["results"]["aa"]["kind"] == "timeout"
    assert entered.wait(30)

    engine = create_engine(
        get_settings().database_url, poolclass=NullPool, connect_args={"timeout": 1}
    )
    try:
        with Session(engine) as session:
            session.execute(text("insert into probe values (4)"))
            session.commit()
    finally:
        engine.dispose()
    with get_engine().connect() as conn:
        assert conn.execute(text("select count(*) from probe")).scalar() == 4


def test_hung_query_is_interrupted_at_the_deadline(
    probe_table: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A reader that never finishes pins the WAL, which then grows without bound.
    endless = (
        "with recursive c(x) as (select 1 union all select x + 1 from c) "
        "select count(*) from c, probe"
    )
    entered = threading.Event()

    async def reader(ctx: Ctx) -> Summary:
        entered.set()
        ctx.session.execute(text(endless)).scalar()
        return Summary(metrics={})

    with get_engine().begin() as conn:
        conn.execute(text("insert into probe values (1)"))
    writer = sqlite3.connect(get_settings().data_dir / "lifeboard.db", timeout=0)
    writer.isolation_level = None

    def checkpoint_busy() -> int:
        writer.execute("insert into probe (id) values (null)")
        return writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]

    # Long enough for the control below to see the pinned WAL before the deadline ends it.
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 2.0)
    caplog.set_level(logging.WARNING, logger="lifeboard")
    client = auth_client(create_app([FakePlugin("aa", ctx_handler=reader)]))
    out: list[str] = []
    request = threading.Thread(
        target=lambda: out.append(client.get("/api/summaries").json()["results"]["aa"]["kind"])
    )
    try:
        request.start()
        assert entered.wait(30)
        assert _until(lambda: checkpoint_busy() == 1, 30)  # control: the reader pins the WAL
        request.join(timeout=30)
        assert out == ["timeout"]
        assert _until(lambda: "aa" not in plugin_routes._inflight, 30)
        assert checkpoint_busy() == 0
        late = "summary failed for plugin aa after its deadline: OperationalError\n"
        assert _until(lambda: any(r.getMessage().startswith(late) for r in caplog.records))
    finally:
        writer.close()


_ENDLESS = "with recursive c(x) as (select 1 union all select x + 1 from c) select count(*) from c"


def test_busy_request_interrupts_a_query_started_after_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second = threading.Event()

    async def stubborn(ctx: Ctx) -> Summary:
        with contextlib.suppress(Exception):
            ctx.session.execute(text(_ENDLESS)).scalar()  # interrupted at the deadline
        ctx.session.rollback()
        second.set()
        with contextlib.suppress(Exception):
            ctx.session.execute(text(_ENDLESS)).scalar()  # only a later request ends this one
        return Summary(metrics={})

    # The first query must be running when the deadline interrupts it.
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 1.0)
    client = auth_client(create_app([FakePlugin("aa", ctx_handler=stubborn)]))

    def busy() -> str:
        return client.get("/api/summaries").json()["results"]["aa"]["kind"]

    try:
        assert busy() == "timeout"
        assert second.wait(30)
        time.sleep(0.2)  # the second query is running
        assert "aa" in plugin_routes._inflight  # control: it does not end by itself
        assert busy() == "busy"
        # A busy request interrupts the query. If it came before the second query had really
        # begun, the next one does: the call still ends only through a request's interrupt.
        for _ in range(50):
            if _until(lambda: "aa" not in plugin_routes._inflight, timeout=0.3):
                break
            assert busy() == "busy"
        assert "aa" not in plugin_routes._inflight
    finally:
        # Release the thread whatever happened above.
        for _ in range(100):
            calls = list(plugin_routes._inflight.get("aa", {}).values())
            if not calls:
                break
            for call in calls:
                call.connections.interrupt()
            time.sleep(0.02)


def test_closed_connections_leave_the_call() -> None:
    async def read(ctx: Ctx) -> Summary:
        ctx.session.execute(text("select 1"))
        connections = summary_connections.get()
        return Summary(metrics={"open": len(connections._open) if connections else -1})

    window = DateRange(start=datetime(2026, 1, 1, tzinfo=UTC), end=datetime(2026, 1, 2, tzinfo=UTC))
    plugin = FakePlugin("aa", ctx_handler=read)
    call, _, _ = plugin_routes._acquire(plugin, (None, None), window, get_settings())
    assert call.future.result(timeout=3)["metrics"] == {"open": 1}  # control: it registered
    assert call.connections._open == []


class _SpySession(Session):
    calls: list[str]

    def rollback(self) -> None:
        self.calls.append("rollback")
        super().rollback()

    def close(self) -> None:
        self.calls.append("close")
        super().close()


@pytest.fixture
def spy_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(_SpySession, "calls", calls, raising=False)
    monkeypatch.setattr(plugin_routes, "Session", _SpySession)
    return calls


@pytest.mark.parametrize("fail", [False, True])
def test_summary_session_rolled_back_and_closed(spy_calls: list[str], fail: bool) -> None:
    results = auth_client(create_app([FakePlugin("aa", fail=fail)])).get("/api/summaries")
    assert results.json()["results"]["aa"]["status"] == ("error" if fail else "ok")
    assert _until(lambda: len(spy_calls) >= 2)
    assert spy_calls[:2] == ["rollback", "close"]


def test_hung_summary_session_closed_when_thread_ends(
    spy_calls: list[str], monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.2)
    app = create_app([FakePlugin("aa", handler=_hang_on(gate))])
    assert auth_client(app).get("/api/summaries").json()["results"]["aa"]["kind"] == "timeout"
    assert spy_calls == []
    gate.set()
    assert _until(lambda: len(spy_calls) >= 2)
    assert spy_calls[:2] == ["rollback", "close"]


# T5: context vars set by the request reach summary().

_REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)


def test_context_vars_reach_summary() -> None:
    async def read_var(_: DateRange) -> Summary:
        return Summary(metrics={"request_id": _REQUEST_ID.get()})

    app = create_app([FakePlugin("aa", handler=read_var)])

    @app.middleware("http")
    async def set_request_id(request, call_next):
        _REQUEST_ID.set("req-1")
        return await call_next(request)

    result = auth_client(app).get("/api/summaries").json()["results"]["aa"]
    assert result["summary"]["metrics"] == {"request_id": "req-1"}
