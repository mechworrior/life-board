// The build lock in lock.mjs, against real processes: `pnpm --filter @lifeboard/e2e test:lock`.
// Every lock user is a child Node process, so a held, released or killed owner is a real PID.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
} from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { pathToFileURL } from "node:url";

const LOCK = pathToFileURL(path.join(import.meta.dirname, "lock.mjs")).href;

// Each child gets the lock dir and options from the environment.
function code(body) {
  return `import { acquireLock } from ${JSON.stringify(LOCK)};
const dir = process.env.LOCK_DIR;
const opts = JSON.parse(process.env.LOCK_OPTS);
const say = (line) => process.stdout.write(line + "\\n");
${body}`;
}

// Holds the lock until told on stdin to "release" or "exit" (exit without releasing).
const HOLDER = code(`
const release = acquireLock(dir, opts);
say("held");
process.stdin.on("data", (data) => {
  const command = data.toString().trim();
  if (command === "release") { release(); say("released"); }
  if (command === "exit") process.exit(3);
});`);

// Takes the lock, reports how long that took, and exits (releasing it on exit).
const ACQUIRER = code(`
const start = Date.now();
acquireLock(dir, opts);
say(String(Date.now() - start));`);

// Takes the lock, holds it for 400ms, and reports when it held it.
const WORKER = code(`
acquireLock(dir, opts);
const from = Date.now();
Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 400);
say(from + " " + Date.now());`);

let work;
let dir;
let children;
beforeEach(() => {
  work = mkdtempSync(path.join(tmpdir(), "lifeboard-lock-test-"));
  dir = path.join(work, "build.lock");
  children = [];
});
// A failed test must not leave a holder or waiter running.
afterEach(async () => {
  for (const child of children) child.kill("SIGKILL");
  await Promise.all(children.map((child) => child.exited));
  rmSync(work, { recursive: true, force: true });
});

const env = (opts = {}) => ({
  ...process.env,
  LOCK_DIR: dir,
  LOCK_OPTS: JSON.stringify({ pollMs: 50, ...opts }),
});

function start(body, opts) {
  const child = spawn(process.execPath, ["--input-type=module", "-e", body], {
    env: env(opts),
    stdio: ["pipe", "pipe", "inherit"],
  });
  child.output = "";
  child.stdout.on("data", (data) => {
    child.output += data;
  });
  child.exited = new Promise((resolve) => child.on("exit", resolve));
  children.push(child);
  return child;
}

async function waitFor(child, line, ms = 10_000) {
  const deadline = Date.now() + ms;
  while (!child.output.split("\n").includes(line)) {
    if (Date.now() > deadline)
      throw new Error(`no "${line}" from child: ${child.output}`);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

function acquire(opts, timeout = 20_000) {
  const result = spawnSync(
    process.execPath,
    ["--input-type=module", "-e", ACQUIRER],
    { env: env(opts), encoding: "utf8", timeout },
  );
  return { ...result, elapsed: Number(result.stdout.trim()) };
}

// A test fails rather than waits out a lock that is never taken over.
const it = (name, fn) => test(name, { timeout: 30_000 }, fn);

const owner = () =>
  JSON.parse(readFileSync(path.join(dir, "owner.json"), "utf8"));

it("a run that no longer holds the lock leaves another run's lock alone on exit", async () => {
  const ours = start(HOLDER);
  await waitFor(ours, "held");
  ours.stdin.write("release\n");
  await waitFor(ours, "released");
  const other = start(HOLDER);
  await waitFor(other, "held");
  ours.stdin.write("exit\n");
  assert.equal(await ours.exited, 3);
  assert.ok(existsSync(dir), "the other run's lock was deleted");
  assert.equal(owner().pid, other.pid);
});

it("a lock held by a live process is not taken over", async () => {
  const other = start(HOLDER);
  await waitFor(other, "held");
  const result = acquire({ graceMs: 100 }, 2_000);
  assert.equal(result.status, null, "acquired a lock a live process holds");
  assert.equal(owner().pid, other.pid);
});

it("a lock whose owner was killed is taken over at once", async () => {
  const dead = start(HOLDER);
  await waitFor(dead, "held");
  dead.kill("SIGKILL");
  await dead.exited;
  assert.ok(existsSync(dir), "a killed owner should leak its lock");
  const result = acquire();
  assert.equal(result.status, 0, result.stderr);
  assert.ok(result.elapsed < 5_000, `took ${result.elapsed}ms`);
  assert.ok(!existsSync(dir), "the new owner did not release on exit");
});

it("an ownerless lock is taken over only after the grace period", () => {
  mkdirSync(dir);
  const result = acquire({ graceMs: 1_500 });
  assert.equal(result.status, 0, result.stderr);
  assert.ok(result.elapsed >= 1_000, `took over after ${result.elapsed}ms`);
  assert.ok(result.elapsed < 10_000, `took ${result.elapsed}ms`);
});

it("a run's own lock is released when it exits", async () => {
  const ours = start(HOLDER);
  await waitFor(ours, "held");
  assert.equal(owner().pid, ours.pid);
  ours.stdin.write("exit\n");
  assert.equal(await ours.exited, 3);
  assert.ok(!existsSync(dir), "our lock outlived us");
});

it("two waiters never both take over the same stale lock", async () => {
  const dead = start(HOLDER);
  await waitFor(dead, "held");
  dead.kill("SIGKILL");
  await dead.exited;
  const workers = [start(WORKER), start(WORKER), start(WORKER)];
  const codes = await Promise.all(workers.map((worker) => worker.exited));
  assert.deepEqual(codes, [0, 0, 0]);
  const spans = workers
    .map((worker) => worker.output.trim().split(" ").map(Number))
    .sort((a, b) => a[0] - b[0]);
  for (let i = 1; i < spans.length; i++)
    assert.ok(spans[i][0] >= spans[i - 1][1], `overlap: ${spans.join(" | ")}`);
});
