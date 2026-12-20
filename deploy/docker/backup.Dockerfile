# The optional backup service (docs/OPERATIONS.md, ADR 0020).
# Build from the repo root: docker build -f deploy/docker/backup.Dockerfile .
FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
# The app's uid: a restored database belongs to the app, also on a volume this container fills first.
RUN useradd --system --uid 10001 --no-create-home lifeboard \
 && mkdir /data && chown lifeboard /data
COPY --from=rclone/rclone:1.76.1@sha256:62dae32d3bf7a5d665b6bdb184ae8a154f94a4ef3481de0172d9f25768166134 /usr/local/bin/rclone /usr/local/bin/rclone
COPY scripts/backup.py api/migrations/released.txt /app/
ENV DATA_DIR=/data HOME=/tmp PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER lifeboard
# `docker ps` shows "unhealthy" from a failed nightly backup until the next good one.
HEALTHCHECK --interval=60s --timeout=3s --retries=1 CMD ["test", "!", "-e", "/tmp/backup-failed"]
ENTRYPOINT ["python", "/app/backup.py"]
CMD ["run"]
