# Life-Board

A personal dashboard: one web app (a PWA on the phone, a browser tab on the desktop) that hosts small
apps as plugins, shows their notifications, and lets an AI agent read the same data over MCP.
Single user, passkey login. The roadmap lists the apps: Library, GitHub, Food, Fitness, later Email.

## Quick start

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), Node and pnpm. On Windows use Git Bash.

```sh
make install
make dev                  # API on :8000, Vite on :5173
make issue-setup-token    # prints a one-time token to register your first passkey
```

Open http://localhost:5173 and register a passkey with that token. `make dev` generates throwaway
secrets when `SESSION_SECRET` and `MCP_TOKEN` are unset, so restarting signs you out.

## Running in Docker

From the directory the live stack runs from (the first `make up` pins it; a worktree or scratch copy is refused
unless `CONFIRM_LIVE=1`): `make up`, then open https://localhost. It serves the API and the built SPA behind Caddy and holds your live data. Configure through `.env`
(see `.env.example`). Backups, WAL and Windows notes: `docs/OPERATIONS.md`.

## Checking your work

`make check` runs lint, unit tests, the generated-client check, the build and the e2e tests. It is
the gate CI runs; run it before pushing.

## More

- `AGENTS.md`: rules and layout for coding agents (and a good map for people).
- `docs/ROADMAP.md`: milestones and status.
- `docs/adr/`: why things are the way they are.
