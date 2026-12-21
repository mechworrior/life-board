# Architecture decision records

One page each: what was decided, why, what it was weighed against, and where it is enforced. A record may state only a decision that traces to a source (PR body, session report, commit, code, or the approved review-loop note). Its `Source:` line says which.

## Status

- **accepted**: binding. Do not undo it in a drive-by change.
- **proposed**: not binding until Tony decides. Raise it as a decision for Tony; do not act as if it were settled.
- **superseded**: history. It names its successor.

## Adding one

1. Take the next number and copy the format of an existing record: Status, Date, Enforced by, Source, Context, Decision, Rejected, Consequences.
2. Record only what you can cite. Anything new or unsourced is `Status: proposed` with the line "Needs Tony's decision."
3. Name the test or file that enforces it, or write "review only".
4. Link it from the PR that makes the change. To change a decision, add a record and mark the old one superseded.

## Index

| No. | Title | Status |
|---|---|---|
| [0001](0001-typescript-pinned-to-6-0.md) | TypeScript pinned to 6.0.x | accepted |
| [0002](0002-stateless-signed-webauthn-flow-ids.md) | Stateless signed WebAuthn flow ids | accepted |
| [0003](0003-setup-token-for-every-passkey-registration.md) | Setup token for every passkey registration, and recovery | accepted |
| [0004](0004-mcp-outside-api-with-own-bearer-token.md) | /mcp lives outside /api behind its own bearer token | accepted |
| [0005](0005-trusted-first-party-plugin-threat-model.md) | Trusted first-party plugin threat model | accepted |
| [0006](0006-read-only-summary-engine.md) | Read-only summary engine | accepted |
| [0007](0007-secret-rule-is-a-typo-guard.md) | Secret rule scope: a typo guard, not a strength guarantee | accepted |
| [0008](0008-released-migrations-are-immutable.md) | Released migrations are immutable | accepted |
| [0009](0009-no-docker-compose-during-review.md) | No docker compose during review or from a scratch checkout | accepted |
| [0010](0010-passkey-format-limits.md) | Passkey format limits | accepted |
| [0011](0011-json-body-middleware-and-no-5xx-corpus.md) | JSON body middleware for every /api route, with the no-5xx corpus | accepted |
| [0012](0012-hardening-stop-rule.md) | Hardening stop rule for input and secret validation | accepted |
| [0013](0013-agent-first-repo-structure.md) | Agent-first repo structure | accepted |
| [0014](0014-mcp-tool-contract.md) | MCP tool contract: typed, namespaced, read-only | accepted |
| [0015](0015-mcp-python-sdk-stateless-http.md) | MCP server: the official Python SDK over stateless HTTP | accepted |
| [0016](0016-entries-contract.md) | entries(): an optional way to read a plugin's records | accepted |
| [0017](0017-offline-queue-and-sync-contract.md) | Offline queue, POST /api/sync and the plugin sync contract | accepted |
| [0018](0018-hand-written-service-worker.md) | A small hand-written service worker | accepted |
| [0019](0019-background-jobs.md) | Background jobs: an optional list on the plugin, one thread per job | accepted |
| [0020](0020-nightly-snapshots-with-rclone.md) | Backups: nightly SQLite snapshots to a bucket, in their own container with rclone | accepted |
| [0021](0021-photos-in-the-nightly-backup.md) | Photos in the nightly backup | accepted |
