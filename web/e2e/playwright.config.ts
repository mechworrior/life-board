import { defineConfig, devices } from "@playwright/test";
import {
  BASE_URL,
  DATA_DIR,
  HEALTH_URL,
  MCP_TOKEN,
  PORT,
  SESSION_SECRET,
} from "./env";

export default defineConfig({
  testDir: "./tests",
  // One server and one database: tests run one at a time, in file order.
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  // Per-port output folders, so two runs on different E2E_PORTs never clear each other's files.
  outputDir: `test-results/${PORT}`,
  reporter: [
    ["list"],
    ["html", { open: "never", outputFolder: `playwright-report/${PORT}` }],
  ],
  globalTeardown: "./global-teardown.ts",
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    // Off except in offline, food, fitness, zz-ani-colle and zzzz-photos-offline.spec.ts, so the other tests see the server and nothing saved.
    serviceWorkers: "block",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    // Builds the SPA into DATA_DIR, migrates the temp database, then runs uvicorn serving both.
    command: "node scripts/serve.mjs",
    url: HEALTH_URL,
    // Always a fresh server on the run's temp DATA_DIR, never one left running.
    reuseExistingServer: false,
    timeout: 240_000,
    // Build output and access logs stay quiet; startup errors (stderr) are shown.
    stdout: "ignore",
    stderr: "pipe",
    env: {
      DATA_DIR,
      PUBLIC_URL: BASE_URL,
      SESSION_SECRET,
      MCP_TOKEN,
      GITHUB_TOKEN: "", // never a real one from the shell
      E2E_PORT: String(PORT),
    },
  },
});
