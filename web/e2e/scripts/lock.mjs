// A cross-process lock: a directory that only one process can create. Used by serve.mjs so
// concurrent E2E runs never build into the same folders at once.
import { mkdirSync, rmSync, statSync } from "node:fs";

function sleep(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

/**
 * Block until this process holds the lock `dir`, and return the function that releases it.
 * The lock is also released when the process exits, but only while this process still holds
 * it: once released, a later exit never touches a lock another run has taken since.
 */
export function acquireLock(dir) {
  for (;;) {
    try {
      mkdirSync(dir);
      break;
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
      // A crashed run's lock: older than any build.
      try {
        if (Date.now() - statSync(dir).mtimeMs > 10 * 60_000)
          rmSync(dir, { recursive: true, force: true });
      } catch {}
      sleep(500);
    }
  }
  let held = true;
  const release = () => {
    if (!held) return;
    held = false;
    process.off("exit", release);
    rmSync(dir, { recursive: true, force: true });
  };
  process.on("exit", release);
  return release;
}
