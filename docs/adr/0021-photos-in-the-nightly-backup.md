# 0021. Photos in the nightly backup

- Status: accepted
- Date: 2026-12-21
- Enforced by: `api/tests/test_backup.py` (photo tests), and CI's `backup` job (`.github/workflows/ci.yml`).
- Source: the 2026-12-21 trip rules; extends [ADR 0020](0020-nightly-snapshots-with-rclone.md), which stays in force.

The photos plugin work stores each photo in the `photos` folder of the data directory as `<sha256 of the bytes>.<jpg|png|webp>`, flat, and never changes
a file once it is written (temp name, then rename). A database backup alone would leave every photo reference dangling after a
restore on a new machine.

## Decision
- After a good database backup, `scripts/backup.py` uploads photos to the `photos` folder under the backup prefix in the same bucket, through the same
  rclone call and the same keys. Nothing in the image or the compose file changes.
- Only names that are 64 lowercase hex digits plus `.jpg`, `.png` or `.webp`, and regular files, count. Temp files and anything else
  in the folder are ignored. A missing folder is fine.
- The name is the SHA-256 of the content, so "the name is in the bucket" means "done": a night lists the bucket once and uploads
  only the names that are missing. No time stamp and no second file.
- Before an upload the file is hashed and must match its own name; if not it is skipped with an ERROR line. After the upload the
  object is downloaded and compared to that hash, as the database is. A photo failure fails the run the way a failed snapshot does
  (ERROR line, `unhealthy` container, retry in 10 minutes), but the other photos are still stored and the database backup stays.
  A failing bucket stops the photos at once.
- Uploads use rclone's `--immutable`: an object that already has the name is an error and is never replaced.
  If the upload is refused because the object appeared since the listing, that photo counts as already there: it is read back, and if it differs
  from the local file the run logs an ERROR and fails, but the object is never deleted or replaced and the other photos go on.
- A bucket photo is read back only when this run uploads it, so a damaged object already in the bucket under a good name is not re-checked
  by the backup (restore checks it).
- Photos are never deleted from the bucket by retention. A kept snapshot, even a 30-day-old one, may reference a photo that a newer
  database no longer has, and a photo is small next to losing a restorable picture. The one delete in this code is an object that
  this run wrote a moment ago and that did not read back correctly: left in place, its name would count as "done" for ever.
- Restore, after the database is swapped in, downloads every bucket photo that is missing locally into `DATA_DIR/photos` (made if
  missing), through a temp folder in the data folder, and renames it into place only when its SHA-256 matches its name. An existing
  local file is never replaced. A bucket photo that does not match its name is refused with an ERROR line; the others still
  come, the command exits 1, and the message says that the database is restored. The refusals before the swap (app running, database
  open, no `--replace`) apply unchanged, and no photo is downloaded then.

## Rejected
- rclone's own hash check (`copy --checksum`, `check`): on S3 the stored hash is an ETag, which is not the MD5 for multipart or
  encrypted objects and differs by provider. Download-and-compare is the same proof for every bucket, and only new photos are read back.
- `rclone sync` or `copy` of the whole folder: it would also upload temp files, replace objects, and `sync` deletes.
- Restoring only the photos a snapshot references: it would need to read the plugin tables from the backup. All of them is simpler and
  safe: names are content hashes.
- A new variable for the photo folder or on/off switch: the folder is fixed by the app, and an empty one costs nothing.

## Consequences
- The bucket also holds your photos, with the same access as the database (see `docs/OPERATIONS.md`). They are not encrypted by us.
- The bucket grows with the photos and is never shortened by `BACKUP_KEEP`. A lifecycle rule on the `photos` folder would break restore of
  old snapshots; do not add one.
- A photo added after the nightly run is stored the next night.
- Each night reads every photo that is not in the bucket yet, once, and nothing else.
