# Web plugins

Start with `make new-plugin id=<id>`, then follow [the authoring guide](../../docs/plugins/authoring.md).
This page holds the rules. The server half is in `api/lifeboard/plugins/README.md`.

- `<id>` is one value in four places: the server plugin id, the folder `web/plugins/<id>`, the package name
  `@lifeboard/plugin-<id>` in its `package.json`, and `id` in `web/plugins/<id>/src/index.ts`. The alias maps
  the package to `web/plugins/<id>/src`, so a folder `notes-app` with package `@lifeboard/plugin-notes`
  fails with TS2307.
- `web/plugins/<id>/src/index.ts` exports a plain object shaped like `WebPlugin` (`web/shell/src/plugin.ts`)
  with the `Tile`, the lazy pages and the quick actions. It does not import the shell.
- Offline (ADR 0017): `worksOffline` on a quick action means its form is useful without a connection; others are
  disabled then. `offlineWrites` means every write of the plugin can be queued; without it the app page says that
  changes need a connection. `pullOffline` brings the plugin's offline copy up to date. Queue and copies are in
  `web/api-client/src/offline.ts`, edits of queued rows in `rows.ts` beside it; sign-out clears them.
- After any change to `package.json`, run `pnpm install` in `web/` and commit `web/pnpm-lock.yaml`. Without it
  CI's `--frozen-lockfile` fails with `ERR_PNPM_PACKAGE_MANAGER_NO_IMPORTER`; `make check` does not catch it.
- `web/shell/package.json` needs no change: the shell resolves `@lifeboard/plugin-*` through a tsconfig path
  (`tsconfig.app.json`) and a Vite alias (`vite.config.ts`, shared by Vitest).
- MCP tools, `entries()` and background `jobs` are server-only; the web half declares nothing for them.
