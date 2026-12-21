"""scripts/backup.py: snapshot, upload, prune and restore (docs/OPERATIONS.md, ADR 0020).

rclone is replaced by tests/fake_rclone.py. CI's `backup` job runs the real image and rclone
against a MinIO server, with the app running.
"""

import errno
import hashlib
import importlib.util
import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlmodel import Session, text

from lifeboard.core.db import SCHEMA_HEAD, get_engine

ROOT = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).with_name("fake_rclone.py")
SECRET = "right-secret-key"
KEY_ID = "test-key-id"
OLD_REVISION = "25fe0203a888"

_spec = importlib.util.spec_from_file_location("backup", ROOT / "scripts" / "backup.py")
assert _spec and _spec.loader
backup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backup)


def _write_db(path: Path, rows: list[str], revision: str = SCHEMA_HEAD) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE alembic_version (version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
        db.execute("CREATE TABLE books (title TEXT)")
        db.executemany("INSERT INTO books VALUES (?)", [(r,) for r in rows])
        db.commit()


def _rows(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [r[0] for r in db.execute("SELECT title FROM books ORDER BY rowid")]


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The fake store's folder, with the backup set up against its bucket."""
    root = tmp_path / "s3"
    (root / "bucket").mkdir(parents=True)
    for name in backup.SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FAKE_S3", str(root))
    monkeypatch.setenv("BACKUP_S3_ENDPOINT", "https://s3.example.invalid")
    monkeypatch.setenv("BACKUP_S3_BUCKET", "bucket")
    monkeypatch.setenv("BACKUP_S3_ACCESS_KEY_ID", KEY_ID)
    monkeypatch.setenv("BACKUP_S3_SECRET_ACCESS_KEY", SECRET)
    monkeypatch.delenv("BACKUP_APP_ADDR", raising=False)
    monkeypatch.setattr(backup, "RCLONE", [sys.executable, str(FAKE)])
    monkeypatch.setattr(backup, "REVISIONS", ROOT / "api" / "migrations" / "released.txt")
    monkeypatch.setattr(backup, "FAILED", tmp_path / "backup-failed")
    return root


@pytest.fixture
def db(data_dir: Path) -> Path:
    path = data_dir / "lifeboard.db"
    _write_db(path, ["first"])
    return path


def _objects(store: Path) -> list[Path]:
    return sorted(p for p in (store / "bucket" / "lifeboard").glob("*") if p.is_file())


def _put(store: Path, taken: datetime, content: bytes = b"x") -> str:
    name = backup.object_name(taken, hashlib.sha256(content).hexdigest())
    (store / "bucket" / "lifeboard").mkdir(exist_ok=True)
    (store / "bucket" / "lifeboard" / name).write_bytes(content)
    return name


def _put_db(store: Path, path: Path) -> str:
    """Store the database at `path` as one file, named for its content."""
    with closing(sqlite3.connect(path)) as source:
        source.execute("PRAGMA journal_mode=DELETE")
    return _put(store, datetime.now(UTC), path.read_bytes())


def _leftovers(data_dir: Path) -> list[str]:
    return sorted(p.name for p in data_dir.iterdir() if "restore" in p.name)


# --- Backup. ---


def test_snapshot_holds_rows_that_are_only_in_the_wal(store: Path, db: Path) -> None:
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO books VALUES ('only in the wal')")
        writer.commit()
        assert b"only in the wal" not in db.read_bytes()  # what a plain copy would miss
        assert backup.main(["backup"]) == 0
        assert db.with_name("lifeboard.db-wal").stat().st_size > 0
    [stored] = _objects(store)
    assert _rows(stored) == ["first", "only in the wal"]


def test_snapshot_is_one_consistent_file_while_the_app_writes(store: Path, db: Path) -> None:
    """Every transaction adds one row to each of two tables: a snapshot must never split one."""
    with closing(sqlite3.connect(db)) as setup:
        setup.execute("CREATE TABLE copies (title TEXT)")
        setup.execute("INSERT INTO copies VALUES ('first')")
        setup.commit()
    stop, written = threading.Event(), []

    def write() -> None:
        with closing(sqlite3.connect(db, timeout=30)) as writer:
            while not stop.is_set():
                writer.execute("INSERT INTO books VALUES (?)", ("x" * 500,))
                writer.execute("INSERT INTO copies VALUES (?)", ("x" * 500,))
                writer.commit()
                written.append(1)

    thread = threading.Thread(target=write)
    thread.start()
    try:
        while not written:
            time.sleep(0.01)
        for _ in range(3):
            assert backup.main(["backup"]) == 0
    finally:
        stop.set()
        thread.join()
    for stored in _objects(store):
        with closing(sqlite3.connect(stored)) as copy:
            assert copy.execute("PRAGMA journal_mode").fetchone() == ("delete",)
            assert copy.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            books = copy.execute("SELECT count(*) FROM books").fetchone()
            assert books == copy.execute("SELECT count(*) FROM copies").fetchone()
            assert books[0] > 1


def test_backup_works_after_the_app_was_killed(store: Path, data_dir: Path) -> None:
    """A killed writer leaves a WAL behind and nobody to recover it."""
    path = data_dir / "lifeboard.db"
    code = (
        "import sqlite3, os, sys; db = sqlite3.connect(sys.argv[1]);"
        "db.execute('PRAGMA journal_mode=WAL');"
        "db.execute('CREATE TABLE alembic_version (version_num TEXT)');"
        "db.execute('INSERT INTO alembic_version VALUES (?)', (sys.argv[2],));"
        "db.execute(\"CREATE TABLE books AS SELECT 'kept' AS title\"); db.commit(); os._exit(1)"
    )
    subprocess.run([sys.executable, "-c", code, str(path), SCHEMA_HEAD], check=False)
    assert path.with_name("lifeboard.db-wal").stat().st_size > 0
    assert backup.main(["backup"]) == 0
    assert _rows(_objects(store)[0]) == ["kept"]


def test_object_name_carries_the_time_and_the_hash(store: Path, db: Path) -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    assert backup.main(["backup"]) == 0
    [stored] = _objects(store)
    digest = hashlib.sha256(stored.read_bytes()).hexdigest()
    assert re.fullmatch(rf"lifeboard-\d{{8}}T\d{{6}}Z-{digest}\.db", stored.name)
    assert before <= backup.taken_at(stored.name) <= datetime.now(UTC)


def _corrupt(path: Path) -> None:
    """Break pages in the middle without touching the header."""
    with closing(sqlite3.connect(path)) as db:
        db.executemany("INSERT INTO books VALUES (?)", [("y" * 900,)] * 200)
        db.commit()
        db.execute("PRAGMA journal_mode=DELETE")
    data = bytearray(path.read_bytes())
    data[16384:28672] = b"\xff" * 12288
    path.write_bytes(data)


def _break_index(path: Path) -> None:
    """Damage that every ordinary query survives: the index no longer agrees with its table."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO books VALUES ('needle')")
        db.execute("CREATE INDEX by_title ON books (title)")
        db.commit()
        db.execute("PRAGMA journal_mode=DELETE")
    data = path.read_bytes()
    assert data.count(b"needle") == 2
    at = data.rindex(b"needle")
    path.write_bytes(data[:at] + b"noodle" + data[at + 6 :])


@pytest.mark.parametrize("damage", [_corrupt, _break_index])
def test_a_damaged_database_is_never_uploaded(
    store: Path, db: Path, caplog: pytest.LogCaptureFixture, damage: Callable[[Path], None]
) -> None:
    damage(db)
    assert backup.main(["backup"]) == 1
    assert _objects(store) == []
    assert "backup failed" in caplog.text


def test_a_missing_database_fails_and_is_not_created(
    store: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert backup.main(["backup"]) == 1
    assert "backup failed" in caplog.text
    assert not (data_dir / "lifeboard.db").exists()


def test_an_upload_that_does_not_read_back_is_removed(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("FAKE_TRUNCATE", "1")
    assert backup.main(["backup"]) == 1
    assert _objects(store) == []
    assert "backup failed" in caplog.text


def test_an_upload_that_is_not_listed_does_not_count(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(backup.Bucket, "names", lambda _self: [])
    assert backup.main(["backup"]) == 1
    assert "not listed" in caplog.text


@pytest.mark.parametrize("broken", ["secret", "bucket", "rclone"])
def test_a_failed_upload_is_loud_and_leaks_no_secret(
    store: Path,
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    broken: str,
) -> None:
    if broken == "secret":
        monkeypatch.setenv("BACKUP_S3_SECRET_ACCESS_KEY", "wrong-secret-key")
    elif broken == "bucket":
        monkeypatch.setenv("BACKUP_S3_BUCKET", "nowhere")
    else:
        monkeypatch.setattr(backup, "RCLONE", ["no-such-rclone"])
    assert backup.main(["backup"]) == 1
    captured = capfd.readouterr()
    assert "backup failed" in caplog.text
    assert "secret-key" not in caplog.text + captured.out + captured.err
    assert _objects(store) == []


def test_credentials_reach_rclone_by_environment_only(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("RCLONE_VERBOSE", "2")  # could print headers: never inherited
    caplog.set_level("DEBUG")
    assert backup.main(["backup"]) == 0
    calls = [json.loads(line) for line in (store / "calls.jsonl").read_text().splitlines()]
    assert calls
    for call in calls:
        assert SECRET not in " ".join(call["argv"])
        assert KEY_ID not in " ".join(call["argv"])
        assert call["env"]["RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY"] == SECRET
        # Without this rclone creates a missing (mistyped) bucket.
        assert call["env"]["RCLONE_CONFIG_BACKUP_NO_CHECK_BUCKET"] == "true"
        assert "RCLONE_VERBOSE" not in call["env"]
    assert SECRET not in caplog.text


# --- Settings. ---


def test_without_keys_aws_credentials_come_from_the_machine(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("ENDPOINT", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"):
        monkeypatch.setenv(f"BACKUP_S3_{name}", "")
    monkeypatch.setenv("BACKUP_S3_REGION", "ap-northeast-1")
    assert backup.main(["backup"]) == 0
    env = json.loads((store / "calls.jsonl").read_text().splitlines()[0])["env"]
    assert env["RCLONE_CONFIG_BACKUP_PROVIDER"] == "AWS"
    assert env["RCLONE_CONFIG_BACKUP_ENV_AUTH"] == "true"
    assert env["RCLONE_CONFIG_BACKUP_REGION"] == "ap-northeast-1"
    assert "RCLONE_CONFIG_BACKUP_ENDPOINT" not in env


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"BACKUP_S3_BUCKET": ""}, "BACKUP_S3_BUCKET"),
        ({"BACKUP_S3_SECRET_ACCESS_KEY": " "}, "BACKUP_S3_SECRET_ACCESS_KEY"),
        ({"BACKUP_S3_ACCESS_KEY_ID": ""}, "BACKUP_S3_ACCESS_KEY_ID"),
        ({"BACKUP_S3_ACCESS_KEY_ID": "", "BACKUP_S3_SECRET_ACCESS_KEY": ""}, "BACKUP_S3_ACCESS"),
        ({"BACKUP_S3_ENDPOINT": ""}, "BACKUP_S3_REGION"),
        ({"BACKUP_S3_ENDPOINT": "s3.example.invalid"}, "BACKUP_S3_ENDPOINT"),
        ({"BACKUP_S3_BUCKET": "bucket/folder"}, "BACKUP_S3_BUCKET"),
        ({"BACKUP_KEEP": "many"}, "BACKUP_KEEP"),
        ({"BACKUP_KEEP": "-1"}, "BACKUP_KEEP"),
        ({"BACKUP_KEEP": "100000"}, "BACKUP_KEEP"),
        # As compose passes unset variables: opted in (the container runs), but left blank.
        (dict.fromkeys(backup.SETTINGS, ""), "not set up"),
    ],
)
@pytest.mark.parametrize("command", ["backup", "run"])
def test_a_half_filled_setup_is_refused_by_name(
    store: Path,
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    change: dict[str, str],
    named: str,
    command: str,
) -> None:
    for name, value in change.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(backup, "sleep", Clock(datetime(2026, 1, 1, tzinfo=UTC), naps=0).sleep)
    assert backup.main([command]) == 2
    assert named in caplog.text
    assert not (store / "calls.jsonl").exists()


def test_plain_http_is_named_in_the_log(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BACKUP_S3_ENDPOINT", "http://minio:9000")
    assert backup.main(["backup"]) == 0
    assert "not encrypted" in caplog.text


# --- Retention. ---


def test_prune_keeps_the_newest_and_everything_recent(store: Path, db: Path) -> None:
    now = datetime.now(UTC)
    old = [_put(store, now - timedelta(days=d)) for d in (40, 39, 38)]
    recent = [_put(store, now - timedelta(days=1, seconds=s)) for s in range(40)]
    assert backup.main(["backup"]) == 0
    names = {p.name for p in _objects(store)}
    assert not names & set(old)
    assert set(recent) < names  # more than BACKUP_KEEP of them, but young


def test_prune_never_goes_below_the_newest_n_however_old(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "3")
    now = datetime.now(UTC)
    old = [_put(store, now - timedelta(days=d)) for d in (400, 399, 398, 397)]
    assert backup.main(["backup"]) == 0
    names = {p.name for p in _objects(store)}
    assert names & set(old) == set(old[2:])  # these two and the new one


def test_prune_touches_only_its_own_objects(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    own = _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    folder = store / "bucket" / "lifeboard"
    others = ["notes.txt", "lifeboard-20200101T000000Z.db", "x" + own]
    for name in others:
        (folder / name).write_text("mine")
    (store / "bucket" / own).write_text("another folder")
    assert backup.main(["backup"]) == 0
    assert not (folder / own).exists()
    assert all((folder / name).exists() for name in others)
    assert (store / "bucket" / own).exists()


def test_prune_does_not_count_names_from_the_future(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else a few of them take the places of the newest real backups."""
    monkeypatch.setenv("BACKUP_KEEP", "2")
    future = [_put(store, datetime(y, 1, 1, tzinfo=UTC)) for y in (2100, 2101)]
    old = [_put(store, datetime(2020, 1, d, tzinfo=UTC)) for d in (1, 2)]
    assert backup.main(["backup"]) == 0
    names = {p.name for p in _objects(store)}
    assert names >= {*future, old[1]}
    assert old[0] not in names


def test_keep_zero_never_deletes(store: Path, db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "0")
    _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    assert backup.main(["backup"]) == 0
    assert len(_objects(store)) == 2


def test_nothing_is_deleted_when_the_backup_fails(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    old = [_put(store, datetime(2020, 1, d, tzinfo=UTC)) for d in (1, 2, 3)]
    _corrupt(db)
    assert backup.main(["backup"]) == 1
    assert [p.name for p in _objects(store)] == old


def test_a_refused_delete_is_reported_and_keeps_the_new_backup(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    monkeypatch.setenv("FAKE_FAIL", "deletefile")
    _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    assert backup.main(["backup"]) == 1
    assert "AccessDenied" in caplog.text
    assert "the backup is stored, but deleting old ones failed" in caplog.text
    assert "backup failed" not in caplog.text
    assert len(_objects(store)) == 2


# --- The nightly loop. ---


class Stop(Exception):
    pass


class Clock:
    """A fake clock: `sleep` moves it, and stops the loop after `naps` sleeps."""

    def __init__(self, now: datetime, naps: int, on_sleep: Callable[[], None] | None = None):
        self.time, self.naps, self.on_sleep = now, naps, on_sleep

    def now(self) -> datetime:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.naps -= 1
        if self.naps < 0:
            raise Stop
        self.time += timedelta(seconds=seconds)
        if self.on_sleep:
            self.on_sleep()

    def run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(backup, "utc_now", self.now)
        monkeypatch.setattr(backup, "sleep", self.sleep)
        with pytest.raises(Stop):
            backup.main(["run"])


def test_the_loop_backs_up_once_a_night(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    Clock(datetime(2026, 1, 1, 12, tzinfo=UTC), naps=3 * 24 * 60).run(monkeypatch)
    taken = [backup.taken_at(p.name) for p in _objects(store)]
    assert [t.strftime("%d %H") for t in taken] == ["01 12", "01 18", "02 18", "03 18"]


def test_a_restarted_loop_does_not_repeat_tonights_backup(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put(store, datetime(2026, 1, 1, 18, 1, tzinfo=UTC))
    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), naps=60).run(monkeypatch)
    assert len(_objects(store)) == 1


def test_a_name_from_the_future_does_not_stop_backups(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One backup was taken while the clock was wrong."""
    _put(store, datetime(2040, 1, 1, tzinfo=UTC))
    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), naps=5).run(monkeypatch)
    assert len(_objects(store)) == 2


def test_the_loop_retries_and_shows_a_failure_until_it_succeeds(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("FAKE_TRUNCATE", "1")
    monkeypatch.setenv("FAKE_FAIL", "deletefile")  # the bad object stays behind
    marks: list[bool] = []

    def repair_later() -> None:
        marks.append(backup.FAILED.exists())
        if len(marks) == 3:
            monkeypatch.delenv("FAKE_TRUNCATE")

    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), 6, repair_later).run(monkeypatch)
    assert marks[0] is False  # the first wait, before any attempt
    assert marks[1:3] == [True, True]
    assert marks[-1] is False
    assert caplog.text.count("backup failed") == 2
    newest = _objects(store)[-1]
    assert hashlib.sha256(newest.read_bytes()).hexdigest() in newest.name


def test_the_loop_survives_a_clock_that_jumps_ahead(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Half an hour in, the clock is wrong for two minutes; every later night still counts."""
    for ahead in (timedelta(days=7), timedelta(days=14 * 365)):
        for path in _objects(store):
            path.unlink()
        clock = Clock(datetime(2026, 1, 1, 12, tzinfo=UTC), naps=4 * 24 * 60)
        naps = iter(range(clock.naps))

        def jump(clock: Clock = clock, naps: Iterator[int] = naps, by: timedelta = ahead) -> None:
            nap = next(naps)
            clock.time += by if nap == 30 else -by if nap == 32 else timedelta(0)

        clock.on_sleep = jump
        clock.run(monkeypatch)
        taken = [backup.taken_at(p.name) for p in _objects(store)]
        nights = [t.strftime("%d %H") for t in taken if t < clock.time]
        assert nights == ["01 12", "01 18", "02 18", "03 18", "04 18"]
        assert not backup.FAILED.exists()


def _break_database(kind: str, db: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Make the next snapshots fail; returns what repairs it."""
    if kind == "missing":
        away = db.with_name("away.db")
        db.rename(away)
        return lambda: away.rename(db)
    if kind == "locked":
        monkeypatch.setattr(backup, "LOCK_WAIT_S", 0.1)
        holder = sqlite3.connect(db, check_same_thread=False)
        holder.execute("PRAGMA journal_mode=DELETE")
        holder.execute("BEGIN EXCLUSIVE")
        return holder.close
    real = backup.take_snapshot

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(backup, "take_snapshot", full)
    return lambda: monkeypatch.setattr(backup, "take_snapshot", real)


@pytest.mark.parametrize("kind", ["missing", "locked", "full disk"])
def test_a_database_in_trouble_fails_loudly_and_is_retried_in_ten_minutes(
    store: Path,
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    repair = _break_database(kind, db, monkeypatch)
    seen: list[tuple[str, bool]] = []

    def watch() -> None:
        seen.append((clock.time.strftime("%H:%M"), backup.FAILED.exists()))
        if len(seen) == 3:
            repair()

    clock = Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), 4, watch)
    clock.run(monkeypatch)
    assert seen == [("20:01", False), ("20:11", True), ("20:21", True), ("20:22", False)]
    assert caplog.text.count("backup failed") == 2
    assert len(_objects(store)) == 1


def test_a_locked_database_is_an_error_and_not_a_hang(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    repair = _break_database("locked", db, monkeypatch)
    codes: list[int] = []
    thread = threading.Thread(target=lambda: codes.append(backup.main(["backup"])), daemon=True)
    thread.start()
    thread.join(5)
    hung = thread.is_alive()
    repair()
    thread.join()
    assert not hung
    assert codes == [1]
    assert "locked" in caplog.text


def test_the_loop_prunes_after_a_good_backup_only(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    old = _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    _put(store, datetime(2020, 1, 2, tzinfo=UTC))  # else BACKUP_KEEP alone would protect `old`
    repair = _break_database("missing", db, monkeypatch)
    left: list[bool] = []

    def watch() -> None:
        left.append((store / "bucket" / "lifeboard" / old).exists())
        if len(left) == 3:
            repair()

    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), 4, watch).run(monkeypatch)
    assert left == [True, True, True, False]
    assert len(_objects(store)) == 1


def test_a_refused_delete_stays_visible_until_it_works(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    monkeypatch.setenv("FAKE_FAIL", "deletefile")
    _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    marks: list[bool] = []

    def watch() -> None:
        marks.append(backup.FAILED.exists())
        if len(marks) == 4:
            monkeypatch.delenv("FAKE_FAIL")

    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), 5, watch).run(monkeypatch)
    assert marks == [False, True, True, True, False]
    assert len(_objects(store)) == 1  # tonight's, uploaded once
    assert "backup failed" not in caplog.text
    assert caplog.text.count("the backup is stored, but deleting old ones failed") == 3


# --- Restore. ---


def test_round_trip_keeps_the_replaced_database(store: Path, db: Path, data_dir: Path) -> None:
    assert backup.main(["backup"]) == 0
    with closing(sqlite3.connect(db)) as app:
        app.execute("PRAGMA wal_autocheckpoint=0")
        app.execute("INSERT INTO books VALUES ('after the backup')")
        app.commit()
        crashed = {n: (data_dir / n).read_bytes() for n in ("lifeboard.db", "lifeboard.db-wal")}
    for name, content in crashed.items():  # as if the app died: its WAL is still there
        (data_dir / name).write_bytes(content)
    assert b"after the backup" not in db.read_bytes()

    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert _rows(db) == ["first"]
    [kept] = _leftovers(data_dir)
    assert kept.startswith("lifeboard.db.before-restore-")
    assert _rows(data_dir / kept) == ["first", "after the backup"]


def test_restore_into_an_empty_folder(store: Path, db: Path, data_dir: Path) -> None:
    assert backup.main(["backup"]) == 0
    for path in data_dir.glob("lifeboard.db*"):
        path.unlink()
    assert backup.main(["restore", _objects(store)[0].name]) == 0
    assert _rows(db) == ["first"]
    assert _leftovers(data_dir) == []


def _refused(data_dir: Path, argv: list[str]) -> None:
    """The command fails and changes nothing in the data folder."""

    def state() -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in data_dir.glob("lifeboard.db*")}

    before = state()
    assert backup.main(argv) == 1
    assert state() == before
    assert _leftovers(data_dir) == []


SIDE_FILES = ["lifeboard.db-journal", "lifeboard.db-shm", "lifeboard.db-wal"]


@pytest.mark.parametrize("left", ["lifeboard.db", *SIDE_FILES])
def test_restore_needs_replace_when_any_database_file_exists(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture, left: str
) -> None:
    assert backup.main(["backup"]) == 0
    for path in data_dir.glob("lifeboard.db*"):
        path.unlink()
    (data_dir / left).write_bytes(b"something")
    _refused(data_dir, ["restore", "latest"])
    assert "--replace" in caplog.text


def test_files_left_without_a_database_are_moved_away_too(
    store: Path, db: Path, data_dir: Path
) -> None:
    """SQLite would apply a leftover -wal or -journal to the restored database."""
    assert backup.main(["backup"]) == 0
    for path in data_dir.glob("lifeboard.db*"):
        path.unlink()
    for name in SIDE_FILES:
        (data_dir / name).write_bytes(name.encode())
    assert backup.main(["restore", "latest", "--replace"]) == 0
    kept = _leftovers(data_dir)
    assert [re.sub(r".*Z", "lifeboard.db", name) for name in kept] == SIDE_FILES
    assert [(data_dir / name).read_bytes().decode() for name in kept] == SIDE_FILES
    assert sorted(p.name for p in data_dir.glob("lifeboard.db*") if p.name not in kept) == [
        "lifeboard.db"
    ]
    assert _rows(db) == ["first"]


@pytest.mark.parametrize("content", [b"not a database" * 1000, b""])
def test_an_unreadable_database_can_be_replaced_and_is_kept(
    store: Path, db: Path, data_dir: Path, content: bytes
) -> None:
    """SQLite deletes the WAL of such a file, which may hold the only good rows."""
    assert backup.main(["backup"]) == 0
    with closing(sqlite3.connect(db)) as app:
        app.execute("PRAGMA wal_autocheckpoint=0")
        app.execute("INSERT INTO books VALUES ('in the wal')")
        app.commit()
        wal = db.with_name("lifeboard.db-wal").read_bytes()
    for path in data_dir.glob("lifeboard.db*"):
        path.unlink()
    db.write_bytes(content)
    db.with_name("lifeboard.db-wal").write_bytes(wal)
    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert _rows(db) == ["first"]
    [main, kept_wal] = _leftovers(data_dir)
    assert main + "-wal" == kept_wal
    assert (data_dir / kept_wal).read_bytes() == wal


def test_other_sqlite_errors_stop_a_restore(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def execute(self, _sql: str) -> None:
            exc = sqlite3.OperationalError("disk I/O error")
            exc.sqlite_errorcode = sqlite3.SQLITE_IOERR
            raise exc

        def close(self) -> None:
            pass

    monkeypatch.setattr(backup.sqlite3, "connect", lambda *_args, **_kwargs: Broken())
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        backup.close_database(db, db.parent)


def _restorable(store: Path, tmp_path: Path, taken: datetime, row: str) -> str:
    path = tmp_path / "one.db"
    path.unlink(missing_ok=True)
    _write_db(path, [row])
    with closing(sqlite3.connect(path)) as one:
        one.execute("PRAGMA journal_mode=DELETE")
    return _put(store, taken, path.read_bytes())


def test_latest_is_the_newest_that_is_not_from_the_future(
    store: Path, db: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    now = datetime.now(UTC)
    _restorable(store, tmp_path, now - timedelta(days=2), "older")
    # The clock of the machine that restores may be a little behind.
    _restorable(store, tmp_path, now + timedelta(minutes=2), "newest")
    wrong = _restorable(store, tmp_path, now + timedelta(days=1), "wrong clock")
    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert _rows(db) == ["newest"]
    assert wrong in caplog.text


def test_a_backup_from_the_future_is_restored_only_by_name(
    store: Path, db: Path, data_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    name = _restorable(store, tmp_path, datetime.now(UTC) + timedelta(days=1), "wrong clock")
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert name in caplog.text
    assert "by its name" in caplog.text
    assert backup.main(["restore", name, "--replace"]) == 0
    assert _rows(db) == ["wrong clock"]


def test_a_stored_file_that_changed_is_refused(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert backup.main(["backup"]) == 0
    [stored] = _objects(store)
    with closing(sqlite3.connect(stored)) as other:  # still a healthy database, other content
        other.execute("INSERT INTO books VALUES ('tampered')")
        other.commit()
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert "does not match" in caplog.text


def test_a_damaged_snapshot_with_a_matching_name_is_refused(
    store: Path, db: Path, data_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bad = tmp_path / "bad.db"
    _write_db(bad, ["x"])
    _corrupt(bad)
    _put(store, datetime.now(UTC), bad.read_bytes())
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert "restore failed" in caplog.text


@pytest.mark.parametrize("revision", ["ffffffffffff", None])
def test_a_newer_or_foreign_schema_is_refused(
    store: Path,
    db: Path,
    data_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    revision: str | None,
) -> None:
    other = tmp_path / "other.db"
    _write_db(other, ["from elsewhere"], revision or "")
    if revision is None:
        with closing(sqlite3.connect(other)) as foreign:
            foreign.execute("DROP TABLE alembic_version")
    _put_db(store, other)
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert ("newer version" if revision else "not a Life-Board database") in caplog.text


def test_an_older_schema_is_restored_for_the_app_to_upgrade(
    store: Path, db: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    older = tmp_path / "older.db"
    _write_db(older, ["old"], OLD_REVISION)
    _put_db(store, older)
    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert _rows(db) == ["old"]
    assert OLD_REVISION in caplog.text


def test_restore_refuses_while_the_apps_own_engine_has_the_database_open(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The app's pool keeps its connection, so an idle app still counts."""
    assert backup.main(["backup"]) == 0
    with Session(get_engine()) as session:
        session.exec(text("SELECT count(*) FROM books"))
    try:
        assert backup.main(["restore", "latest", "--replace"]) == 1
    finally:
        get_engine().dispose()
    assert "is open" in caplog.text
    assert _leftovers(data_dir) == []
    assert _rows(db) == ["first"]


@pytest.fixture
def app_port() -> Iterator[int]:
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


def test_restore_refuses_while_the_app_answers(
    store: Path,
    db: Path,
    data_dir: Path,
    app_port: int,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert backup.main(["backup"]) == 0
    monkeypatch.setenv("BACKUP_APP_ADDR", f"127.0.0.1:{app_port}")
    calls = (store / "calls.jsonl").read_bytes()
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert (store / "calls.jsonl").read_bytes() == calls  # before any download
    assert "running" in caplog.text


@pytest.mark.parametrize("error", [ConnectionRefusedError, TimeoutError])
def test_an_app_that_exists_but_does_not_answer_counts_as_running(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: type[OSError],
) -> None:
    def silent(*_args: object, **_kwargs: object) -> None:
        raise error

    assert backup.main(["backup"]) == 0
    monkeypatch.setenv("BACKUP_APP_ADDR", "app:8000")
    monkeypatch.setattr(backup.socket, "create_connection", silent)
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert "running" in caplog.text


def test_an_app_that_starts_during_the_download_is_noticed(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter([socket.gaierror(), ConnectionRefusedError()])

    def starting(*_args: object, **_kwargs: object) -> None:
        raise next(answers)

    assert backup.main(["backup"]) == 0
    monkeypatch.setenv("BACKUP_APP_ADDR", "app:8000")
    monkeypatch.setattr(backup.socket, "create_connection", starting)
    _refused(data_dir, ["restore", "latest", "--replace"])


def test_restore_goes_on_when_the_app_has_no_address(
    store: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Docker's DNS knows a service name only while its container runs."""

    def unknown(*_args: object, **_kwargs: object) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "unknown name")

    assert backup.main(["backup"]) == 0
    monkeypatch.setenv("BACKUP_APP_ADDR", "app:8000")
    monkeypatch.setattr(backup.socket, "create_connection", unknown)
    assert backup.main(["restore", "latest", "--replace"]) == 0


@pytest.mark.parametrize("name", ["lifeboard.db", "../other", "lifeboard-20200101T000000Z-ab.db"])
def test_restore_takes_only_names_it_made(store: Path, db: Path, data_dir: Path, name: str) -> None:
    _refused(data_dir, ["restore", name, "--replace"])


def test_restore_latest_with_no_backups(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _refused(data_dir, ["restore", "latest", "--replace"])
    assert "no backups" in caplog.text


@pytest.mark.parametrize("error", [PermissionError, KeyboardInterrupt])
def test_a_failed_swap_puts_the_old_database_back(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: type[BaseException],
) -> None:
    assert backup.main(["backup"]) == 0
    with closing(sqlite3.connect(db)) as app:
        app.execute("INSERT INTO books VALUES ('newer')")
        app.commit()

    def no(*_args: object) -> None:
        raise error

    monkeypatch.setattr(backup.os, "replace", no)
    if error is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            backup.main(["restore", "latest", "--replace"])
    else:
        assert backup.main(["restore", "latest", "--replace"]) == 1
    assert _rows(db) == ["first", "newer"]
    assert _leftovers(data_dir) == []


def test_a_kept_database_is_never_overwritten(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Two restores in one second would give both replaced files the same name."""
    assert backup.main(["backup"]) == 0
    now = datetime.now(UTC)
    monkeypatch.setattr(backup, "utc_now", lambda: now)
    kept = data_dir / f"lifeboard.db.before-restore-{now:%Y%m%dT%H%M%SZ}"
    kept.write_bytes(b"from a moment ago")
    assert backup.main(["restore", "latest", "--replace"]) == 1
    assert kept.read_bytes() == b"from a moment ago"
    assert "try again" in caplog.text  # our check: rename refuses by itself only on Windows
    assert _rows(db) == ["first"]


def test_restore_clears_what_a_killed_restore_left(store: Path, db: Path, data_dir: Path) -> None:
    assert backup.main(["backup"]) == 0
    stale = data_dir / ".restore-abc"
    stale.mkdir()
    (stale / "download.db").write_bytes(b"half")
    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert not stale.exists()


def test_list_prints_names_oldest_first(
    store: Path, db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    names = [_put(store, datetime(2026, 1, d, tzinfo=UTC)) for d in (2, 1, 3)]
    assert backup.main(["list"]) == 0
    assert capsys.readouterr().out.split() == sorted(names)


# --- Photos (ADR 0021). ---


def _photo(
    data_dir: Path, content: bytes, ext: str = "jpg", as_content: bytes | None = None
) -> str:
    """A photo in the app's folder, named for `as_content` (default: its own content)."""
    name = f"{hashlib.sha256(content if as_content is None else as_content).hexdigest()}.{ext}"
    (data_dir / "photos").mkdir(exist_ok=True)
    (data_dir / "photos" / name).write_bytes(content)
    return name


def _bucket_photos(store: Path) -> dict[str, bytes]:
    folder = store / "bucket" / "lifeboard" / "photos"
    return {p.name: p.read_bytes() for p in sorted(folder.glob("*"))} if folder.is_dir() else {}


def _put_photo(
    store: Path, content: bytes, ext: str = "png", as_content: bytes | None = None
) -> str:
    name = f"{hashlib.sha256(content if as_content is None else as_content).hexdigest()}.{ext}"
    (store / "bucket" / "lifeboard" / "photos").mkdir(parents=True, exist_ok=True)
    (store / "bucket" / "lifeboard" / "photos" / name).write_bytes(content)
    return name


def _calls(store: Path) -> list[list[str]]:
    lines = (store / "calls.jsonl").read_text("utf-8").splitlines()
    return [json.loads(line)["argv"] for line in lines]


def test_a_backup_uploads_new_photos_and_keeps_the_ones_already_there(
    store: Path, db: Path, data_dir: Path
) -> None:
    old, new = _photo(data_dir, b"old photo"), _photo(data_dir, b"new photo", "webp")
    # The bucket's copy of `old` differs on purpose: an existing name is never touched.
    (store / "bucket" / "lifeboard" / "photos").mkdir(parents=True)
    (store / "bucket" / "lifeboard" / "photos" / old).write_bytes(b"as the bucket has it")
    assert backup.main(["backup"]) == 0
    assert _bucket_photos(store) == {old: b"as the bucket has it", new: b"new photo"}
    uploads = [c for c in _calls(store) if c[0] == "copyto" and "/photos/" in c[2]]
    assert [Path(c[2]).name for c in uploads] == [new]
    assert "--immutable" in uploads[0]
    assert len(_objects(store)) == 1  # the snapshot, in its own folder, as before
    assert backup.main(["backup"]) == 0  # a second night: nothing new, nothing uploaded again
    assert len([c for c in _calls(store) if c[0] == "copyto" and "/photos/" in c[2]]) == 1


def test_names_that_are_not_a_hash_and_an_extension_are_ignored(
    store: Path, db: Path, data_dir: Path
) -> None:
    digest = hashlib.sha256(b"x").hexdigest()
    folder = data_dir / "photos"
    folder.mkdir()
    for name in (
        f".{digest}.jpg.tmp",
        f"{digest}.jpg.tmp",
        f"{digest}.gif",
        f"{digest.upper()}.jpg",
        f"{digest[:-1]}.png",
        "holiday.jpg",
        f"tmp-{digest}",
    ):
        (folder / name).write_bytes(b"x")
    (folder / f"{hashlib.sha256(b'dir').hexdigest()}.png").mkdir()  # not a file
    assert backup.main(["backup"]) == 0
    assert _bucket_photos(store) == {}


def test_no_photo_folder_is_fine(store: Path, db: Path, data_dir: Path) -> None:
    assert not (data_dir / "photos").exists()
    assert backup.main(["backup"]) == 0
    assert _bucket_photos(store) == {}
    assert not (data_dir / "photos").exists()  # and the backup does not make one


def test_a_photo_that_does_not_match_its_name_is_not_uploaded_and_fails_the_run(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    good = _photo(data_dir, b"good photo")
    bad = _photo(data_dir, b"cut off", as_content=b"the whole photo")
    assert backup.main(["backup"]) == 1
    assert _bucket_photos(store) == {good: b"good photo"}  # the others are still stored
    assert len(_objects(store)) == 1  # the database backup counted
    assert f"photo {bad} not uploaded" in caplog.text
    assert "1 photo(s) not backed up" in caplog.text


def test_a_nightly_run_with_a_bad_photo_is_unhealthy_until_it_is_gone(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = _photo(data_dir, b"good photo")
    bad = _photo(data_dir, b"cut off", as_content=b"the whole photo")
    marks: list[bool] = []

    def watch() -> None:
        marks.append(backup.FAILED.exists())
        if len(marks) == 3:
            (data_dir / "photos" / bad).unlink()

    Clock(datetime(2026, 1, 1, 20, tzinfo=UTC), 5, watch).run(monkeypatch)
    assert marks == [False, True, True, False, False]
    assert len(_objects(store)) == 1  # the retries did not back up the database again
    assert list(_bucket_photos(store)) == [good]


def test_an_existing_bucket_photo_is_never_replaced_even_if_the_list_misses_it(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = _photo(data_dir, b"photo")
    _put_photo(store, b"other bytes", "jpg", as_content=b"photo")
    monkeypatch.setattr(backup.Bucket, "photo_names", lambda self: set())
    assert backup.main(["backup"]) == 1
    assert _bucket_photos(store) == {name: b"other bytes"}


def _list_misses(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The first listing lacks `name`; later ones are true (the object appeared meanwhile)."""
    real = backup.Bucket.photo_names
    seen: list[int] = []

    def names(self: object) -> set[str]:
        seen.append(1)
        return real(self) - {name} if len(seen) == 1 else real(self)  # type: ignore[arg-type]

    monkeypatch.setattr(backup.Bucket, "photo_names", names)


def test_a_photo_that_appears_after_the_listing_does_not_stop_the_others(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _photo(data_dir, b"appeared meanwhile")
    others = [_photo(data_dir, bytes([i]) * 10) for i in range(4)]
    _put_photo(store, b"appeared meanwhile", "jpg", as_content=b"appeared meanwhile")
    _list_misses(monkeypatch, first)
    assert backup.main(["backup"]) == 0
    assert set(_bucket_photos(store)) == {first, *others}
    assert not [c for c in _calls(store) if c[0] == "deletefile"]


def test_a_photo_that_appeared_but_differs_is_an_error_and_is_left_alone(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    name = _photo(data_dir, b"photo")
    other = _photo(data_dir, b"another photo")
    _put_photo(store, b"other bytes", "jpg", as_content=b"photo")
    _list_misses(monkeypatch, name)
    assert backup.main(["backup"]) == 1
    assert _bucket_photos(store) == {name: b"other bytes", other: b"another photo"}
    assert f"photo {name} is in the bucket but differs" in caplog.text
    assert not [c for c in _calls(store) if c[0] == "deletefile"]


def test_a_photo_upload_that_does_not_read_back_is_removed_and_fails(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_TRUNCATE_PHOTOS", "1")
    old = _put_photo(store, b"older photo")
    _photo(data_dir, b"x" * 5000)
    assert backup.main(["backup"]) == 1
    assert _bucket_photos(store) == {old: b"older photo"}  # only what this run wrote is removed
    assert [c for c in _calls(store) if c[0] == "deletefile"] == [
        c for c in _calls(store) if c[0] == "deletefile" and "/photos/" in c[1]
    ]


def test_nothing_is_deleted_from_the_photos_by_a_good_run_or_by_retention(
    store: Path, db: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    for day in (1, 2, 3):
        _put(store, datetime(2020, 1, day, tzinfo=UTC))
    kept = {_put_photo(store, b"a"), _put_photo(store, b"b", "webp")}
    _photo(data_dir, b"c")
    assert backup.main(["backup"]) == 0
    assert kept < set(_bucket_photos(store))
    assert [c for c in _calls(store) if c[0] == "deletefile" and "/photos/" in c[1]] == []
    assert len(_objects(store)) == 1  # retention still did its work on the snapshots


def test_a_photo_failure_does_not_hide_a_refused_prune(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("BACKUP_KEEP", "1")
    monkeypatch.setenv("FAKE_FAIL", "deletefile")
    _put(store, datetime(2020, 1, 1, tzinfo=UTC))
    _photo(data_dir, b"cut off", as_content=b"whole")
    assert backup.main(["backup"]) == 1
    assert "deleting old ones failed" in caplog.text
    assert "photo(s) not backed up" in caplog.text


def test_a_failing_bucket_stops_the_photos_and_fails_the_run(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("FAKE_FAIL", "lsf")
    _photo(data_dir, b"photo")
    assert backup.main(["backup"]) == 1
    assert "AccessDenied" in caplog.text
    assert _bucket_photos(store) == {}


def test_photos_are_not_uploaded_when_the_database_backup_fails(
    store: Path, db: Path, data_dir: Path
) -> None:
    _photo(data_dir, b"photo")
    _corrupt(db)
    assert backup.main(["backup"]) == 1
    assert _bucket_photos(store) == {}


def test_list_and_restore_latest_do_not_see_the_photos_folder(
    store: Path, db: Path, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _photo(data_dir, b"photo")
    assert backup.main(["backup"]) == 0
    capsys.readouterr()
    assert backup.main(["list"]) == 0
    [only] = capsys.readouterr().out.split()
    assert backup.is_backup(only)


# --- Restoring photos. ---


def test_restore_downloads_missing_photos_and_keeps_existing_ones(
    store: Path, db: Path, data_dir: Path
) -> None:
    shared = b"shared"
    _put_photo(store, shared, "jpg")
    gone = _put_photo(store, b"only in the bucket", "webp")
    assert backup.main(["backup"]) == 0
    # A local file under a bucket name, with other bytes: restore must not replace it.
    here = _photo(data_dir, b"other bytes", as_content=shared)
    assert backup.main(["restore", "latest", "--replace"]) == 0
    photos = data_dir / "photos"
    assert (photos / gone).read_bytes() == b"only in the bucket"
    assert (photos / here).read_bytes() == b"other bytes"
    assert sorted(p.name for p in photos.iterdir()) == sorted([here, gone])
    assert _leftovers(data_dir) == sorted(p.name for p in data_dir.iterdir() if "before" in p.name)


def test_restore_on_an_empty_folder_makes_the_photo_folder(
    store: Path, db: Path, data_dir: Path
) -> None:
    name = _photo(data_dir, b"photo")
    assert backup.main(["backup"]) == 0
    shutil.rmtree(data_dir / "photos")
    for path in data_dir.glob("lifeboard.db*"):
        path.unlink()
    assert backup.main(["restore", "latest"]) == 0
    assert sorted(p.name for p in data_dir.iterdir() if p.name != "s3") == [
        "lifeboard.db",
        "photos",
    ]
    assert (data_dir / "photos" / name).read_bytes() == b"photo"


def test_restore_without_photos_in_the_bucket_makes_no_folder(
    store: Path, db: Path, data_dir: Path
) -> None:
    assert backup.main(["backup"]) == 0
    assert backup.main(["restore", "latest", "--replace"]) == 0
    assert not (data_dir / "photos").exists()


def test_a_bucket_photo_that_does_not_match_its_name_is_refused(
    store: Path, db: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    good = _put_photo(store, b"good")
    bad = _put_photo(store, b"changed in the bucket", "jpg", as_content=b"what it was")
    _put_photo(store, b"x", "gif", as_content=b"odd")  # not a photo name: ignored
    (store / "bucket" / "lifeboard" / "photos" / "notes.txt").write_bytes(b"x")
    assert backup.main(["backup"]) == 0
    assert backup.main(["restore", "latest", "--replace"]) == 1
    assert _rows(db) == ["first"]  # the database is restored; the message says so
    assert sorted(p.name for p in (data_dir / "photos").iterdir()) == [good]
    assert f"photo {bad} refused" in caplog.text
    assert "the database is restored" in caplog.text
    assert _leftovers(data_dir) == sorted(p.name for p in data_dir.iterdir() if "before" in p.name)


def test_a_refused_restore_downloads_no_photos(store: Path, db: Path, data_dir: Path) -> None:
    _put_photo(store, b"photo")
    assert backup.main(["backup"]) == 0
    assert backup.main(["restore", "latest"]) == 1  # no --replace
    assert not (data_dir / "photos").exists()
    assert [c for c in _calls(store) if c[0] == "copyto" and "/photos/" in c[1]] == []


def test_restore_with_the_app_answering_downloads_no_photos(
    store: Path, db: Path, data_dir: Path, app_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put_photo(store, b"photo")
    assert backup.main(["backup"]) == 0
    monkeypatch.setenv("BACKUP_APP_ADDR", f"127.0.0.1:{app_port}")
    assert backup.main(["restore", "latest", "--replace"]) == 1
    assert not (data_dir / "photos").exists()


def test_prune_and_photos_are_each_labelled_and_both_run_despite_os_errors(
    store: Path,
    db: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ran: list[str] = []

    def prune(bucket: object) -> None:
        ran.append("prune")
        raise backup.BackupError("bucket said no")

    def photos(bucket: object, folder: Path) -> None:
        ran.append("photos")
        raise PermissionError("photos folder")

    monkeypatch.setattr(backup, "prune", prune)
    monkeypatch.setattr(backup, "backup_photos", photos)
    assert backup.main(["backup"]) == 1
    assert ran == ["prune", "photos"]
    assert "deleting old backups: bucket said no" in caplog.text
    assert "the photos could not be uploaded: photos folder" in caplog.text
    assert "backup failed" not in caplog.text
    assert len(_objects(store)) == 1  # the database backup stays
