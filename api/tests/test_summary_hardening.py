"""Summary output checks, read-only enforcement, WAL and logging."""

import asyncio
import gc
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import BaseModel, computed_field
from sqlalchemy import Column, Integer, MetaData, Table, event, select, text
from sqlalchemy.pool import NullPool

from lifeboard.core import plugin_routes
from lifeboard.core.db import get_engine, get_summary_engine
from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary
from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests.clients import auth_client, auth_headers, without_auth
from tests.fakes import FakePlugin

API_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    event = threading.Event()
    yield event
    event.set()


def _until(check, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return check()


def _result(plugin: FakePlugin) -> dict:
    return auth_client(create_app([plugin])).get("/api/summaries").json()["results"][plugin.id]


# U2: output is validated and serialised on the worker thread, under the deadline.


def test_computed_field_base_exception_is_invalid() -> None:
    class Bomb(BaseModel):
        @computed_field
        @property
        def boom(self) -> int:
            raise KeyboardInterrupt

    async def bomb(_: DateRange) -> Summary:
        return Summary(metrics={"x": Bomb()})

    client = auth_client(create_app([FakePlugin("good"), FakePlugin("bad", handler=bomb)]))
    for _ in range(2):
        response = client.get("/api/summaries")
        assert response.status_code == 200
        results = response.json()["results"]
        assert results["good"]["status"] == "ok"
        assert results["bad"] == {
            "status": "error",
            "kind": "invalid",
            "error": "Summary returned invalid data",
        }
    assert client.get("/api/health").json() == {"status": "ok"}


def test_slow_field_times_out_and_is_evaluated_once(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    evaluated: list[int] = []

    class Slow(BaseModel):
        @computed_field
        @property
        def slow(self) -> int:
            evaluated.append(1)
            gate.wait(30)  # stuck until the test lets go
            return 1

    async def slow(_: DateRange) -> Summary:
        return Summary(metrics={"x": Slow()})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.3)
    # Answered at the deadline while the field is still stuck: waiting for it would take 30 s.
    assert _result(FakePlugin("aa", handler=slow))["kind"] == "timeout"
    gate.set()
    assert _until(lambda: "aa" not in plugin_routes._inflight)
    assert evaluated == [1]


@pytest.mark.parametrize(
    ("value", "status"),
    [(2**53 - 1, "ok"), (-(2**53 - 1), "ok"), (2**53, "error"), (-(2**53), "error")],
)
def test_ints_beyond_js_safe_range_are_invalid(value: int, status: str) -> None:
    async def num(_: DateRange) -> Summary:
        return Summary(metrics={"x": [{"y": value}]})

    result = _result(FakePlugin("aa", handler=num))
    assert result["status"] == status
    if status == "error":
        assert result["kind"] == "invalid"
    else:
        assert result["summary"]["metrics"] == {"x": [{"y": value}]}


@pytest.mark.parametrize("value", ["NaN", "-NaN", "sNaN", "Infinity", "-Infinity"])
def test_non_finite_decimal_is_invalid(value: str) -> None:
    async def num(_: DateRange) -> Summary:
        return Summary(metrics={"x": {"y": Decimal(value)}})

    assert _result(FakePlugin("aa", handler=num))["kind"] == "invalid"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12.50", 12.5),
        ("3", 3),
        ("3.000", 3),
        ("-0.25", -0.25),
        ("9007199254740991", 2**53 - 1),
        ("-9007199254740991", 1 - 2**53),
    ],
)
def test_finite_decimal_goes_out_as_a_number(value: str, expected: float) -> None:
    # Numeric columns and SUM() give Decimals; a tile wants a number, not a string.
    async def num(_: DateRange) -> Summary:
        return Summary(metrics={"x": Decimal(value), "y": [{"z": Decimal(value)}]})

    metrics = _result(FakePlugin("aa", handler=num))["summary"]["metrics"]
    assert metrics == {"x": expected, "y": [{"z": expected}]}
    assert type(metrics["x"]) is type(expected)


@pytest.mark.parametrize(
    "value",
    [
        "1e20",
        "9007199254740992",
        "-9007199254740992",
        "9007199254740991.5",
        "-9007199254740991.5",
        "9007199254740993.5",
        "-9007199254740993.5",
    ],
)
def test_decimal_beyond_js_safe_range_is_invalid(value: str) -> None:
    async def num(_: DateRange) -> Summary:
        return Summary(metrics={"x": {"y": Decimal(value)}})

    assert _result(FakePlugin("aa", handler=num))["kind"] == "invalid"


# 1E+1000000 takes ~20s to int() without the guard, far past the 5s deadline: a removed guard
# shows as "timeout" instead of "invalid", while the guarded path has seconds to spare.
@pytest.mark.parametrize("value", ["1E+1000000", "-1E+1000000"])
def test_huge_decimal_is_invalid_without_building_the_int(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, value: str
) -> None:
    async def num(_: DateRange) -> Summary:
        return Summary(metrics={"x": Decimal(value)})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 5.0)
    result = _result(FakePlugin("aa", handler=num))
    assert result["kind"] == "invalid"
    # The size guard raised, not decimal.Overflow from abs().
    assert _until(lambda: len(caplog.records) == 1)
    [record] = caplog.records
    assert ": ValueError" in record.getMessage()
    assert "Overflow" not in record.getMessage()


# int(Decimal("1E+999999999")) would hold the GIL for hours, so run it in a subprocess:
# a removed guard becomes TimeoutExpired. abs() raises decimal.Overflow here, copy_abs() does not.
@pytest.mark.parametrize("value", ["1E+999999999", "-1E+999999999"])
def test_extreme_decimal_raises_value_error_not_overflow(value: str) -> None:
    code = f"""
from decimal import Decimal
from lifeboard.core.plugin_routes import _decimal
try:
    _decimal(Decimal({value!r}))
except Exception as exc:
    print(type(exc).__name__)
"""
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=API_DIR, capture_output=True, text=True, timeout=120
    )
    assert out.stdout.strip() == "ValueError", out.stderr


def test_datetimes_go_out_in_utc() -> None:
    naive = datetime(2026, 1, 2, 3, 4, 5)
    plus_two = datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2)))

    async def dates(_: DateRange) -> Summary:
        return Summary(
            metrics={"naive": naive, "nested": [{"at": plus_two}]},
            attention=[AttentionItem(id="a", title="A", action="open", due=naive)],
        )

    summary = _result(FakePlugin("aa", handler=dates))["summary"]
    assert summary["metrics"] == {
        "naive": "2026-01-02T03:04:05Z",
        "nested": [{"at": "2026-01-02T03:04:05Z"}],
    }
    assert summary["attention"][0]["due"] == "2026-01-02T03:04:05Z"


def test_sync_summary_is_failed() -> None:
    class SyncPlugin(FakePlugin):
        def summary(self, ctx: Ctx, range: DateRange) -> Summary:  # type: ignore[override]
            return Summary(metrics={})

    assert _result(SyncPlugin("aa"))["kind"] == "failed"


# U3: a thread that cannot start does not leave the plugin busy.


def test_thread_start_failure_is_failed_and_not_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    client = auth_client(create_app([FakePlugin("aa")]))
    start = threading.Thread.start

    def refuse(self: threading.Thread) -> None:
        if self.name.startswith("summary-"):
            raise RuntimeError("can't start new thread")
        start(self)  # TestClient's own threads

    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "start", refuse)
        response = client.get("/api/summaries")
    assert response.json()["results"]["aa"]["kind"] == "failed"
    assert "aa" not in plugin_routes._inflight
    assert client.get("/api/summaries").json()["results"]["aa"]["status"] == "ok"


# U4: the summary connection refuses writes even if query_only is switched off.

_meta = MetaData()
_probe = Table("probe", _meta, Column("id", Integer, primary_key=True))


@pytest.fixture
def probe_rows() -> None:
    _meta.create_all(get_engine())
    with get_engine().begin() as conn:
        conn.execute(text("insert into probe values (1), (2)"))


def _count() -> int:
    with get_engine().connect() as conn:
        return conn.execute(text("select count(*) from probe")).scalar()


def test_query_only_off_then_write_is_failed(probe_rows: None) -> None:
    async def sneaky(ctx: Ctx) -> Summary:
        ctx.session.execute(text("PRAGMA query_only=OFF"))
        ctx.session.execute(text("insert into probe values (3)"))
        ctx.session.commit()
        return Summary(metrics={})

    assert _result(FakePlugin("aa", ctx_handler=sneaky))["kind"] == "failed"
    assert _count() == 2


@pytest.mark.parametrize(
    "sql",
    [
        "ATTACH DATABASE ':memory:' AS other",
        "CREATE TEMP TABLE scratch (id integer)",
        "DELETE FROM probe",
        "PRAGMA journal_mode=DELETE",
    ],
)
def test_summary_statements_that_write_are_denied(probe_rows: None, sql: str) -> None:
    async def run(ctx: Ctx) -> Summary:
        ctx.session.execute(text(sql))
        ctx.session.commit()
        return Summary(metrics={})

    assert _result(FakePlugin("aa", ctx_handler=run))["kind"] == "failed"
    assert _count() == 2
    with get_engine().connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_summary_reads_still_work(probe_rows: None) -> None:
    async def read(ctx: Ctx) -> Summary:
        ids = list(ctx.session.exec(select(_probe.c.id).order_by(_probe.c.id)).scalars())
        n = ctx.session.execute(text("select count(*) from probe where id > :x"), {"x": 1})
        mode = ctx.session.execute(text("PRAGMA query_only")).scalar()
        with ctx.session.begin_nested():
            ctx.session.execute(text("select 1"))
        return Summary(metrics={"ids": ids, "n": n.scalar(), "query_only": mode})

    result = _result(FakePlugin("aa", ctx_handler=read))
    assert result["summary"]["metrics"] == {"ids": [1, 2], "n": 1, "query_only": 1}


@pytest.mark.parametrize(
    ("sql", "allowed"),
    [
        ("PRAGMA table_info(probe)", True),
        ("PRAGMA main.table_xinfo(probe)", True),
        ("PRAGMA index_list(probe)", True),
        ("PRAGMA foreign_key_list(probe)", True),
        ("PRAGMA query_only", True),
        ("PRAGMA journal_mode", True),
        ("PRAGMA user_version", True),
        ("PRAGMA schema_version", True),
        # A value makes the same pragma a write.
        ("PRAGMA user_version=5", False),
        ("PRAGMA query_only=OFF", False),
        # Not on the list, though they take no value.
        ("PRAGMA wal_checkpoint", False),
        ("PRAGMA wal_checkpoint(TRUNCATE)", False),
        ("PRAGMA optimize", False),
        ("PRAGMA shrink_memory", False),
    ],
)
def test_summary_pragmas_are_allowlisted(probe_rows: None, sql: str, allowed: bool) -> None:
    async def run(ctx: Ctx) -> Summary:
        try:
            ctx.session.execute(text(sql)).all()
        except Exception as exc:
            return Summary(metrics={"denied": "not authorized" in str(exc)})
        return Summary(metrics={})

    expected = {} if allowed else {"denied": True}
    assert _result(FakePlugin("aa", ctx_handler=run))["summary"]["metrics"] == expected


def test_summary_connections_are_closed_after_the_call() -> None:
    engine = get_summary_engine()
    opened: list[int] = []
    closed: list[int] = []
    event.listen(engine, "connect", lambda *_: opened.append(1))
    event.listen(engine, "close", lambda *_: closed.append(1))

    async def read(ctx: Ctx) -> Summary:
        ctx.session.execute(text("select 1"))
        return Summary(metrics={})

    assert _result(FakePlugin("aa", ctx_handler=read))["status"] == "ok"
    assert _until(lambda: len(closed) == 1)
    assert opened == closed == [1]
    assert isinstance(engine.pool, NullPool)


# U5: WAL, so a reader never blocks a writer.


def test_main_engine_uses_wal() -> None:
    with get_engine().connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_first_summaries_on_a_fresh_database_do_not_race(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Switching to WAL fails at once ("database is locked") if two connections try it together.
    errors: list[Exception] = []
    for i in range(5):
        monkeypatch.setenv("DATA_DIR", str(data_dir / str(i)))
        for cached in (get_settings, get_engine, get_summary_engine):
            cached.cache_clear()
        barrier = threading.Barrier(4)

        def read(get, barrier: threading.Barrier) -> None:
            barrier.wait()
            try:
                with get().connect() as conn:
                    conn.execute(text("select 1"))
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=read, args=(get, barrier))
            for get in (get_engine, get_summary_engine) * 2
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
    assert errors == []


def _file_mode(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()


def test_upgrade_head_on_a_fresh_data_dir_leaves_wal(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    assert _file_mode(data_dir / "lifeboard.db") == "wal"


def _restore_delete_mode_copy(data_dir: Path) -> None:
    # E.g. a restored backup: a copy in rollback-journal mode replaces the file.
    get_engine().dispose()
    restored = data_dir / "restored.db"
    copy = sqlite3.connect(restored)
    copy.execute("PRAGMA journal_mode=DELETE")
    copy.execute("create table probe (id integer primary key)")
    copy.commit()
    copy.close()
    os.replace(restored, data_dir / "lifeboard.db")
    assert _file_mode(data_dir / "lifeboard.db") == "delete"


def test_database_replaced_at_runtime_is_switched_back_to_wal(data_dir: Path) -> None:
    with get_engine().connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"

    _restore_delete_mode_copy(data_dir)

    async def mode(ctx: Ctx) -> Summary:
        return Summary(metrics={"mode": ctx.session.execute(text("PRAGMA journal_mode")).scalar()})

    # No AuthMiddleware: its session lookup would open a main-engine connection (switching the
    # file to WAL) before the summary engine is tested, and the restored file has no auth tables.
    app = without_auth(create_app([FakePlugin("aa", ctx_handler=mode)]))
    result = TestClient(app).get("/api/summaries").json()["results"]["aa"]
    assert result["summary"]["metrics"] == {"mode": "wal"}

    _restore_delete_mode_copy(data_dir)
    with get_engine().connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("select count(*) from probe")).scalar() == 0


def test_upgrade_head_on_a_wal_database(data_dir: Path) -> None:
    with get_engine().connect() as conn:
        conn.execute(text("select 1"))
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with get_engine().connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("select count(*) from alembic_version")).scalar() == 1


# Logging.


def test_failure_after_the_deadline_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, gate: threading.Event
) -> None:
    async def late(_: DateRange) -> Summary:
        gate.wait(30)  # fails only once the request has timed out
        raise ValueError("late boom")

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.1)
    caplog.set_level(logging.WARNING, logger="lifeboard")
    assert _result(FakePlugin("aa", handler=late))["kind"] == "timeout"
    gate.set()
    assert _until(lambda: "aa" not in plugin_routes._inflight)
    assert _until(
        lambda: any(
            r.levelno == logging.WARNING
            and r.getMessage().startswith(
                "summary failed for plugin aa after its deadline: ValueError\n"
            )
            and ", in late\n" in r.getMessage()
            for r in caplog.records
        )
    )


def _header(exc: BaseException) -> str:
    return plugin_routes._describe(exc).split("\n", 1)[0]


class _LoudStr(Exception):
    def __str__(self) -> str:
        raise AssertionError("__str__ called")


class _LoudArgs(Exception):
    @property
    def args(self):  # type: ignore[override]
        raise AssertionError("args read")


class _LoudRepr:
    def __repr__(self) -> str:
        raise AssertionError("__repr__ called")

    __str__ = __repr__


@pytest.mark.parametrize(
    ("exc", "header"),
    [
        (KeyError("boom"), "builtins.KeyError: 'boom'"),
        (ValueError("late boom"), "builtins.ValueError: late boom"),
        (ValueError("a", 2, 1.5), "builtins.ValueError: ('a', 2, 1.5)"),
        (ValueError(), "builtins.ValueError"),
        (_LoudStr("x"), f"{__name__}._LoudStr"),
        (_LoudArgs("x"), f"{__name__}._LoudArgs"),
        (ValueError(_LoudRepr()), "builtins.ValueError"),
        (ValueError(10**5000), "builtins.ValueError"),
    ],
    ids=["key", "plain", "several", "empty", "own-str", "own-args", "object-arg", "huge-int"],
)
def test_log_quotes_the_message_only_when_it_is_safe(exc: BaseException, header: str) -> None:
    assert _header(exc) == header


def test_log_ignores_a_str_subclass_argument() -> None:
    class Sneaky(str):
        def __str__(self) -> str:
            raise AssertionError("__str__ called")

    assert _header(ValueError(Sneaky("x"))) == "builtins.ValueError"


def test_log_truncates_a_long_message() -> None:
    header = _header(ValueError("x" * 100_000))
    assert header.startswith("builtins.ValueError: xxx")
    assert len(header) < 300


def _raise_chained(how: str) -> BaseException:
    try:
        try:
            raise KeyError("inner")
        except KeyError as inner:
            if how == "from":
                raise ValueError("outer") from inner
            if how == "from None":
                raise ValueError("outer") from None
            raise ValueError("outer")  # noqa: B904  (implicit context is what is tested)
    except ValueError as outer:
        return outer
    raise AssertionError


@pytest.mark.parametrize(
    ("how", "chain"),
    [
        ("from", ["builtins.ValueError: outer", "caused by builtins.KeyError: 'inner'"]),
        ("implicit", ["builtins.ValueError: outer", "while handling builtins.KeyError: 'inner'"]),
        ("from None", ["builtins.ValueError: outer"]),
    ],
)
def test_log_follows_cause_and_context(how: str, chain: list[str]) -> None:
    text = plugin_routes._describe(_raise_chained(how))
    assert [line for line in text.splitlines() if "builtins." in line] == chain


def test_log_stops_at_a_context_cycle() -> None:
    first, second = ValueError("a"), ValueError("b")
    first.__context__, second.__context__ = second, first
    assert plugin_routes._describe(first).count("builtins.ValueError") == 2


def test_late_failure_leaves_no_unretrieved_future(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    # The loop outlives the request, as under uvicorn; the late exception is not "never retrieved".
    async def late(_: DateRange) -> Summary:
        gate.wait(30)  # fails only once the request has timed out
        raise ValueError("late boom")

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.1)
    app = create_app([FakePlugin("aa", handler=late)])
    reported: list[str] = []

    async def run() -> str:
        asyncio.get_running_loop().set_exception_handler(
            lambda _loop, context: reported.append(context["message"])
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=auth_headers()
        ) as client:
            kind = (await client.get("/api/summaries")).json()["results"]["aa"]["kind"]
        gate.set()
        while "aa" in plugin_routes._inflight:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)  # let the loop copy the late result into its future
        gc.collect()
        return kind

    assert asyncio.run(run()) == "timeout"
    assert reported == []
