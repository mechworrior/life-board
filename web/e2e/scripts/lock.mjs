// A cross-process lock: a directory that only one process can create, with an owner.json
// naming the holder. Used by serve.mjs so concurrent E2E runs never build into the same folders
// at once. Tested by lock.test.mjs (`pnpm --filter @lifeboard/e2e test:lock`).
import { randomUUID } from "node:crypto";
import {
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";

const OWNER = "owner.json";

function sleep(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

/** Whether a process with this PID exists (EPERM: it does, but is not ours to signal). */
export function isAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === "EPERM";
  }
}

function readOwner(dir) {
  try {
    const owner = JSON.parse(readFileSync(path.join(dir, OWNER), "utf8"));
    if (
      Number.isInteger(owner.pid) &&
      typeof owner.token === "string" &&
      Number.isFinite(owner.time)
    )
      return owner;
  } catch {}
  return null;
}

// Why the lock in `dir` (owned by `owner`, or by no one yet) is stale, or null if it may still
// be held. An owner is stale once its process is gone, or after maxAgeMs in case its PID was
// reused; an ownerless dir only after graceMs, since its creator may be about to write owner.json.
function staleness(dir, owner, { graceMs, maxAgeMs }) {
  if (owner) {
    if (!isAlive(owner.pid)) return `its owner, process ${owner.pid}, is gone`;
    if (Date.now() - owner.time > maxAgeMs)
      return `process ${owner.pid} has held it for over ${maxAgeMs / 1000}s`;
    return null;
  }
  try {
    if (Date.now() - statSync(dir).mtimeMs > graceMs)
      return `it has had no owner for over ${graceMs / 1000}s`;
  } catch {}
  return null;
}

// Remove a stale lock without ever removing a live one. The lock is first renamed aside, which
// only one waiter can do; the renamed dir is then checked again, because between our check and
// the rename another waiter may have taken the stale lock over and created a fresh one. A fresh
// lock is put back.
function takeOver(dir, seen, options, log) {
  const aside = `${dir}.stale-${process.pid}-${randomUUID()}`;
  try {
    renameSync(dir, aside);
  } catch {
    return; // Released or taken over meanwhile: just try again.
  }
  const owner = readOwner(aside);
  const why =
    owner?.token === seen?.token ? staleness(aside, owner, options) : null;
  if (!why) {
    try {
      renameSync(aside, dir);
      return;
    } catch {
      log(`lock.mjs: could not restore the live lock ${dir}`);
      return;
    }
  }
  log(`lock.mjs: taking over the lock ${dir}: ${why}`);
  rmSync(aside, { recursive: true, force: true });
}

/**
 * Block until this process holds the lock `dir`, and return the function that releases it.
 * The lock is also released when the process exits, but only while this process still holds
 * it: once released, a later exit never touches a lock another run has taken since.
 *
 * A lock left by a killed run is taken over: at once when its owner's PID is gone, after
 * `maxAgeMs` whatever the owner (a reused PID), and after `graceMs` when the dir has no
 * readable owner.json (a run killed between creating the dir and writing it).
 */
export function acquireLock(
  dir,
  {
    graceMs = 30_000,
    maxAgeMs = 120_000,
    pollMs = 250,
    log = (line) => console.error(line),
  } = {},
) {
  const options = { graceMs, maxAgeMs };
  const token = randomUUID();
  for (;;) {
    try {
      mkdirSync(dir);
      // `wx`: if a takeover put someone else's dir here, exactly one of us writes the owner.
      writeFileSync(
        path.join(dir, OWNER),
        JSON.stringify({ pid: process.pid, token, time: Date.now() }),
        { flag: "wx" },
      );
      if (readOwner(dir)?.token === token) break;
    } catch (error) {
      if (!["EEXIST", "ENOENT", "EPERM"].includes(error.code)) throw error;
      const owner = readOwner(dir);
      if (staleness(dir, owner, options)) takeOver(dir, owner, options, log);
    }
    sleep(pollMs);
  }
  let held = true;
  const release = () => {
    if (!held) return;
    held = false;
    process.off("exit", release);
    // Only our own lock: if it was taken over from us, it is someone else's now.
    if (readOwner(dir)?.token === token)
      rmSync(dir, { recursive: true, force: true });
  };
  process.on("exit", release);
  return release;
}
