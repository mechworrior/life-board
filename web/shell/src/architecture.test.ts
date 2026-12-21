/// <reference types="node" />
import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { plugins } from "./registry";

// Machine-enforced architecture rules from CLAUDE.md. Reads the repo from disk.
const web = path.resolve(import.meta.dirname, "../..");
const api = path.resolve(web, "../api/lifeboard");

const read = (file: string) => fs.readFileSync(file, "utf8");
const json = (file: string) => JSON.parse(read(file));
const dirs = (dir: string) =>
  fs.existsSync(dir)
    ? fs
        .readdirSync(dir, { withFileTypes: true })
        .filter((e) => e.isDirectory() && e.name !== "node_modules")
        .map((e) => e.name)
    : [];
const files = (dir: string): string[] =>
  fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((e) => e.name !== "node_modules")
    .flatMap((e) => {
      const full = path.join(dir, e.name);
      return e.isDirectory() ? files(full) : [full];
    });

const pluginIds = dirs(path.join(web, "plugins")).filter((p) =>
  fs.existsSync(path.join(web, "plugins", p, "package.json")),
);
const serverIds = dirs(path.join(api, "plugins")).filter((p) =>
  fs.existsSync(path.join(api, "plugins", p, "__init__.py")),
);

// The folder `make new-plugin` copies. It is checked like a plugin but is not registered.
const TEMPLATE = "dummy";

// True when a plugin file's import specifier reaches outside its own package.
const escapesPlugin = (
  s: string,
  id: string,
  root: string,
  file: string,
): boolean => {
  const escapes =
    s.startsWith(".") &&
    path.relative(root, path.resolve(path.dirname(file), s)).startsWith("..");
  const other =
    s.startsWith("@lifeboard/plugin-") &&
    s !== `@lifeboard/plugin-${id}` &&
    !s.startsWith(`@lifeboard/plugin-${id}/`);
  return (
    s.startsWith("@lifeboard/shell") || s.startsWith("@/") || other || escapes
  );
};

describe("the import checker itself", () => {
  const root = path.join(web, "plugins", "dummy");
  const file = path.join(root, "src", "x.ts");
  it.each([
    "../../../shell/src/plugin",
    "../../other/src/Page",
    "@/x",
    "@lifeboard/shell",
    "@lifeboard/shell/src/plugin",
    "@lifeboard/plugin-other",
    "@lifeboard/plugin-other/src/x",
  ])("refuses %s", (s) => {
    expect(escapesPlugin(s, "dummy", root, file)).toBe(true);
  });
  it.each([
    "./Page",
    "../src/Page",
    "@lifeboard/plugin-dummy",
    "@lifeboard/plugin-dummy/src/x",
    "@lifeboard/api-client",
    "react",
  ])("allows %s", (s) => {
    expect(escapesPlugin(s, "dummy", root, file)).toBe(false);
  });
});

describe("plugins never import the shell or each other", () => {
  // Known gaps: require() and computed dynamic import(expr) are not seen.
  const spec = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']+)["']/g;
  it("has plugins to check", () => expect(pluginIds.length).toBeGreaterThan(0));

  for (const id of pluginIds) {
    const root = path.join(web, "plugins", id);
    it(`${id}: source imports`, () => {
      const bad: string[] = [];
      for (const file of files(path.join(root, "src"))) {
        if (!/\.tsx?$/.test(file)) continue;
        for (const [, s] of read(file).matchAll(spec)) {
          if (escapesPlugin(s, id, root, file)) {
            bad.push(`${path.relative(web, file)} imports ${s}`);
          }
        }
      }
      expect(
        bad,
        "plugins may only import their own files and @lifeboard/api-client",
      ).toEqual([]);
    });

    it(`${id}: package.json has no shell or plugin dependency`, () => {
      const pkg = json(path.join(root, "package.json"));
      const deps = [
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
      ]
        .flatMap((k) => Object.keys(pkg[k] ?? {}))
        .filter(
          (d) => d === "@lifeboard/shell" || d.startsWith("@lifeboard/plugin-"),
        );
      expect(deps).toEqual([]);
    });
  }
});

describe("plugin id, folder and package name agree", () => {
  const registered = plugins.map((p) => p.id);
  for (const id of pluginIds) {
    it(`${id}: package name and registered id`, () => {
      const pkg = json(path.join(web, "plugins", id, "package.json"));
      expect(pkg.name).toBe(`@lifeboard/plugin-${id}`);
      if (id === TEMPLATE) return;
      expect(
        registered,
        `plugin ${id} must export id "${id}" and be in registry.ts`,
      ).toContain(id);
    });
  }
  it("the scaffold template is a plugin folder that is not registered", () => {
    expect(pluginIds).toContain(TEMPLATE);
    expect(registered).not.toContain(TEMPLATE);
  });
  it("every registered id has a plugin folder", () => {
    expect(registered.filter((id) => !pluginIds.includes(id))).toEqual([]);
  });
});

describe("both registries are complete and agree", () => {
  // The shell resolves plugins by alias, so no package.json dependency is needed.
  // The Python side has its own test (api/tests/test_registry.py); here we only check the text.
  const serverRegistry = read(path.join(api, "core/registry.py"));

  it("web plugins and server plugins are the same set", () => {
    expect([...pluginIds].sort()).toEqual([...serverIds].sort());
  });
  for (const id of pluginIds) {
    const pattern = new RegExp(String.raw`\b${id}\.plugin\b`);
    if (id === TEMPLATE) {
      it(`${id}: the template is not in the server registry`, () => {
        expect(serverRegistry).not.toMatch(pattern);
      });
      continue;
    }
    it(`${id}: in the server registry`, () => {
      expect(serverRegistry).toMatch(pattern);
    });
  }
});

describe("TypeScript is pinned to 6.0.x", () => {
  const why =
    "openapi-typescript 7.13 breaks on TS 7 (it calls the TS API); pin typescript to 6.0.x";
  const pkgDirs = [
    web,
    ...["shell", "api-client", "e2e"].map((d) => path.join(web, d)),
    ...pluginIds.map((p) => path.join(web, "plugins", p)),
  ].filter((d) => fs.existsSync(path.join(d, "package.json")));

  for (const dir of pkgDirs) {
    const name = path.relative(web, dir) || "web (root)";
    it(`${name}: typescript version`, () => {
      const pkg = json(path.join(dir, "package.json"));
      const v = pkg.devDependencies?.typescript ?? pkg.dependencies?.typescript;
      if (fs.existsSync(path.join(dir, "tsconfig.json"))) {
        expect(
          v,
          `has a tsconfig, so it must list typescript. ${why}`,
        ).toBeDefined();
      }
      if (v !== undefined) expect(v, why).toMatch(/^6\.0\.\d+$/);
    });
  }

  it("pnpm-lock.yaml resolves only typescript 6.0.x", () => {
    const lock = read(path.join(web, "pnpm-lock.yaml"));
    const versions = [
      ...lock.matchAll(/(?<![\w-])typescript@(\d[^\s:()]*)/g),
    ].map((m) => m[1]);
    expect(versions.length).toBeGreaterThan(0);
    expect(
      versions.filter((v) => !/^6\.0\.\d+$/.test(v)),
      why,
    ).toEqual([]);
  });
});
