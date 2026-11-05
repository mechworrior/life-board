// Started by Playwright's webServer: build the SPA, put it where the API serves it from,
// migrate the run's temp database, then run uvicorn in the foreground. Plain Node, so it runs
// the same in Git Bash on Windows and on Linux CI.
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  cpSync,
  existsSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { uvCommand } from "../uv.mjs";
import { acquireLock } from "./lock.mjs";

const root = path.resolve(import.meta.dirname, "../../..");
const web = path.join(root, "web");
const api = path.join(root, "api");
const pnpm = process.env.PNPM ?? "pnpm";
const windows = process.platform === "win32";

function run(command, cwd) {
  const { cmd, args } = command;
  // pnpm is a .cmd shim on Windows, which needs a shell.
  const result = spawnSync(cmd, args, {
    cwd,
    stdio: "inherit",
    shell: windows,
  });
  if (result.status !== 0) {
    console.error(`serve.mjs: ${cmd} ${args.join(" ")} failed`);
    process.exit(result.status ?? 1);
  }
}

function treeHash(dir) {
  const hash = createHash("sha256");
  const walk = (current) => {
    for (const entry of readdirSync(current, { withFileTypes: true }).sort(
      (a, b) => a.name.localeCompare(b.name),
    )) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full);
      else hash.update(path.relative(dir, full)).update(readFileSync(full));
    }
  };
  walk(dir);
  return hash.digest("hex");
}

// The run's temp DATA_DIR (from env.ts) is removed here once uvicorn has exited: on Windows
// nothing can delete it while the server holds lifeboard.db. Only such a folder, never a data
// dir handed in by hand. globalTeardown reads serve.pid to stop this process on Windows.
const dataDir = process.env.DATA_DIR;
const ownsDataDir =
  !!dataDir && path.basename(dataDir).startsWith("lifeboard-e2e-");
function removeDataDir() {
  if (!ownsDataDir) return;
  try {
    rmSync(dataDir, {
      recursive: true,
      force: true,
      maxRetries: 10,
      retryDelay: 100,
    });
  } catch {
    // Still busy: the next run's prune collects it once it is old enough.
  }
}
if (ownsDataDir)
  writeFileSync(path.join(dataDir, "serve.pid"), `${process.pid}`);

// Concurrent runs (another E2E_PORT) share web/shell/dist and api/lifeboard/static: take a lock
// around build + copy, and leave the static folder alone when it already matches the build, so
// a server that is already running never sees it emptied.
const releaseLock = acquireLock(path.join(tmpdir(), "lifeboard-build.lock"));
run({ cmd: pnpm, args: ["--filter", "@lifeboard/shell", "build"] }, web);
// main.py serves lifeboard/static when it exists (gitignored; the Docker build fills it too).
const staticDir = path.join(api, "lifeboard", "static");
const distDir = path.join(web, "shell", "dist");
if (!existsSync(staticDir) || treeHash(staticDir) !== treeHash(distDir)) {
  rmSync(staticDir, { recursive: true, force: true });
  cpSync(distDir, staticDir, { recursive: true });
}
releaseLock();
run(uvCommand(["run", "alembic", "upgrade", "head"]), api);

const serve = uvCommand([
  "run",
  "uvicorn",
  "lifeboard.main:app",
  "--host",
  "127.0.0.1",
  "--port",
  process.env.E2E_PORT ?? "8300",
  "--no-access-log",
]);
const server = spawn(serve.cmd, serve.args, { cwd: api, stdio: "inherit" });

let stopping = false;
function stop() {
  if (stopping) return;
  stopping = true;
  // On Windows a signal reaches neither uv's child python nor its children: kill the tree.
  if (windows && server.pid)
    spawnSync("taskkill", ["/pid", String(server.pid), "/T", "/F"], {
      stdio: "ignore",
    });
  else server.kill("SIGTERM");
}
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => {
    stop();
    // Exit once the server has (below), so its database can be removed first.
    setTimeout(() => process.exit(0), 10_000).unref();
  });
}
process.on("exit", stop);
server.on("exit", (code) => {
  removeDataDir();
  process.exit(stopping ? 0 : (code ?? 1));
});
