# 0017. Offline queue, POST /api/sync and the plugin sync contract

- Status: accepted
- Date: 2026-12-20
- Enforced by: `check_sync_handlers` (`api/lifeboard/core/sync.py`, run by `validate_plugins`); `api/tests/test_sync.py`, `api/tests/library/test_library_sync.py`, `web/shell/src/offline/queue.test.ts`, `web/shell/src/offline/rows.test.ts`, `web/shell/src/offline/shell.test.tsx`, `web/plugins/library/src/queue.fuzz.test.tsx`, `web/e2e/tests/offline.spec.ts`. The shared matching cases are `api/tests/library/fixtures/check_owned.json`.
- Source: `docs/ROADMAP.md`, M4 and the sync invariants (device-made UUIDs, upsert `PUT`, last write wins, soft deletes).

This changes the plugin contract (`api/lifeboard/core/plugin.py`, `web/shell/src/plugin.ts`). Tony's handoff of 2026-12-20 allows contract changes a milestone needs, with an ADR; he can still reverse it on return.

## Context
- A save without a connection failed at once. Books are added and checked in shops with no signal.
- Writes were already safe to send twice, so a queue needs no new conflict rules.

## Decision
- **Server contract.** A plugin may have `sync: list[SyncHandler]` (`HasSync`). A handler names a `kind` of row, the pydantic model of its `PUT` body and `apply(session, id, body) -> bool`: true when the row is now as sent, false when a newer one was kept. Library's handlers call the function its `PUT` route calls. Startup refuses a bad or repeated kind, a model that is not pydantic, or an async `apply`.
- **Route.** `POST /api/sync` takes up to 100 operations and answers one result each, in order: `applied`, `kept`, `refused` (with a reason) or `failed` (try again). Each operation has its own session, so one bad item changes nothing for the others. Login, CSRF, the 1 MiB limit and the JSON rules are those of every route.
- **Queue.** One IndexedDB entry per row, holding the whole `PUT` body. A newer version replaces the waiting one; an older one never does. While a row waits, later saves of it join the queue, so they cannot be overtaken. An entry leaves when the server has had the row in that version, or when the user discards it. `kept` and `refused` entries stay on the Sync screen with the reason. Only a refused one can be tried again: a kept one could only lose again.
- **Queued first.** A new row is stored before it is sent and taken out when the server has answered, so closing the app meanwhile loses nothing. For at most 10 seconds the entry is marked as held by its form: not sent by anyone else and not shown as unsent. A 401 or no answer leaves it waiting; any other refusal removes it and shows in the form.
- **Sending.** Under a Web Lock, so two tabs take turns. Without Web Locks (no secure context, where passkeys fail too) two tabs may send an entry twice, which the server takes as one. A 401 keeps everything.
- **What is queued.** New rows, and edits or deletes of a row that still waits. Changing a row the server has needs a connection: an edit re-reads the row and changes only the edited fields, and a whole body from an old copy would undo what another device changed.
- **Editing a row that waits.** Its first save may have reached the server with only the answer lost, and another device may have changed it since. When the server answers and its row is as new as the waiting one or newer, the edit goes the normal way. Once it is saved the waiting version is out of date: it is dropped if the server has had it (it is the first version, or the row that was re-read), and otherwise, as for an edit made offline, it becomes a kept entry that the Sync screen names. Otherwise the edit is made in the queue and is stamped one microsecond after the version it replaces, not with the current time. Every edit the app makes elsewhere is at least a millisecond later, so it wins whatever the clocks say, and the entry here is reported as kept.
- **Offline copy.** A plugin may have `pullOffline()` on the web side. Library pages through `GET /api/library/changes` by `(received_at, id)`, tombstones included. `received_at` is made strictly increasing inside the write lock, so the cursor never passes an unseen row.
- **Offline answers** say that they are offline and how old the copy is. No match reads "Not in the copy on this device", and without a complete copy it is an error. The matching rules are ported to TypeScript by hand and run against one fixture with the Python ones.
- **Files.** The same database has a store `files` (version 2) for binary uploads that wait, with count and size limits chosen by the plugin; the plugin sends them in its `pullOffline`, after the shell has sent the queue. Library photos use it (docs/plugins/ani-colle.md, step 5). Signing out counts and clears them like writes; an ended session keeps them. The Sync screen lists them (a refused one with its reason) with a Remove action, and the Sync badge counts them; discarding a queue entry drops the files that wait for its row, unless the server has that row or may have it (an entry that lost to a newer row, or replaced an older version). The database moved from version 1 to 2 to add the store: a tab still running the old bundle holds version 1 open, so it must be reloaded before it can queue again, and until then the new version waits for it to close.
- **End of a session.** An expired session drops the copies and keeps the queue. Signing out clears both, after a warning when something is unsent.

## Rejected
- Replaying the stored HTTP requests: no per-item result, and a queue tied to URLs.
- Background Sync: Chromium only, and it would send from the service worker, where nobody sees a 401.
- A library (Dexie, idb, TanStack Query persistence): the browser API covers what is needed in under 500 lines.
- Matching on the server only, or compiling the Python for the browser: the first does not work offline, the second costs megabytes.
- Queueing offline edits of saved rows as partial changes: a second write format, for a case that can wait.

## Consequences
- A change to `matching.py` starts in the shared fixture and must be made in `matching.ts` too. The port reads only the digits 0 to 9 and knows no NDL lookup, so offline an ISBN finds that ISBN only, never "a different edition".
- A device whose clock is ahead still wins over later edits elsewhere, as before.
- An offline edit that loses is lost as a whole, also where it touched other fields; the Sync screen names the book. Merging would need the queue to keep the changed fields.
- After 999 offline edits of one waiting row the microseconds reach the next millisecond, and the guarantee ends.
- A server that stops answering costs one long wait. For 15 seconds after that timeout, or until it answers, requests that this device can answer itself wait 2 seconds. Those short waits do not prolong the 15 seconds, so a slow server is found again. An offline answer on screen is asked again every 20 seconds and when the connection is back.
- While a waiting row that another device changed is still unsent, a search can match its old text in the list.
- The copy is readable by whoever can open the browser profile until the user signs out.
