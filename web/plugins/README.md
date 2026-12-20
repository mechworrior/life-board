# Adding a web plugin

1. Copy `web/plugins/dummy` to `web/plugins/<id>` without `node_modules`
   (a plain `cp -r` copies its symlinks, which break on Windows). From the
   repo root, in Git Bash or any POSIX shell:

   ```sh
   mkdir web/plugins/<id> && (cd web/plugins/dummy && tar cf - --exclude=node_modules .) | (cd web/plugins/<id> && tar xf -)
   ```

   With rsync: `rsync -a --exclude node_modules web/plugins/dummy/ web/plugins/<id>/`.

   `<id>` must equal the server plugin id (route prefix `/api/<id>`) and the
   folder name: the alias maps `@lifeboard/plugin-<id>` to
   `web/plugins/<id>/src`, so a folder `notes-app` with package
   `@lifeboard/plugin-notes` fails with TS2307.
2. In the new `package.json`, set `"name": "@lifeboard/plugin-<id>"` and keep
   only the dependencies the plugin needs.
   Also set `id: "<id>"` in `web/plugins/<id>/src/index.ts` (the copy still says `dummy`, and
   a duplicate id is skipped with a warning); it must equal the folder name
   and the server plugin id. Rename the dummy-specific route in `web/plugins/<id>/src/useHello.ts`
   (`/api/dummy/...`) too, and the hard-coded "Dummy" heading in
   `web/plugins/<id>/src/Page.tsx`.
3. Run `pnpm install` in `web/` to link the plugin's dependencies, and commit
   the updated `web/pnpm-lock.yaml`. Without it CI's `--frozen-lockfile`
   fails with `ERR_PNPM_PACKAGE_MANAGER_NO_IMPORTER`.
4. Add one line to `web/shell/src/registry.ts`:
   `import <id> from "@lifeboard/plugin-<id>";` and add it to `plugins`.

MCP tools are server-only (`api/lifeboard/plugins/README.md`); the web half has nothing to declare.

No change to `web/shell/package.json` is needed: the shell resolves
`@lifeboard/plugin-*` to `web/plugins/*/src` through a tsconfig path
(`tsconfig.app.json`) and a Vite alias (`vite.config.ts`, shared by Vitest).
