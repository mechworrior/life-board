import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [
    tanstackRouter({ target: "react", autoCodeSplitting: true }),
    react(),
    tailwindcss(),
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
