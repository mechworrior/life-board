import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// Writes sw.js last, with the list of everything else that was built and a version made from
// its content. Build only: `make dev` has no service worker.
function offlineShell(): Plugin {
  return {
    name: "lifeboard-offline-shell",
    apply: "build",
    writeBundle({ dir }) {
      if (!dir) throw new Error("no output folder");
      const files = readdirSync(dir, { recursive: true, withFileTypes: true })
        .filter((e) => e.isFile() && e.name !== "sw.js")
        .map((e) => path.relative(dir, path.join(e.parentPath, e.name)))
        .map((file) => file.replaceAll(path.sep, "/"))
        .sort();
      const worker = readFileSync(
        path.resolve(import.meta.dirname, "sw.js"),
        "utf8",
      );
      const hash = createHash("sha256").update(worker);
      for (const file of files)
        hash.update(`\0${file}\0`).update(readFileSync(path.join(dir, file)));
      const list = JSON.stringify(files.map((file) => `/${file}`));
      writeFileSync(
        path.join(dir, "sw.js"),
        worker
          .replace('"__VERSION__"', `"${hash.digest("hex").slice(0, 16)}"`)
          .replace('["__FILES__"]', () => list),
      );
    },
  };
}

export default defineConfig({
  plugins: [
    tanstackRouter({ target: "react", autoCodeSplitting: true }),
    react(),
    tailwindcss(),
    offlineShell(),
  ],
  resolve: {
    alias: [
      { find: "@", replacement: path.resolve(import.meta.dirname, "src") },
      // Plugins resolve from web/plugins/<id>/src; no shell dependency needed.
      {
        find: /^@lifeboard\/plugin-([^/]+)$/,
        replacement: path.resolve(import.meta.dirname, "../plugins/$1/src"),
      },
    ],
  },
  server: {
    // Fixed: `make dev` sets the API's PUBLIC_URL to http://localhost:5173, the origin passkeys
    // are bound to, so a busy port must fail rather than move.
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(
      ["/api", "/mcp"].map((path) => [
        path,
        process.env.API_URL ?? "http://localhost:8000",
      ]),
    ),
  },
  build: { outDir: "dist" },
  test: {
    environment: "jsdom",
    globals: true,
    // Explicit, so a slow or stuck test fails rather than stalls the run.
    testTimeout: 10000,
    setupFiles: ["./src/test-setup.ts"],
    exclude: ["**/node_modules/**", "**/dist/**", "**/.git/**"],
  },
});
