import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { DATA_DIR, removeDataDir } from "./env";

// Playwright stops the webServer only after this hook, by force (taskkill /F or SIGKILL), so
// serve.mjs never gets to clean up. On Windows the running server keeps lifeboard.db open and
// the folder cannot be removed: stop serve.mjs's process tree first (it wrote serve.pid, and
// removes the folder, pid file included, whenever it exits by itself). Elsewhere an open file
// can be removed, and stopping the server is left to Playwright.
export default function globalTeardown() {
  if (process.platform === "win32") {
    try {
      const pid = Number(
        readFileSync(path.join(DATA_DIR, "serve.pid"), "utf8"),
      );
      if (Number.isInteger(pid) && pid > 0)
        spawnSync("taskkill", ["/pid", String(pid), "/T", "/F"], {
          stdio: "ignore",
        });
    } catch {
      // No pid file: serve.mjs already exited and removed the folder.
    }
  }
  removeDataDir();
}
