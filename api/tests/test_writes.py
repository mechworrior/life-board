"""core/writes.py on its own table; Library's tests cover it through real routes."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings
from lifeboard.core.writes import SqliteInt, UtcDatetime, write_transaction


@pytest.fixture
def session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        session.connection().exec_driver_sql("CREATE TABLE t (n INTEGER)")
        session.commit()
        yield session
    get_engine().dispose()


def _insert(session: Session, n: int) -> None:
    session.connection().exec_driver_sql("INSERT INTO t VALUES (?)", (n,))


def _rows_elsewhere() -> list[int]:
    with closing(sqlite3.connect(get_settings().data_dir / "lifeboard.db")) as other:
        return [n for (n,) in other.execute("SELECT n FROM t ORDER BY n")]


def _other_writer_gets_in() -> bool:
    path = get_settings().data_dir / "lifeboard.db"
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as other:
        try:
            other.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            assert "locked" in str(exc)
            return False
        other.execute("ROLLBACK")
        return True


def test_write_transaction_locks_out_writers_before_the_first_read(session) -> None:
    with write_transaction(session):
        assert not _other_writer_gets_in()
        _insert(session, 1)
        assert _rows_elsewhere() == []  # readers go on, and see nothing unfinished
    assert _rows_elsewhere() == [1]
    assert _other_writer_gets_in()


def test_write_transaction_rolls_back_and_unlocks_on_error(session) -> None:
    with pytest.raises(KeyboardInterrupt), write_transaction(session):
        _insert(session, 1)
        raise KeyboardInterrupt
    assert _rows_elsewhere() == []
    assert _other_writer_gets_in()


def test_write_transaction_drops_what_was_not_committed_before_it(session) -> None:
    _insert(session, 1)
    with write_transaction(session):
        _insert(session, 2)
    assert _rows_elsewhere() == [2]


def test_utc_datetime_converts_and_refuses_what_has_no_utc_form() -> None:
    parse = TypeAdapter(UtcDatetime).validate_python
    stored = parse("2026-01-01T09:00:00+09:00")
    assert (stored, stored.tzinfo) == (datetime(2026, 1, 1, tzinfo=UTC), UTC)
    for bad in (
        "2026-01-01T09:00:00",
        "0001-01-01T00:00:00+14:00",
        "9999-12-31T23:59:59-14:00",
    ):
        with pytest.raises(ValidationError):
            parse(bad)


def test_sqlite_int_is_64_bit() -> None:
    parse = TypeAdapter(SqliteInt).validate_python
    for n in (2**63 - 1, -(2**63)):
        assert parse(n) == n
    for n in (2**63, -(2**63) - 1):
        with pytest.raises(ValidationError):
            parse(n)
