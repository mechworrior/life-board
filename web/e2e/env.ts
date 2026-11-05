// Shared by playwright.config.ts, globalTeardown and the tests, so they all agree on one server,
// one throwaway database and one pair of secrets per run.
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtempSync, readdirSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { uvCommand } from "./uv.mjs";

// E2E_PORT lets two runs share a machine; every URL below derives from it.
export const PORT = Number(process.env.E2E_PORT ?? 8300);
export const HEALTH_URL = `http://127.0.0.1:${PORT}/api/health`;
// PUBLIC_URL: passkeys are bound to this origin, so the browser must use exactly it.
export const BASE_URL = `http://localhost:${PORT}`;
export const API_DIR = path.resolve(import.meta.dirname, "../../api");
const PREFIX = "lifeboard-e2e-";

// A throwaway secret: 32 random bytes as base64url (43 chars), like `make dev`. Redrawn until it
// clears the server's typo guard (16 distinct chars, no repeated block); the server re-checks
// both secrets at startup and the run fails if they don't pass.
function secret(): string {
  for (;;) {
    const value = randomBytes(32).toString("base64url");
    const repeated = [...Array(Math.floor(value.length / 2)).keys()].some(
      (i) => value.slice(i + 1) === value.slice(0, -(i + 1)),
    );
    if (new Set(value).size >= 16 && !repeated) return value;
  }
}

// Playwright re-imports the config in every worker; workers inherit this process's env, so the
// values are created once, in the runner, before the server and the workers start.
function once(name: string, make: () => string): string {
  process.env[name] ??= make();
  return process.env[name];
}

// Folders of runs killed before teardown pile up; drop only ones old enough that no run can still
// be using them (a concurrent run's folder is minutes old).
const STALE_MS = 6 * 60 * 60 * 1000;

function freshDataDir(): string {
  for (const name of readdirSync(tmpdir())) {
    if (!name.startsWith(PREFIX)) continue;
    const dir = path.join(tmpdir(), name);
    try {
      if (Date.now() - statSync(dir).mtimeMs > STALE_MS)
        rmSync(dir, { recursive: true, force: true });
    } catch {
      // Gone or busy: someone else's, leave it.
    }
  }
  return mkdtempSync(path.join(tmpdir(), PREFIX));
}

/** Best-effort removal of this run's folder, retried while a just-stopped server releases it. */
export function removeDataDir() {
  try {
    rmSync(DATA_DIR, {
      recursive: true,
      force: true,
      maxRetries: 10,
      retryDelay: 100,
    });
  } catch {
    // The next run's prune collects it once it is old enough.
  }
}

export const DATA_DIR = once("LIFEBOARD_E2E_DATA_DIR", freshDataDir);
export const SESSION_SECRET = once("LIFEBOARD_E2E_SESSION_SECRET", secret);
export const MCP_TOKEN = once("LIFEBOARD_E2E_MCP_TOKEN", () => {
  for (;;) {
    const value = secret();
    if (value !== SESSION_SECRET) return value;
  }
});

/** Mint a one-time passkey setup token against the run's database. */
export function issueSetupToken({ reset = false } = {}): string {
  const args = ["run", "python", "-m", "lifeboard.cli", "issue-setup-token"];
  if (reset) args.push("--reset-passkeys");
  const uv = uvCommand(args);
  return execFileSync(uv.cmd, uv.args, {
    cwd: API_DIR,
    env: { ...process.env, DATA_DIR },
    encoding: "utf8",
  }).trim();
}
