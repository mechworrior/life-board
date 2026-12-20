import { defineConfig } from "vitest/config";

// Reuses the shell's jsdom setup; the plugin imports no shell code.
export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["../../shell/src/test-setup.ts"],
    exclude: ["**/node_modules/**"],
  },
});
