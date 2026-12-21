"""Nightly database snapshots to an S3-compatible bucket, and restoring one (ADR 0020).

Runs in the `backup` container (deploy/docker/backup.Dockerfile): stdlib Python plus rclone.
How to use it: docs/OPERATIONS.md. Exit 0: done. 1: failed, see the last log line. 2: bad setup.

An object is named lifeboard-<UTC time>-<sha256 of its content>.db, so a damaged or cut-off
object never matches its own name. It is a plain SQLite file.

Photos (ADR 0021) are copied next to it, as <prefix>/photos/<sha256>.<jpg|png|webp>, the same
name they have in DATA_DIR/photos. A name that is its own content's hash needs no time and no
second file: present in the bucket means done. They are never deleted from the bucket.
"""

import argparse
import hashlib
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep

RCLONE = ["rclone"]
REVISIONS = Path(__file__).with_name("released.txt")  # copied in from api/migrations
FAILED = Path("/tmp/backup-failed")  # the image's health check looks for it

NIGHTLY = timedelta(hours=18)  # 18:00 UTC is 03:00 in Japan
POLL_S = 60.0  # short naps and the wall clock: a computer that slept still notices the time
RETRY_S = 600.0
RCLONE_LIMIT_S = 3600
LOCK_WAIT_S = 30.0
CLOCK_SLACK = timedelta(minutes=5)  # between the machine that backed up and this one
KEEP = 30

# The first five say whether backups are set up at all.
SETTINGS = (
    "BACKUP_S3_ENDPOINT",
    "BACKUP_S3_REGION",
    "BACKUP_S3_BUCKET",
    "BACKUP_S3_ACCESS_KEY_ID",
    "BACKUP_S3_SECRET_ACCESS_KEY",
    "BACKUP_S3_PREFIX",
    "BACKUP_KEEP",
)
_NAME = re.compile(r"lifeboard-(\d{8}T\d{6}Z)-([0-9a-f]{64})\.db")
_TIME = "%Y%m%dT%H%M%SZ"
_PHOTO = re.compile(r"([0-9a-f]{64})\.(?:jpg|png|webp)")  # the app's layout; all else is ignored

log = logging.getLogger("backup")


class BackupError(Exception):
    """Something failed or was refused; the message is for the operator."""


class AfterError(BackupError):
    """The database backup itself succeeded, but a step after it did not."""


class PruneError(AfterError):
    """Old backups could not be deleted."""


class PhotoError(AfterError):
    """Some photos are not in the bucket (backup) or not on disk (restore)."""


class SetupError(BackupError):
    """The BACKUP_* variables don't fit together."""


def utc_now() -> datetime:
    return datetime.now(UTC)


# --- Settings and rclone. ---


@dataclass(frozen=True)
class Bucket:
    endpoint: str
    region: str
    name: str
    prefix: str
    keep: int
    key_id: str = field(repr=False)
    secret: str = field(repr=False)

    def rclone(self, *args: str) -> str:
        """Run rclone and return its output. Credentials go by environment, never as arguments."""
        options = {
            "type": "s3",
            "provider": "Other" if self.endpoint else "AWS",
            "endpoint": self.endpoint,
            "region": self.region,
            "access_key_id": self.key_id,
            "secret_access_key": self.secret,
            "env_auth": "" if self.key_id else "true",
            "no_check_bucket": "true",  # else rclone creates a missing (mistyped) bucket
        }
        env = {k: v for k, v in os.environ.items() if not k.startswith("RCLONE_")}
        env |= {f"RCLONE_CONFIG_BACKUP_{k.upper()}": v for k, v in options.items() if v}
        limits = ["--contimeout", "15s", "--timeout", "2m", "--low-level-retries", "3"]
        try:
            done = subprocess.run(
                [*RCLONE, *args, "--config", os.devnull, *limits],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=RCLONE_LIMIT_S,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BackupError(f"rclone {args[0]} did not run: {exc}") from None
        if done.returncode:
            said = " | ".join(done.stderr.strip().splitlines()[-3:])
            for value in (self.secret, self.key_id):
                if value:
                    said = said.replace(value, "***")
            raise BackupError(f"rclone {args[0]} failed (exit {done.returncode}): {said}")
        return done.stdout

    def path(self, name: str = "") -> str:
        return f"backup:{self.name}/{self.prefix}/{name}".rstrip("/")

    def names(self) -> list[str]:
        """The backups this tool made, oldest first; any other object is ignored."""
        listed = self.rclone("lsf", self.path(), "--files-only").splitlines()
        return sorted(name for name in listed if is_backup(name))

    def photo_names(self) -> set[str]:
        """The photos in the bucket. Only names of the right form count."""
        listed = self.rclone("lsf", self.path("photos"), "--files-only").splitlines()
        return {name for name in listed if _PHOTO.fullmatch(name)}


def load_bucket() -> Bucket:
    """The bucket from the environment. Empty counts as unset."""
    values = [os.environ.get(name, "").strip() for name in SETTINGS]
    if not any(values[:5]):
        raise SetupError("backups are not set up: no BACKUP_S3_* variable is set")
    endpoint, region, bucket, key_id, secret, prefix, keep = values
    if not bucket or "/" in bucket:
        raise SetupError("set BACKUP_S3_BUCKET to the name of the bucket, without a folder")
    if endpoint and not re.match(r"https?://.", endpoint):
        raise SetupError("BACKUP_S3_ENDPOINT must start with https:// (or http://)")
    if not endpoint and not region:
        raise SetupError("set BACKUP_S3_ENDPOINT, or only BACKUP_S3_REGION for Amazon S3")
    if bool(key_id) != bool(secret) or (endpoint and not key_id):
        raise SetupError("set both BACKUP_S3_ACCESS_KEY_ID and BACKUP_S3_SECRET_ACCESS_KEY")
    if not re.fullmatch(r"[0-9]{0,5}", keep):
        raise SetupError("BACKUP_KEEP must be a whole number up to 99999, 0 to never delete")
    if endpoint.startswith("http://"):
        log.warning("BACKUP_S3_ENDPOINT is http: the data is not encrypted on the way")
    return Bucket(
        endpoint=endpoint,
        region=region,
        name=bucket,
        prefix=prefix.strip("/") or "lifeboard",
        keep=int(keep or KEEP),
        key_id=key_id,
        secret=secret,
    )


# --- Names and checks. ---


def object_name(taken: datetime, digest: str) -> str:
    return f"lifeboard-{taken.strftime(_TIME)}-{digest}.db"


def taken_at(name: str) -> datetime:
    match = _NAME.fullmatch(name)
    if not match:
        raise ValueError(name)
    return datetime.strptime(match[1], _TIME).replace(tzinfo=UTC)


def is_backup(name: str) -> bool:
    try:
        taken_at(name)
    except ValueError:
        return False
    return True


def split_by_clock(names: list[str]) -> tuple[list[str], list[str]]:
    """The names up to now, and those from the future: made while some clock was wrong."""
    limit = utc_now() + CLOCK_SLACK
    past = [name for name in names if taken_at(name) <= limit]
    return past, [name for name in names if name not in past]


def file_hash(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def known_revisions() -> set[str]:
    """Every migration this version of the app has (api/migrations/released.txt)."""
    lines = REVISIONS.read_text(encoding="utf-8").splitlines()
    return {line.split()[0] for line in lines if line.strip() and not line.startswith("#")}


def check_database(path: Path) -> str:
    """The schema revision of a healthy Life-Board database; anything else raises."""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        problems = [row[0] for row in db.execute("PRAGMA integrity_check(5)")]
        if problems != ["ok"]:
            raise BackupError(f"the database is damaged: {'; '.join(problems)}")
        try:
            rows = db.execute("SELECT version_num FROM alembic_version").fetchall()
        except sqlite3.OperationalError:
            rows = []
    if len(rows) != 1:
        raise BackupError("this is not a Life-Board database (no schema revision)")
    return rows[0][0]


# --- Backup. ---


def take_snapshot(source: Path, target: Path) -> None:
    """A consistent copy of a database in use, as one file without a WAL.

    Read-only, so a missing database is an error and not a new empty file. The backup API copies
    in one read transaction, which writers don't wait for in WAL mode.
    """

    def stop_if_locked(status: int, _remaining: int, _total: int) -> None:
        # SQLite has waited LOCK_WAIT_S by now; `backup` would go on for ever.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise BackupError("the database stayed locked by another program")

    uri = f"{source.as_uri()}?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=LOCK_WAIT_S)) as live,
        closing(sqlite3.connect(target)) as copy,
    ):
        live.backup(copy, progress=stop_if_locked)
        copy.execute("PRAGMA journal_mode=DELETE")


def backup(bucket: Bucket, database: Path) -> None:
    """Snapshot, check, upload, then read the object back: only that counts as a backup."""
    with tempfile.TemporaryDirectory(prefix="lifeboard-backup-") as folder:
        snapshot, returned = Path(folder, "snapshot.db"), Path(folder, "returned.db")
        taken = utc_now()
        take_snapshot(database, snapshot)
        revision = check_database(snapshot)
        digest = file_hash(snapshot)
        name = object_name(taken, digest)
        try:
            bucket.rclone("copyto", str(snapshot), bucket.path(name))
            bucket.rclone("copyto", bucket.path(name), str(returned))
            if file_hash(returned) != digest:
                raise BackupError("the uploaded object does not match the snapshot")
            if name not in bucket.names():
                raise BackupError("the uploaded object is not listed in the bucket")
        except BackupError:
            # Restore would refuse a bad object anyway: its content doesn't match its name.
            try:
                bucket.rclone("deletefile", bucket.path(name))
            except BackupError as exc:
                log.warning("could not remove %s after the failure: %s", name, exc)
            raise
        size = snapshot.stat().st_size
    log.info("backup stored: %s (%d bytes, schema %s)", name, size, revision)


def backup_photos(bucket: Bucket, photos: Path) -> None:
    """Upload the photos that the bucket does not have yet; never delete or overwrite one.

    A name is the SHA-256 of the content, so a name in the bucket means that photo is done. A
    file whose content does not match its name is reported and left out. Each upload is
    downloaded again and compared, like the database. A bad file counts as a failed run, but
    the others are still stored; a failing bucket stops at once.
    """
    if not photos.is_dir():  # no photo was ever added
        return
    local = sorted(p for p in photos.iterdir() if _PHOTO.fullmatch(p.name) and p.is_file())
    if not local:
        return
    there = bucket.photo_names()
    new, bad = 0, 0
    with tempfile.TemporaryDirectory(prefix="lifeboard-photos-") as folder:
        returned = Path(folder, "returned")
        for path in local:
            if path.name in there:
                continue
            digest = path.name.split(".")[0]
            try:
                if file_hash(path) != digest:
                    raise BackupError("its content does not match its name: damaged or changed")
            except (BackupError, OSError) as exc:
                log.error("photo %s not uploaded: %s", path.name, exc)
                bad += 1
                continue
            target = bucket.path(f"photos/{path.name}")
            # --immutable: an object that appeared meanwhile is an error, never replaced.
            try:
                bucket.rclone("copyto", str(path), target, "--immutable")
            except BackupError:
                # Refused because the object appeared since the listing? Then it is not ours
                # to touch: read it back, never delete or replace it, and go on with the rest.
                if path.name not in bucket.photo_names():
                    raise
                try:
                    bucket.rclone("copyto", target, str(returned))
                    same = file_hash(returned) == digest
                except OSError:
                    same = False
                returned.unlink(missing_ok=True)
                if not same:
                    log.error(
                        "photo %s is in the bucket but differs from the local file", path.name
                    )
                    bad += 1
                continue
            try:
                bucket.rclone("copyto", target, str(returned))
                if file_hash(returned) != digest:
                    raise BackupError("the uploaded object does not match the photo")
            except BackupError:
                # The only delete: this run made that object, and it is provably bad.
                # Left, it would count as done for ever. A good object is never touched.
                try:
                    bucket.rclone("deletefile", target)
                except BackupError as exc:
                    log.warning("could not remove %s after the failure: %s", path.name, exc)
                raise
            returned.unlink()
            new += 1
    log.info("photos stored: %d new, %d already there", new, len(local) - new - bad)
    if bad:
        raise PhotoError(f"{bad} photo(s) not backed up: see the lines above")


def after_backup(bucket: Bucket, database: Path) -> None:
    """After a good database backup: delete old ones, upload photos. Both run and are reported."""
    problems: list[str] = []
    steps = (
        ("deleting old backups", lambda: prune(bucket)),
        (
            "the photos could not be uploaded",
            lambda: backup_photos(bucket, database.parent / "photos"),
        ),
    )
    for label, step in steps:
        try:
            step()
        except AfterError as exc:
            problems.append(str(exc))
        except (BackupError, OSError) as exc:
            problems.append(f"{label}: {exc}")
    if problems:
        raise AfterError("; ".join(problems))


def prune(bucket: Bucket) -> None:
    """Delete backups that are both beyond the newest `keep` and older than `keep` days."""
    if not bucket.keep:
        return
    limit = utc_now() - timedelta(days=bucket.keep)
    try:
        past, _ = split_by_clock(bucket.names())
        for name in past[: -bucket.keep]:
            if taken_at(name) < limit:
                bucket.rclone("deletefile", bucket.path(name))
                log.info("old backup deleted: %s", name)
    except BackupError as exc:
        raise PruneError(f"the backup is stored, but deleting old ones failed: {exc}") from None


def run_nightly(bucket: Bucket, database: Path) -> None:
    """Back up whenever the bucket has nothing since the last 18:00 UTC. Never returns."""
    done = None
    unfinished = False  # the last try failed, and may have left a bad object with a new name
    nap = POLL_S  # first let the app create or upgrade the database
    while True:
        sleep(nap)
        nap = POLL_S
        now = utc_now()
        due = now.replace(hour=0, minute=0, second=0, microsecond=0) + NIGHTLY
        if due > now:
            due -= timedelta(days=1)
        if done == due:  # not `>=`: a clock that was ahead for a while would stop all backups
            continue
        try:
            if unfinished or not any(due <= taken_at(n) <= now for n in bucket.names()):
                unfinished = True
                backup(bucket, database)
                unfinished = False
            # Also when the backup was there already: the last try may have failed after it.
            after_backup(bucket, database)
            done = due
            FAILED.unlink(missing_ok=True)
        except (BackupError, OSError, sqlite3.Error) as exc:
            what = exc if isinstance(exc, AfterError) else f"backup failed: {exc}"
            log.error("%s; next try in %d minutes", what, RETRY_S // 60)
            FAILED.touch()
            nap = RETRY_S


# --- Restore. ---


def refuse_running_app() -> None:
    """BACKUP_APP_ADDR (host:port, set by compose) has an address only while the app runs."""
    host, _, port = os.environ.get("BACKUP_APP_ADDR", "").strip().rpartition(":")
    if not host:
        return
    try:
        socket.create_connection((host, int(port)), timeout=3).close()
    except socket.gaierror:
        return  # no such container
    except OSError:
        pass  # it exists but does not answer: starting, or stuck
    raise BackupError("the app is running: stop it first")


def close_database(database: Path, folder: Path) -> None:
    """Merge the WAL into the old database, which SQLite allows only if nothing has it open."""
    sides = [database.with_name(database.name + suffix) for suffix in ("-wal", "-journal")]
    for side in sides:
        if side.exists():
            shutil.copyfile(side, folder / side.name)
    empty = database.stat().st_size == 0
    with closing(sqlite3.connect(database, timeout=0)) as db:
        try:
            db.execute("PRAGMA journal_mode=DELETE").fetchone()
        except sqlite3.DatabaseError as exc:
            code = exc.sqlite_errorcode & 0xFF
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise BackupError("the database is open: stop the app first") from None
            if code not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            log.warning("the old database is unreadable (%s); keeping its files as they are", exc)
        else:
            if not empty:
                return
    for side in sides:  # SQLite deletes them when it closes an unreadable or empty database
        if (folder / side.name).exists() and not side.exists():
            os.rename(folder / side.name, side)


def restore(bucket: Bucket, database: Path, name: str, replace: bool) -> None:
    suffixes = ("", "-wal", "-shm", "-journal")
    files = [database.with_name(database.name + suffix) for suffix in suffixes]
    if any(file.exists() for file in files) and not replace:
        raise BackupError(f"{database} exists; pass --replace to swap it (the old one is kept)")
    refuse_running_app()
    if name == "latest":
        names, future = split_by_clock(bucket.names())
        if future:
            log.warning("ignored, their time is in the future: %s", ", ".join(future))
        if not names:
            raise BackupError(
                "every backup's time is in the future; check the clock, or restore one by its name"
                if future
                else f"there are no backups in {bucket.name}/{bucket.prefix}"
            )
        name = names[-1]
    if not is_backup(name):
        raise BackupError(f"{name!r} is not the name of a backup (see `list`)")

    for stale in database.parent.glob(".restore-*"):  # a restore that was killed
        shutil.rmtree(stale)
    # In the data folder, so that the swap is a rename.
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=database.parent) as folder:
        download = Path(folder, "download.db")
        bucket.rclone("copyto", bucket.path(name), str(download))
        if object_name(taken_at(name), file_hash(download)) != name:
            raise BackupError(f"{name} does not match the hash in its name: damaged or changed")
        revision = check_database(download)
        if revision not in known_revisions():
            raise BackupError(
                f"{name} has schema {revision}, which this version does not know: it was made "
                "by a newer version of Life-Board. Update the checkout and rebuild first"
            )
        refuse_running_app()
        if database.exists():
            close_database(database, Path(folder))
        swap(files, download)
    log.info("restored %s (schema %s); the app upgrades the schema when it starts", name, revision)
    try:
        restore_photos(bucket, database.parent)
    except PhotoError:
        raise
    except BackupError as exc:
        raise PhotoError(f"the database is restored, but the photos are not: {exc}") from None


def restore_photos(bucket: Bucket, data: Path) -> None:
    """Download every bucket photo that is missing here; an existing file is never replaced.

    Each one is checked against the hash in its name before it is put in place. The database is
    restored already, so a bad one is reported and the others still come.
    """
    wanted = sorted(bucket.photo_names())
    photos = data / "photos"
    missing = [name for name in wanted if not (photos / name).exists()]
    if not missing:
        log.info("photos: all %d are here already", len(wanted))
        return
    photos.mkdir(exist_ok=True)
    bad = 0
    # In the data folder, next to the photos: the final step is a rename. Removed on every exit.
    with tempfile.TemporaryDirectory(prefix=".restore-photos-", dir=data) as folder:
        for name in missing:
            download = Path(folder, name)
            bucket.rclone("copyto", bucket.path(f"photos/{name}"), str(download))
            if file_hash(download) != name.split(".")[0]:
                log.error("photo %s refused: it does not match the hash in its name", name)
                bad += 1
                continue
            if (photos / name).exists():  # something put it there meanwhile
                continue
            os.replace(download, photos / name)
    log.info("photos restored: %d of %d missing", len(missing) - bad, len(missing))
    if bad:
        raise PhotoError(
            f"the database is restored, but {bad} damaged photo(s) in the bucket were not restored"
        )


def swap(files: list[Path], download: Path) -> None:
    """Rename the old files out of the way and the new one into place, or undo it all."""
    database = files[0]
    kept = f"{database.name}.before-restore-{utc_now().strftime(_TIME)}"
    moved: list[tuple[Path, Path]] = []
    try:
        for file in files:
            if file.exists():
                target = database.with_name(kept + file.name.removeprefix(database.name))
                if target.exists():
                    raise BackupError(f"{target} already exists; try again")
                moved.append((file, target))
                file.rename(target)
        os.replace(download, database)
    except BaseException:  # Ctrl-C too
        for file, target in reversed(moved):
            if target.exists():
                target.rename(file)
        raise
    if moved:
        log.info("the replaced database is kept as %s", kept)


# --- Command line. ---


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="backup", description="Life-Board backups")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="back up every night, forever (the container's default)")
    commands.add_parser("backup", help="back up now")
    commands.add_parser("list", help="print the stored backups, oldest first")
    restoring = commands.add_parser("restore", help="put a backup in place; stop the app first")
    restoring.add_argument("name", help="a name printed by `list`, or `latest`")
    restoring.add_argument(
        "--replace", action="store_true", help="swap an existing database, keeping the old file"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
    database = Path(os.environ.get("DATA_DIR") or "/data").resolve() / "lifeboard.db"
    try:
        bucket = load_bucket()
        if args.command == "run":
            run_nightly(bucket, database)
        work: dict[str, Callable[[], object]] = {
            "backup": lambda: (backup(bucket, database), after_backup(bucket, database)),
            "list": lambda: print("\n".join(bucket.names())),
            "restore": lambda: restore(bucket, database, args.name, args.replace),
        }
        work[args.command]()
    except SetupError as exc:
        log.error("%s", exc)
        return 2
    except AfterError as exc:
        log.error("%s", exc)
        return 1
    except (BackupError, OSError, sqlite3.Error) as exc:
        log.error("%s failed: %s", args.command, exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
