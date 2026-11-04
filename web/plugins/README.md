# Adding a web plugin

1. Copy `web/plugins/dummy` to `web/plugins/<id>`. `<id>` must equal the
   server plugin id (route prefix `/api/<id>`).
2. In the new `package.json`, set `"name": "@lifeboard/plugin-<id>"` and keep
   only the dependencies the plugin needs.
3. Run `pnpm install` in `web/` to link the plugin's dependencies.
4. Add one line to `web/shell/src/registry.ts`:
   `import <id> from "@lifeboard/plugin-<id>";` and add it to `plugins`.

No change to `web/shell/package.json` is needed: the shell resolves
`@lifeboard/plugin-*` to `web/plugins/*/src` through a tsconfig path
(`tsconfig.app.json`) and a Vite alias (`vite.config.ts`, shared by Vitest).
