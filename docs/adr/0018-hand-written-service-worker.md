# 0018. A small hand-written service worker

- Status: accepted
- Date: 2026-12-20
- Enforced by: `web/e2e/tests/offline.spec.ts` (offline reload, server down, update, nothing from `/api` cached) and `api/tests/test_spa.py` (cache headers and types).
- Source: `docs/ROADMAP.md`, M4 ("PWA install"); Tony's rule that new dependencies need approval.

## Context
- The app must open without a connection and be installable, without ever trapping a phone on an old version.
- `vite-plugin-pwa` 2.0.0 (MIT) supports Vite 8 but brings `workbox-build` 7.4.1 and its large dependency tree.

## Decision
- `web/shell/sw.js` is written by hand. A step in `vite.config.ts` adds the list of built files and a version hashed from their content. `make dev` has no worker.
- **Pages** come from the server whenever it answers within 4 seconds without a 5xx, else from the saved `index.html`. **Built files** come from the saved copy. `/api`, `/mcp` and the docs are not handled at all.
- **Updates.** Installing is all or nothing; a new version takes over at once. The three newest versions are kept, so an open tab can still load the rest of its own. The tab offers "Reload" and never reloads by itself, which would lose a half-filled form.
- **Headers.** `SpaCacheMiddleware` (`api/lifeboard/core/spa_cache.py`) marks `/assets/` immutable and everything else outside `/api` `no-cache`, `sw.js` above all.

## Rejected
- `vite-plugin-pwa` with Workbox: many packages for about 80 lines of worker.
- Serving pages from the cache first: every update would show one visit late.
- Waiting for all tabs to close before updating: an installed app may never close.

## Consequences
- The first open after a deploy can be blank if the connection dies right after the page itself has loaded: that page names new files this device does not have yet. Opening it again without a connection shows the saved version.
- Every device downloads the whole app at install, about 1.5 MB, most of it the barcode reader.
- A broken worker is replaced by the next deploy, because browsers always revalidate `sw.js`. To remove the worker for good, ship a `sw.js` that unregisters itself; deleting the file leaves the old one running.
