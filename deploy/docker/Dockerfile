# Build from the repo root: docker build -f deploy/docker/Dockerfile .

# ---- web: build the SPA ----
FROM node:24-slim AS web
RUN npm i -g pnpm@12.16.1
WORKDIR /web
# Lockfile-only layer: re-fetches packages only when the lockfile changes.
COPY web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm fetch
COPY web/ ./
RUN pnpm install --frozen-lockfile --offline \
 && pnpm --filter @lifeboard/shell build

# ---- api-build: resolve and install the Python env ----
FROM python:3.12-slim AS api-build
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=api/uv.lock,target=uv.lock \
    --mount=type=bind,source=api/pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-editable --no-dev
COPY api/ /app/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable --no-dev
# SPA goes inside the installed package, where lifeboard.main looks for static/.
COPY --from=web /web/shell/dist /app/.venv/lib/python3.12/site-packages/lifeboard/static

# ---- runtime ----
FROM python:3.12-slim
RUN useradd --system --uid 10001 --create-home --home-dir /home/lifeboard lifeboard \
 && mkdir /data && chown lifeboard /data
WORKDIR /app
COPY --from=api-build /app/.venv /app/.venv
# Alembic reads [tool.alembic] from pyproject.toml; the package doesn't ship migrations.
COPY api/pyproject.toml /app/pyproject.toml
COPY api/migrations /app/migrations
COPY --chmod=755 deploy/docker/entrypoint.sh /app/entrypoint.sh
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/data PYTHONUNBUFFERED=1
USER lifeboard
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=5 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
ENTRYPOINT ["/app/entrypoint.sh"]
