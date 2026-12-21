# Life-Board

A personal dashboard: one web app (a PWA on the phone, a browser tab on the desktop) that hosts small
apps as plugins, shows their notifications, and lets an AI agent read the same data over MCP.
Single user, passkey login. The roadmap lists the apps: Ani Colle (books, figures and goods; its plugin id is `library`), GitHub, Food, Fitness, later Email.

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

The guard `scripts/live_guard.py` fails closed (same in Git Bash, PowerShell and cmd.exe): `make up/down/logs` run only from the checkout pinned in
`~/.config/lifeboard/live-dir`. `make up` never writes the pin. The first time, run `make pin-live CONFIRM_LIVE=1` from the main checkout,
then `make up` and open https://localhost. With the stack down, `CONFIRM_LIVE=1` (a make argument) is the only gate on `pin-live`, so pin only from the live checkout. The stack serves the API and the built SPA behind Caddy and holds your live data. Configure through `.env`
(see `.env.example`). Backups, WAL and Windows notes: `docs/OPERATIONS.md`.

Setup token for a passkey in the running stack (Tony's command; `--reset-passkeys` if a device may be stolen):

```sh
docker compose -p lifeboard -f deploy/docker/compose.yml exec app python -m lifeboard.cli issue-setup-token [--reset-passkeys]
```

Agents: never run these; see `AGENTS.md` Safety.

## Checking your work

`make check` runs lint, unit tests, the generated-client check, the build and the e2e tests. It is
the gate CI runs; run it before pushing.

## More

- `AGENTS.md`: rules and layout for coding agents (and a good map for people).
- `docs/ROADMAP.md`: milestones and status.
- `docs/adr/`: why things are the way they are.
