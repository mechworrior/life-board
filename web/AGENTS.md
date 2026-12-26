# Frontend rules (web/)

TypeScript 6.0, Vite + React SPA, TanStack Router (file-based) and Query, Tailwind v4 + shadcn/ui,
lucide-react, Vitest, Biome, pnpm 12 workspace. Root rules: `../AGENTS.md`.

## Stack

- TypeScript stays on 6.0.x (ADR 0001); `web/shell/src/architecture.test.ts` checks the pin. Don't upgrade.
<!-- failure: TS 7.x breaks openapi-typescript 7.13, which calls the TS API -->
- Lint and format with Biome (`pnpm lint`), types with `pnpm typecheck`.
- Icons are lucide components (`LucideIcon`), not strings.

## Plugins and registries

- Plugin packages are `@lifeboard/plugin-<id>` in `plugins/<id>`; id = folder = package suffix = server id.
- Plugins depend on `@lifeboard/api-client`, never on `@lifeboard/shell` or each other. Enforced by the Biome
  `noRestrictedImports` override in `biome.json` and by `architecture.test.ts`.
- `shell/src/registry.ts` must list every `plugins/*` folder except the `dummy` scaffold template (tested). The shell joins it with `GET /api/plugins`
  by id; a plugin missing on either side is skipped with a console warning.
- Shared code lives in `web/shell`; what plugins import too lives in `api-client/src`. A new plugin: `make new-plugin`, then `docs/plugins/authoring.md`; rules in `plugins/README.md`.
<!-- failure: a folder named notes-app with package @lifeboard/plugin-notes fails with TS2307 -->
- A `QuickAction` opens its lazy `Sheet`: from the quick actions row on phone, and from an attention item with
  `action == "quick"` (matched via `quick_action`) on desktop. Without `worksOffline` it is disabled while offline.
- Offline (ADR 0017, 0018): a save goes through `sendOrQueue`, an offline copy through `pullOffline`; both live in
  `api-client/src/offline.ts`. Edits and lists that include waiting rows go through `api-client/src/rows.ts`; `answers.ts` beside it falls back to the copy, `days.ts` says which day it is (from 04:00), `goals.ts` which goal a day has; `ui.tsx` and `row-form.tsx` hold the React parts Food and Fitness share. Binary uploads that wait (photos) are kept in the same database by `queueFile` and friends, and the plugin sends them from its `pullOffline`. The service worker `shell/sw.js` exists only in a build; Playwright blocks it except in `offline.spec.ts`, `food.spec.ts`, `fitness.spec.ts`, `zz-ani-colle.spec.ts` and `zzzz-photos-offline.spec.ts`.

## API client

`api-client/openapi.json` and `api-client/src/schema.d.ts` are generated; never edit them by hand, run `make api-client`.
A hook blocks hand edits and CI fails when stale. Import types and the client from `@lifeboard/api-client`.

## Tests

- Unit: Vitest, `pnpm test`; no network.
- E2E: `make e2e` runs Playwright (Chromium) against a fresh server on :8300 and a temp `DATA_DIR`; it builds
  the SPA into that directory and points `STATIC_DIR` at it. `E2E_PORT=<port>` runs a second suite alongside.
- Passkeys come from Chromium's virtual authenticator (`context.credentials`); no real device.
<!-- failure: a shared e2e port/build once deleted other runs' data (commit 2948d72) -->
- E2E is not part of `make test`; it is part of `make check`.
