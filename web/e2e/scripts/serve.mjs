// Started by Playwright's webServer: build the SPA into this run's own DATA_DIR, migrate the
// run's temp database, then run uvicorn in the foreground, serving that build (STATIC_DIR).
// Plain Node, so it runs the same in Git Bash on Windows and on Linux CI.
import { spawn, spawnSync } from "node:child_process";
import { rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { uvCommand } from "../uv.mjs";

const root = path.resolve(import.meta.dirname, "../../..");
const web = path.join(root, "web");
const api = path.join(root, "api");
const pnpm = process.env.PNPM ?? "pnpm";
const windows = process.platform === "win32";

// The run's temp DATA_DIR (from env.ts) is removed here once uvicorn has exited, or once a
// startup step (build, alembic) has failed: on Windows nothing can delete it while the server
// holds lifeboard.db. Only such a folder, never a data dir handed in by hand. globalTeardown
// reads serve.pid to stop this process on Windows.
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
    // Playwright gives up on the webServer without running globalTeardown: clean up here.
    removeDataDir();
    process.exit(result.status ?? 1);
  }
}

if (!dataDir) {
  console.error(
    "serve.mjs: DATA_DIR is not set (playwright.config.ts sets it)",
  );
  process.exit(1);
}
if (ownsDataDir)
  writeFileSync(path.join(dataDir, "serve.pid"), `${process.pid}`);

// Each run builds into its own folder and the server serves it from there (STATIC_DIR), so
// concurrent runs (another E2E_PORT) share no build output. Vite only: tsc -b would write the
// shared tsbuildinfo under web/shell/node_modules/.tmp, and `make lint` type-checks anyway.
const staticDir = path.join(dataDir, "static");
run(
  {
    cmd: pnpm,
    args: [
      "--filter",
      "@lifeboard/shell",
      "exec",
      "vite",
      "build",
      "--outDir",
      staticDir,
      "--emptyOutDir",
    ],
  },
  web,
);
run(uvCommand(["run", "alembic", "upgrade", "head"]), api);

// The server must not reach the internet (the Library plugin would look books up at NDL): its
// HTTP client honours these variables, and nothing listens on the discard port.
const NO_INTERNET = Object.fromEntries(
  ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"].flatMap((name) => {
    const value = name === "NO_PROXY" ? "" : "http://127.0.0.1:9";
    return [
      [name, value],
      [name.toLowerCase(), value],
    ];
  }),
);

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
const server = spawn(serve.cmd, serve.args, {
  cwd: api,
  stdio: "inherit",
  env: { ...process.env, ...NO_INTERNET, STATIC_DIR: staticDir },
});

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
