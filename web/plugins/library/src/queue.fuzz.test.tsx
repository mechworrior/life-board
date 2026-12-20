// Random saves, edits, deletes and syncs over a connection that comes and goes, with a second
// device editing the same book: nothing reported as saved may vanish without being on the
// server or on the Sync screen.
import "fake-indexeddb/auto";
import { clearOfflineData, listQueue, sendQueue } from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it } from "vitest";
import { useEditItem, useSaveItem } from "./api";
import { toInput } from "./lib";
import { fakeLibrary, makeItem } from "./test-utils";

const FIELDS = [
  "location",
  "notes",
  "lent_to",
  "subtitle",
  "deleted_at",
] as const;
const HOUR = 3_600_000;

// mulberry32
function random(seed: number) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Mode = "up" | "down" | "lost" | "nosync";

async function run(seed: number) {
  const next = random(seed);
  const pick = <T,>(list: readonly T[]) =>
    list[Math.floor(next() * list.length)];
  await clearOfflineData();
  const server = fakeLibrary();
  const answer = globalThis.fetch;
  let mode: Mode = "up";
  globalThis.fetch = (async (request: Request) => {
    const sync = new URL(request.url).pathname === "/api/sync";
    if (mode === "down" || (mode === "nosync" && sync)) throw new TypeError();
    const response = await answer(request);
    if (mode === "lost" && request.method !== "GET") throw new TypeError();
    return response;
  }) as typeof fetch;

  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const id = crypto.randomUUID();
  const skew = pick([0, 0, HOUR, -HOUR]); // the other device's clock
  const log: string[] = [];
  const writes: { field: string; value: string; failed?: boolean }[] = [];

  mode = pick(["up", "down", "lost", "lost"]);
  log.push(`add ${mode}`);
  const save = renderHook(() => useSaveItem(), { wrapper }).result.current;
  const body = {
    ...toInput(makeItem({ title: "t" })),
    updated_at: new Date().toISOString(),
  };
  await save.mutateAsync({ id, label: "t", body });
  const edit = renderHook(() => useEditItem(id), { wrapper }).result;

  const steps = 2 + Math.floor(next() * 6);
  for (let step = 0; step < steps; step++) {
    const who = pick(["here", "here", "there", "sync"]);
    const field = pick(FIELDS);
    const value =
      field === "deleted_at"
        ? new Date(Date.UTC(2026, 0, 1) + step).toISOString()
        : `${who} ${step}`;
    if (who === "sync") {
      mode = pick(["up", "lost", "nosync"]);
      log.push(`sync ${mode}`);
      await sendQueue();
    } else if (who === "there") {
      const row = server.db.get(id);
      if (!row || row.deleted_at) continue;
      const updated_at = new Date(
        Math.max(Date.now() + skew, Date.parse(row.updated_at) + 1),
      ).toISOString();
      server.edit(id, { [field]: value, updated_at });
      writes.push({ field, value });
      log.push(`there ${field}=${value}`);
    } else {
      mode = pick(["up", "down", "lost", "nosync"]);
      const outcome = await edit.current
        .mutateAsync(() => ({ [field]: value }))
        .then(
          (r) => r.outcome,
          () => "error",
        );
      log.push(`here ${mode} ${field}=${value}: ${outcome}`);
      if (outcome === "saved" || outcome === "queued")
        writes.push({ field, value });
      // Not promised, but it may have arrived.
      if (outcome === "error") writes.push({ field, value, failed: true });
    }
  }
  mode = "up";
  expect(await sendQueue()).toBe("done");
  cleanup();

  const queue = await listQueue();
  const row = server.db.get(id) as unknown as Record<string, unknown>;
  const story = `seed ${seed}: ${log.join("; ")}`;
  expect(row, story).toBeDefined();
  for (const field of FIELDS) {
    const mine = writes.filter((w) => w.field === field).reverse();
    for (const { value, failed } of mine) {
      const shown = queue.some(
        (e) => e.kept && (e.body as Record<string, unknown>)[field] === value,
      );
      if (row[field] === value || shown) break;
      expect(failed, `${field}=${value} vanished. ${story}`).toBe(true);
    }
  }
}

it("no save that was reported as done vanishes", async () => {
  for (let seed = 1; seed <= 300; seed++) await run(seed);
}, 60_000);
