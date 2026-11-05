// Started by Playwright's webServer: build the SPA, put it where the API serves it from,
// migrate the run's temp database, then run uvicorn in the foreground. Plain Node, so it runs
// the same in Git Bash on Windows and on Linux CI.
import { spawn, spawnSync } from "node:child_process";
import { cpSync, rmSync } from "node:fs";
import path from "node:path";
import { uvCommand } from "../uv.mjs";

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

run({ cmd: pnpm, args: ["--filter", "@lifeboard/shell", "build"] }, web);
// main.py serves lifeboard/static when it exists (gitignored; the Docker build fills it too).
const staticDir = path.join(api, "lifeboard", "static");
rmSync(staticDir, { recursive: true, force: true });
cpSync(path.join(web, "shell", "dist"), staticDir, { recursive: true });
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
    process.exit(0);
  });
}
process.on("exit", stop);
server.on("exit", (code) => process.exit(code ?? 1));
