# Operations

## Database files

The database is `$DATA_DIR/lifeboard.db` (`/data` in Docker). It runs in WAL mode, so next to
it are `lifeboard.db-wal` (committed changes not yet copied into the main file) and
`lifeboard.db-shm` (the WAL index). Both belong to the database: leave them on the `/data`
volume and never delete them while the app runs.

The app switches the file to WAL on every new connection if it is not already, so a file
created by `make migrate` or restored from a backup in another journal mode is converted on
first use.

## Backups (M6)

With WAL, a plain `cp lifeboard.db` can miss committed data, which may still be only in
`-wal`, and can copy a file that is mid-write. Back up with SQLite itself, which takes a
consistent snapshot while the app keeps running:

    sqlite3 /data/lifeboard.db ".backup /backups/lifeboard-$(date +%F).db"

or, from SQL:

    VACUUM INTO '/backups/lifeboard-2026-01-01.db';

To restore, stop the app, replace `lifeboard.db`, delete any old `-wal`/`-shm` next to it,
and start the app again.

## WAL growth

A checkpoint copies the WAL back into the main file, but cannot reset it past a reader that
is still running. A summary that overruns its deadline has its running queries interrupted
so it does not pin the WAL; if `lifeboard.db-wal` keeps growing anyway, look for a long-lived
reader (the logs name plugins whose summaries time out). Interrupting only stops SQLite
statements: a summary hung in Python (a busy loop, or a blocking call outside SQLite) keeps
its read transaction open and pins the WAL until it returns or the app restarts.

## Slow summaries

`/api/summaries` answers for every plugin at once, so one slow plugin delays every tile by up
to the summary deadline (5s); the logs name the plugin. A later version may move to a summary
endpoint per plugin, or stream each result as it arrives.

## Local development on Windows

Run `make` from Git Bash. cmd.exe and PowerShell break the recipes, which use POSIX shell
syntax. If the `uv` on your PATH is older than the lockfile needs, run it through Python
instead: `make test UV="python -m uv"`. A `UV` value of several words is supported.

`make up`, `make down` and `make logs` act on the compose project `lifeboard`, which holds
the live data. They refuse to run from a linked git worktree (where agents and feature
branches usually work) unless you set `CONFIRM_LIVE=1`, so a stray command there cannot stop
or rebuild the stack that serves your real data. Run them from the main checkout.
