# 0020. Backups: nightly SQLite snapshots to a bucket, in their own container with rclone

- Status: accepted
- Date: 2026-12-20
- Enforced by: `api/tests/test_backup.py`, `api/tests/test_backup_packaging.py`, and CI's `backup` job (`.github/workflows/ci.yml`).
- Extended by: [ADR 0021](0021-photos-in-the-nightly-backup.md) (photos are stored next to the snapshots).
- Source: `docs/ROADMAP.md`, M6, and the 2026-12-20 handoff: plain nightly snapshots, not Litestream; any S3-compatible bucket; no cloud SDK in app code.

rclone is a new tool in the stack, but not a dependency of the app. Tony can still reverse the choice on return.

## Context
- The database runs in WAL mode, so copying its file can miss committed rows or catch it mid-write.
- The bucket may be Amazon S3 (M8, with an IAM role instead of keys) or any other provider.
- The live stack runs `make up` today. It must notice nothing until Tony opts in.

## Decision
- `scripts/backup.py` (stdlib Python) does the work and calls a pinned `rclone` binary for every request to the bucket. `deploy/docker/backup.Dockerfile` puts both on `python:3.12-slim`.
- It is the compose service `backup` behind the profile `backup`. `COMPOSE_PROFILES=backup` in `.env` turns it on for `make up`, `make down` and `make logs` together, so the Makefile and the live-stack guard do not change.
- A snapshot uses SQLite's backup API, gets `PRAGMA integrity_check`, is uploaded, then downloaded again and compared. Only then does it count.
- The object name holds the time and the SHA-256 of the content: `lifeboard-<UTC time>-<sha256>.db`. There is no second file to lose, and a damaged object cannot match its own name.
- Restore checks that hash, the integrity and the schema revision before it touches anything. The image carries `api/migrations/released.txt`, so a snapshot from a newer version is refused. An older one is upgraded by the app when it starts.
- Restore renames the old database, never deletes it. It refuses while the app's name resolves on the compose network, and while SQLite says that any connection is open.
- Retention deletes a backup only when it is older than `BACKUP_KEEP` days and at least `BACKUP_KEEP` newer ones exist, after a good backup, and only names of the form above in its own folder. A delete that is refused counts as a failure until it works.
- The time is fixed at 18:00 UTC (03:00 in Japan). The loop asks the bucket whether a backup exists since then, so a restart does not repeat one and a computer that was off catches up. Names dated in the future (a clock was wrong) do not count, neither there nor for `restore latest`.

## Rejected
- Litestream: decided against in the handoff. It also adds a process that writes next to the app all day.
- A Python script with boto3: seven packages to lock and update, for four commands. rclone is one static binary (MIT, released monthly, amd64 and arm64).
- Signing the S3 requests by hand: no dependency at all, but our own code for signatures, retries, provider quirks and IAM roles, in the one place that must not be wrong.
- The AWS CLI: a much larger install for the same four commands. s5cmd: no release since 2024-12.
- Only a lifecycle rule in the bucket: it deletes by age alone, so when backups stop it deletes the last good ones. It is fine as an addition, with `BACKUP_KEEP=0`.
- `VACUUM INTO`: also consistent, but it rewrites the file and may renumber rowids. The backup API copies pages as they are.
- Encrypting before the upload: a lost key would make every backup useless. Not done; `docs/OPERATIONS.md` says what that means.

## Consequences
- The bucket's owner, and anyone with its keys, can read the whole database.
- Each backup is a full copy, uploaded and downloaded once a night. That suits a database of megabytes.
- A failure shows as an ERROR line and an "unhealthy" container, not yet on the dashboard.
- MinIO stopped publishing images and archived its repository in 2026. CI uses `pgsty/silo`, the maintained fork of the same server (AGPL-3.0), pinned by digest. It runs only in CI and is not part of what we ship.
- rclone and the base image are pinned by digest, so updating them is a manual step.
