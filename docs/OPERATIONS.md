# Operations

## Database files

The database is `$DATA_DIR/lifeboard.db` (`/data` in Docker). It runs in WAL mode, so next to
it are `lifeboard.db-wal` (committed changes not yet copied into the main file) and
`lifeboard.db-shm` (the WAL index). Both belong to the database: leave them on the `/data`
volume and never delete them while the app runs.

The app switches the file to WAL on every new connection if it is not already, so a file
created by `make migrate` or restored from a backup in another journal mode is converted on
first use.

## Photo files

Ani Colle photos are files in `$DATA_DIR/photos/` (`/data/photos` in Docker), flat, each named
`<sha256 of its bytes>.<jpg|png|webp>`. The database holds only the rows (`library_photos`) that
point at them, so a restore needs both: the database and this folder. A file is written under a
temporary name (a dot, then `.tmp`) in the same folder, flushed, then renamed, so a copy of the
folder taken while the app runs holds whole files, plus at most a `.tmp` leftover to ignore. A file
is never changed after that, and the app never deletes one: deleting a photo only marks its row
deleted (the same bytes may belong to another row, and a deleted item can be restored). A photo
nobody wants any more therefore stays on disk; to reclaim the space, stop the app and remove the
files no row of `library_photos` names. The export (`GET /api/library/export`) lists each item's
photos with their file names, so the export plus this folder is a full copy of the collection.

## Backups

Optional. The `backup` container copies the database to an S3-compatible bucket every night at 18:00 UTC
(03:00 in Japan). Without the settings below it does not exist, and `make up` works as before. It is part of
the Docker stack only; `make dev` has no backups. Why it works this way: [ADR 0020](adr/0020-nightly-snapshots-with-rclone.md).

The commands here act on the live stack. They are Tony's, run from the live checkout; agents never run them
(`AGENTS.md`, Safety).

### Turning it on

1. Make a private bucket, and keys that can list, read, write and delete in that bucket only.
   On Amazon S3 that is `s3:ListBucket` on the bucket, and `s3:GetObject`, `s3:PutObject` and `s3:DeleteObject` on its objects.
2. Fill in the `BACKUP_*` lines in `.env` and add `COMPOSE_PROFILES=backup`. `.env.example` explains each. If your `.env`
   is older than these settings, copy the whole backup block from there.
3. Run `make up`. The first backup starts a minute later if there is none since the last 18:00 UTC.

To back up at once, or to see what is stored:

```sh
docker compose -p lifeboard --env-file .env -f deploy/docker/compose.yml run --rm backup backup
docker compose -p lifeboard --env-file .env -f deploy/docker/compose.yml run --rm backup list
```

To turn it off, run `make down`, remove `COMPOSE_PROFILES=backup` and run `make up`. In the other order the old
container keeps running.

### What a backup is

One plain SQLite file, `lifeboard/lifeboard-<UTC time>-<sha256>.db`. It is taken while the app runs, checked, uploaded,
downloaded again and compared. Only then the log says `backup stored`.

- **In it:** everything in the database, including passkeys (public keys) and sessions.
- **Not in it:** the photos (they are stored next to it, see below) and `.env`. Keep a copy of that file somewhere safe. A new `SESSION_SECRET` only signs you out.
- **Encryption:** the way to the bucket is encrypted when the endpoint is `https://`. The file itself is not encrypted
  by Life-Board, so the provider, and anyone with the bucket's keys, can read all of it. Amazon S3 encrypts its disks;
  for another provider, check. Never make the bucket public.

After each good backup, old ones are deleted: those that are older than 30 days while at least 30 newer ones exist
(`BACKUP_KEEP`). Other files in the bucket are never touched. A lifecycle rule in the bucket also works, with
`BACKUP_KEEP=0`; but it goes by age alone, so if backups stop it ends up deleting the last good one.

### Photos

Photos (the `photos` folder of the data directory, named `<sha256>.<jpg|png|webp>`) are copied as well, to the `photos` folder under the backup prefix in the same bucket, after each good
database backup. Only the ones the bucket does not have yet are uploaded, each is downloaded again and compared, and a file whose content
does not match its name is skipped with an `ERROR photo ... not uploaded` line and makes the run count as failed. Other files in the folder
(temp files) are ignored. No photos yet is fine. Details: [ADR 0021](adr/0021-photos-in-the-nightly-backup.md).

- **Never deleted.** `BACKUP_KEEP` only prunes the database files: a kept snapshot may refer to a photo that a newer database no longer
  has. Do not add a lifecycle rule for the `photos` folder. The bucket grows with your photos.
- **Same access.** Whoever can read the bucket can see the photos, as with the database.
- A photo added after tonight's run is stored tomorrow night. `run --rm backup backup` stores it at once.

### When it fails

Read the log with:

```sh
docker compose -p lifeboard --env-file .env -f deploy/docker/compose.yml logs backup
```

`docker ps` shows the container as `unhealthy`, and the log has a line with `backup failed:` and the reason. It tries
again every 10 minutes. A container that keeps restarting has a wrong or missing setting; the log names it. The dashboard does
not show a failed backup yet, so look now and then.

- `the backup is stored, but deleting old ones failed`: tonight's backup is fine. The keys may lack the delete permission.
- `Forbidden`, `SignatureDoesNotMatch`, `InvalidAccessKeyId` or `AccessDenied`: wrong keys, or keys without a permission from step 1.
- `NoSuchBucket` or `directory not found`: there is no such bucket. It is never created for you.
- `the database stayed locked`: another program had it open for writing. It is tried again.
- `the database is damaged`: nothing was uploaded. The older backups are still there.
- `photo <name> not uploaded`: that file's content does not match its name (a damaged or changed file). Nothing was changed in the
  bucket. Look at the file; the other photos and the database backup are fine, and the container stays unhealthy until it is
  fixed or removed.

### Restoring

```sh
docker compose -p lifeboard --env-file .env -f deploy/docker/compose.yml stop app
docker compose -p lifeboard --env-file .env -f deploy/docker/compose.yml run --rm --build backup restore latest --replace
make up
```

After the database, restore copies every photo that the bucket has and the data folder lacks into the `photos` folder, checking each against
the hash in its name. A photo that is already there is never replaced. A damaged one in the bucket (`photo <name> refused`) is
skipped, the rest still come, and the command exits with an error: the database is restored all the same.

Instead of `latest`, give a name from `list`. `latest` leaves out backups dated in the future, made while a clock was
wrong; the log names them. Nothing changes unless the download is complete, healthy and not from a
newer version of Life-Board. An older one is fine: the app upgrades it when it starts. Without `--replace` it refuses to
touch an existing database.

The app must be stopped. Restore refuses if it finds the app running or the database open, but it cannot see an app
that starts in the middle.

The old database stays in the same volume as `lifeboard.db.before-restore-<time>`. Delete it once you are happy.

Afterwards:

- Sign out and in again on every phone and browser that has the app: their offline copies may hold rows the restored
  database does not.
- Passkeys and sessions are those of the backup. If you removed a stolen passkey since then, it works again: issue a
  setup token with `--reset-passkeys` at once (command at the end of "Local development on Windows").

On a new machine: put `.env` back first, then run the restore command without `--replace`. Then run
`make pin-live CONFIRM_LIVE=1` once (`make up` refuses without it), and `make up`.

### By hand

With WAL, a plain `cp lifeboard.db` can miss committed data, which may still be only in `-wal`, and can copy a file that
is mid-write. SQLite itself takes a consistent copy while the app runs:

    sqlite3 lifeboard.db ".backup copy.db"

To put a copy back by hand, stop the app, move `lifeboard.db` and the files `-wal`, `-shm` and `-journal` next to it away together, and put the copy in place.

### Export by hand

The backups above are the safety net. Ani Colle also has a manual escape hatch: the **Download CSV** and **Download JSON**
links on its page (or `GET /api/library/export?format=csv|json` while signed in) save every item and collection as a
file you can open in a spreadsheet or keep. It is not a backup: it holds nothing of other apps, no passkeys and no picture files (it names each item's photo files; the pictures are in the photos folder, see above), and nothing
imports it back. If a download does not start, your session has probably expired: sign in again. The JSON also carries `stored_attrs` (the attrs as stored) and lists any damaged row as `damaged: true` with its raw columns. Details: [Ani Colle, step 6](plugins/ani-colle.md).

## The app on phones

The app installs from the browser menu ("Install app" or "Add to Home screen") when opened over HTTPS with a
certificate the phone trusts. After a deploy a phone gets the new version on its next visit; an open one
offers "Reload". Entries made offline wait on the phone, under Sync, until it reaches the server. They exist
only there, so clearing the browser's data or uninstalling the app loses them.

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

## Connecting an AI agent (MCP)

The app serves a read-only MCP server at `<PUBLIC_URL>/mcp` (streamable HTTP, [ADR 0015](adr/0015-mcp-python-sdk-stateless-http.md)).
A client needs the URL and one header, `Authorization: Bearer <MCP_TOKEN>`. For Claude Code, with
the token in the environment so it is not typed into a command or a file of the repo:

    claude mcp add --transport http --scope user life-board https://localhost/mcp \
      --header "Authorization: Bearer $MCP_TOKEN"

The shell fills in the token, and Claude Code stores it in your own user settings. Do not use
`--scope project`: that writes it to a file in the repo. With `make dev`, set `MCP_TOKEN`
yourself first (otherwise a throwaway one is generated) and use `http://localhost:5173/mcp`.
With `https://localhost`, the client must also trust Caddy's local CA; Claude Code runs on Node, which reads
extra certificates from the file named in `NODE_EXTRA_CA_CERTS`.

Then ask it something like "Do I already own volume 25 of ...?". To change the token, set a new
`MCP_TOKEN`, restart the app and add the server again. The old token stops working at once, and
browser logins are not affected.

What a refusal means:

- `401`: the header is missing or is not exactly `Bearer <MCP_TOKEN>`. The browser login does not count here.
- `421` or `403`: the request named a host, or came from a web page, other than `PUBLIC_URL` or this machine.
- `404`: the path is not exactly `/mcp` (no slash at the end). `405`: not a `POST`.

Every call writes one line to the app log. It has the names of the arguments, never their values:

    mcp call tool=library_check_owned outcome=ok ms=12 args=title

Outcomes: `ok`, `input_error` (the agent's mistake, and it was told), `unknown_tool`, `busy`,
`timeout`, `cancelled`, and `failed` or `invalid` (a bug in the plugin; the lines above say where).

## GitHub token

The GitHub plugin needs `GITHUB_TOKEN`. Without it the plugin says that it is not set up, and everything else works.

Make a fine-grained personal access token on GitHub (Settings, Developer settings, Personal access tokens):

- Resource owner: your personal account. Never a work organisation.
- Repository access: "All repositories", or the ones you want to see.
- Repository permissions, all "Read-only": **Pull requests**, **Issues**, **Actions** and **Commit statuses**.
  GitHub adds **Metadata** (read-only) by itself. No account permissions.
- Give it an expiry date.

A fine-grained token reaches the private repos of one owner only. The plugin looks at the repos of `mechworrior`
and of the account the token belongs to. If those are two accounts, make the token in `mechworrior`: the private
repos of the other one are then missing. A classic token would see both, but its `repo` scope can also write, so
do not use one.

Put the token in `.env` as `GITHUB_TOKEN=...` and restart the app. Compose hands every line of `.env` to the app,
so `compose.yml` needs no change. With `make dev`, set it in the shell instead.

The server asks GitHub a few seconds after it starts and then every 10 minutes. It keeps the answer in its own
database, and pages read only that. What the page can say:

- **GitHub refused the token**: it is wrong, expired or revoked. Set a new one and restart the app.
- **The token lacks a permission**: compare it with the list above.
- **The token cannot read the repos of ...**: GitHub refused a search there. Items found earlier stay, and may be
  out of date. When no owner can be read, the tile shows no counts.
- **GitHub did not send everything**: an item found earlier stays until a later, complete answer leaves it out.
- **CI unknown**: the token may not read Actions or Commit statuses, the PR is not among the 30 most recently
  updated, or GitHub gave a state that says nothing (such as "stale").
- **GitHub asked us to wait**: a rate limit. The server waits as long as GitHub says.

The first two are also an attention item, which the desktop home lists. They stay until a refresh works, also when
GitHub cannot be reached in the meantime; the log names every failure.

After any failure the last good data stays, with its age. CI state covers GitHub Actions and commit statuses. Checks
from other GitHub Apps are missing, because fine-grained tokens cannot read them.

The log has one line per refresh (`github refresh stored 12 items` or `github refresh failed: token_rejected`),
never the token.

## Local development on Windows

Run `make` from Git Bash. cmd.exe and PowerShell break the recipes, which use POSIX shell
syntax. If the `uv` on your PATH is older than the lockfile needs, run it through Python
instead: `make test UV="python -m uv"`. A `UV` value of several words is supported.

`make up`, `make down` and `make logs` act on the compose project `lifeboard`, which holds
the live data in its volumes, even when no containers exist. The guard,
`scripts/live_guard.py` (stdlib Python, run as each recipe's first line), fails closed: they
run only from the directory named in the pin file `~/.config/lifeboard/live-dir`, and only
when no `lifeboard` container's `com.docker.compose.project.working_dir` label names another
directory. With no pin, a pin naming another directory (a worktree, a `cp -r` copy, a nested
copy), disagreeing labels, or docker unreachable, they refuse unless you pass
`CONFIRM_LIVE=1` as a make argument (`make up CONFIRM_LIVE=1`; an exported or prefixed value
is ignored). The guard refuses the same way from Git Bash, PowerShell or cmd.exe, and if
Python is missing or the script fails, make stops. (`make up` also needs a POSIX `sh` on PATH:
without one it stops on a syntax error.) It runs `python` on Windows and `python3` elsewhere;
set `GUARD_PY=<interpreter>` to change that. After merging this guard, pin the
main checkout once: `make pin-live CONFIRM_LIVE=1` from it (it refuses while containers run
from another directory or docker is unreachable, even confirmed). Only `pin-live` writes the
pin; `up`, `down` and `logs` never do. A `COMPOSE_PROJECT_NAME` that lowercases to
`lifeboard` once stripped of other characters (`LifeBoard`, `life.board`) is guarded too,
although compose itself rejects such names rather than normalising them. To run a separate
stack from a worktree, give it its own project: `make up COMPOSE_PROJECT_NAME=lbtest` (Tony only,
unguarded; it also gets its own volumes). Agents: never run these; see `AGENTS.md` Safety. To move the live stack, `make down` from the old
directory, then `make pin-live CONFIRM_LIVE=1` and `make up` from the new one. A
non-default `LIVE_PIN` and `LIVE_LABELS_FROM=<file>` (or `UNREACHABLE`) are test hooks and work only with
`COMPOSE="echo ..."`: `echo` followed by plain words, with no `&&`, `;`, `$(...)` or quotes.
With any other `COMPOSE` (`docker compose`, `docker-compose`, `podman compose`; on the
command line or in the environment) they are refused, and a stub without a scratch
`LIVE_PIN` is refused too (the real pin path is refused even when given explicitly), so a
stubbed run never touches the real pin. The stub check covers only what reaches the guard
script: `$(...)` and backticks in `COMPOSE` are expanded by the shell before the guard runs.

Setup token for a passkey in the running stack (Tony's command, not for agents; `--reset-passkeys` if a device may be stolen):

```sh
docker compose -p lifeboard -f deploy/docker/compose.yml exec app python -m lifeboard.cli issue-setup-token [--reset-passkeys]
```

Agents: never run these; see `AGENTS.md` Safety.

## Repository gates

The repo is private on a personal GitHub plan, so branch protection is unavailable (the API
returns 403). CODEOWNERS and required checks are therefore advisory, not enforced: the real
gate is CI passing plus Tony's merge click. CODEOWNERS stays as documentation (decided by
Tony, 2026-11-07).
