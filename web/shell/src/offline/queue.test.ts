// The offline queue of @lifeboard/api-client, against a real IndexedDB implementation.
import "fake-indexeddb/auto";
import {
  clearCopies,
  clearOfflineData,
  copyCursor,
  countFiles,
  discardQueued,
  editQueued,
  enqueue,
  isHeld,
  isUnreachable,
  keepQueued,
  listAllFiles,
  listFiles,
  listQueue,
  QUEUE_EVENT,
  type QueuedWrite,
  queueFile,
  readCopy,
  refreshCopy,
  refuseFile,
  removeFile,
  retryQueued,
  sendOrQueue,
  sendQueue,
  UNAUTHORIZED_EVENT,
  updateCopy,
  waitForServer,
  withSyncLock,
} from "@lifeboard/api-client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const write = (id: string, over: Partial<QueuedWrite> = {}): QueuedWrite => ({
  plugin: "library",
  kind: "items",
  id,
  body: { updated_at: "2026-01-01T00:00:00Z" },
  label: `Book ${id}`,
  ...over,
});
const at = (minute: number, rest = {}) => ({
  updated_at: `2026-01-01T00:0${minute}:00Z`,
  ...rest,
});

type Sent = { plugin: string; kind: string; id: string; body: object }[];
type Answer = Response | string[] | Promise<Response | string[]>;

// Answers POST /api/sync; a list of statuses becomes a normal reply. Records what was sent.
function server(answer: (operations: Sent, call: number) => Answer) {
  const sent: Sent[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const request = input as Request;
    expect(new URL(request.url).pathname).toBe("/api/sync");
    const { operations } = await request.json();
    sent.push(operations);
    const reply = await answer(operations, sent.length);
    if (reply instanceof Response) return reply;
    return Response.json({
      results: reply.map((status) => ({ status, detail: `why ${status}` })),
    });
  }) as unknown as typeof fetch;
  return sent;
}
const all = (status: string) => (operations: Sent) =>
  operations.map(() => status);
const offline = () => {
  throw new TypeError("Failed to fetch");
};
const ids = (sent: Sent[]) => sent.map((batch) => batch.map((o) => o.id));
const queued = async () => (await listQueue()).map((e) => e.id);

beforeEach(() => clearOfflineData());
afterEach(() => vi.restoreAllMocks());

it("after a request that timed out the next ones wait less, for a while", async () => {
  let now = Date.now() + 3_600_000; // long after any failure of an earlier test
  vi.spyOn(Date, "now").mockImplementation(() => now);
  const timeout = vi.spyOn(AbortSignal, "timeout");
  const waits = () => {
    waitForServer(8_000);
    return timeout.mock.lastCall?.[0];
  };
  await enqueue(write("a"));
  // Refused at once: waiting costs nothing, so nothing changes.
  server(offline);
  await sendQueue();
  expect(waits()).toBe(8_000);
  server(() => {
    throw new DOMException("", "TimeoutError");
  });
  await sendQueue();
  expect(waits()).toBe(2_000);
  // A slow server keeps failing the short wait. That must not prolong it.
  for (let i = 0; i < 8; i++) {
    now += 2_000;
    await sendQueue();
  }
  expect(waits()).toBe(8_000);
  // It starts again only with a failure well after that.
  now += 60_000;
  await sendQueue();
  expect(waits()).toBe(2_000);
  server(all("applied"));
  await sendQueue();
  expect(waits()).toBe(8_000);
});

it("keeps a write with its id and body, and sends it once", async () => {
  await enqueue(write("a"));
  expect(await listQueue()).toMatchObject([write("a")]);
  const sent = server(all("applied"));
  expect(await sendQueue()).toBe("done");
  expect(sent).toEqual([
    [
      {
        plugin: "library",
        kind: "items",
        id: "a",
        body: { updated_at: "2026-01-01T00:00:00Z" },
      },
    ],
  ]);
  expect(await listQueue()).toEqual([]);
  expect(await sendQueue()).toBe("done");
  expect(sent).toHaveLength(1);
});

it("sends in order, in batches of 50", async () => {
  const names = Array.from({ length: 120 }, (_, i) => `i${i}`);
  for (const id of names) await enqueue(write(id));
  const sent = server(all("applied"));
  await sendQueue();
  expect(sent.map((b) => b.length)).toEqual([50, 50, 20]);
  expect(ids(sent).flat()).toEqual(names);
});

it("splits a batch that would pass the server's body limit", async () => {
  const big = at(0, { notes: "あ".repeat(200_000) });
  for (const id of ["a", "b", "c"]) await enqueue(write(id, { body: big }));
  const sent = server(all("applied"));
  await sendQueue();
  expect(ids(sent)).toEqual([["a"], ["b"], ["c"]]);
});

it("a newer version of a row replaces the queued one and goes to the back", async () => {
  await enqueue(write("a"));
  await enqueue(write("b"));
  await enqueue(write("a", { body: at(5, { title: "new" }) }));
  const sent = server(all("applied"));
  await sendQueue();
  expect(sent).toHaveLength(1);
  expect(sent[0].map((o) => [o.id, o.body])).toEqual([
    ["b", at(0)],
    ["a", at(5, { title: "new" })],
  ]);
});

it("an older version never replaces a newer queued one", async () => {
  await enqueue(write("a", { body: at(5) }));
  await enqueue(write("a", { body: at(1) }));
  expect(await listQueue()).toMatchObject([{ body: at(5) }]);
});

it("an edit made while its older version is being sent is not lost", async () => {
  await enqueue(write("a"));
  const sent = server(async (operations, call) => {
    if (call === 1) await enqueue(write("a", { body: at(5) }));
    return operations.map(() => "applied");
  });
  expect(await sendQueue()).toBe("done");
  expect(sent.map((b) => b[0].body)).toEqual([at(0), at(5)]);
  expect(await listQueue()).toEqual([]);
});

it.each(["refused", "kept"])(
  "an edit made while its older version is being %s leaves no ghost entry",
  async (status) => {
    await enqueue(write("a"));
    const sent = server(async (operations, call) => {
      if (call === 1) await enqueue(write("a", { body: at(5) }));
      return operations.map(() => (call === 1 ? status : "applied"));
    });
    expect(await sendQueue()).toBe("done");
    expect(sent.map((b) => b[0].body)).toEqual([at(0), at(5)]);
    expect(await listQueue()).toEqual([]);
  },
);

it("an edit in the queue stays older than any edit made on another device", async () => {
  await enqueue(write("a"));
  const times: string[] = [];
  for (let i = 0; i < 2; i++)
    await editQueued(write("a"), (entry, updated_at) => {
      times.push(updated_at);
      return { ...entry, body: { updated_at } };
    });
  // Another device moves updated_at by a millisecond at least.
  expect(times).toEqual([
    "2026-01-01T00:00:00.000001Z",
    "2026-01-01T00:00:00.000002Z",
  ]);
  expect(await listQueue()).toMatchObject([{ body: { updated_at: times[1] } }]);
});

it("an entry that lost to a newer row is no base for an edit", async () => {
  await enqueue(write("a"));
  server(all("kept"));
  await sendQueue();
  const edit = vi.fn();
  expect(await editQueued(write("a"), edit)).toBe(false);
  expect(await editQueued(write("none"), edit)).toBe(false);
  expect(edit).not.toHaveBeenCalled();
});

it.each([
  ["no connection", offline],
  ["502", () => new Response("bad gateway", { status: 502 })],
  ["500", () => Response.json({}, { status: 500 })],
  ["403", () => Response.json({}, { status: 403 })],
  ["404", () => Response.json({}, { status: 404 })],
  ["a page that is not our API", () => new Response("<html>")],
  ["an answer for another batch", () => ["applied", "applied"]],
  ["an empty answer", () => []],
])("keeps the entry after %s", async (_, answer) => {
  await enqueue(write("a"));
  server(answer);
  expect(await sendQueue()).toBe("retry");
  expect(await queued()).toEqual(["a"]);
  expect((await listQueue())[0].error).toBeUndefined();
});

it("a 401 keeps the queue and asks to sign in", async () => {
  await enqueue(write("a"));
  const asked = vi.fn();
  window.addEventListener(UNAUTHORIZED_EVENT, asked, { once: true });
  server(() => Response.json({}, { status: 401 }));
  expect(await sendQueue()).toBe("signed-out");
  expect(asked).toHaveBeenCalled();
  expect(await queued()).toEqual(["a"]);
});

it("handles each result by itself: refused and kept stay with a reason, failed is sent again later", async () => {
  for (const id of ["ok", "bad", "old", "busy", "ok2"])
    await enqueue(write(id));
  const sent = server(() => [
    "applied",
    "refused",
    "kept",
    "failed",
    "applied",
  ]);
  expect(await sendQueue()).toBe("retry");
  expect((await listQueue()).map((e) => [e.id, e.error])).toEqual([
    ["bad", "why refused"],
    ["old", expect.stringContaining("newer change")],
    ["busy", undefined],
  ]);
  expect(sent).toHaveLength(1);
  // Only the failed one goes again by itself.
  const again = server(all("applied"));
  await sendQueue();
  expect(ids(again)).toEqual([["busy"]]);
});

it("a refused entry can be retried or discarded", async () => {
  await enqueue(write("a"));
  await enqueue(write("b"));
  server(all("refused"));
  await sendQueue();
  const [a, b] = await listQueue();
  await discardQueued(b.seq);
  await retryQueued(a.seq);
  expect((await listQueue()).map((e) => [e.id, e.error])).toEqual([
    ["a", undefined],
  ]);
  const sent = server(all("applied"));
  await sendQueue();
  expect(ids(sent)).toEqual([["a"]]);
});

it("a batch refused as a whole is sent one by one, so only the bad entry is marked", async () => {
  for (const id of ["a", "bad", "c"]) await enqueue(write(id));
  const sent = server((operations) =>
    operations.some((o) => o.id === "bad")
      ? Response.json({}, { status: 413 })
      : operations.map(() => "applied"),
  );
  expect(await sendQueue()).toBe("done");
  expect(ids(sent)).toEqual([["a", "bad", "c"], ["a"], ["bad"], ["c"]]);
  expect(await listQueue()).toMatchObject([
    { id: "bad", error: "It is too large to send." },
  ]);
});

it("sendOrQueue: sends when it can, queues when the server can't be reached", async () => {
  expect(await sendOrQueue(write("a"), async () => 1)).toEqual({ sent: 1 });
  expect(await listQueue()).toEqual([]);
  for (const [id, error] of [
    ["net", new TypeError("Failed to fetch")],
    ["slow", new DOMException("late", "TimeoutError")],
    ["proxy", Object.assign(new Error(), { status: 502 })],
  ] as const) {
    const out = await sendOrQueue(write(id), () => Promise.reject(error));
    expect(out).toEqual({ queued: true });
  }
  expect(await queued()).toEqual(["net", "slow", "proxy"]);
});

it("sendOrQueue: the write is on disk while it is being sent, but not sent twice or announced", async () => {
  const seen: unknown[] = [];
  const listen = (e: Event) => seen.push(e);
  window.addEventListener(QUEUE_EVENT, listen);
  const sent = server(all("applied"));
  await sendOrQueue(write("a"), async () => {
    const [entry] = await listQueue();
    expect(entry).toMatchObject(write("a"));
    expect(isHeld(entry)).toBe(true);
    expect(await sendQueue()).toBe("retry"); // someone else's round leaves it alone
  });
  window.removeEventListener(QUEUE_EVENT, listen);
  expect(sent).toEqual([]);
  expect(seen).toEqual([]);
  expect(await listQueue()).toEqual([]);
});

it("sendOrQueue: an entry left by an app that was closed is sent once its time is over", async () => {
  void sendOrQueue(write("a"), () => new Promise(() => {}));
  await vi.waitFor(async () => expect(await queued()).toEqual(["a"]));
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now + 60_000);
  const sent = server(all("applied"));
  expect(await sendQueue()).toBe("done");
  expect(ids(sent)).toEqual([["a"]]);
});

it("sendOrQueue: a clock set back does not hold an entry for longer", async () => {
  void sendOrQueue(write("a"), () => new Promise(() => {}));
  await vi.waitFor(async () => expect(await queued()).toEqual(["a"]));
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now - 3_600_000);
  expect((await listQueue()).map(isHeld)).toEqual([false]);
});

it("sendOrQueue: no answer, but a sync sent it meanwhile: not a failed save", async () => {
  server(all("applied"));
  const saved = await sendOrQueue(write("a"), async () => {
    const now = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(now + 11_000);
    expect(await sendQueue()).toBe("done");
    clock.mockRestore();
    return offline();
  });
  expect(saved).toEqual({ queued: true });
  expect(await listQueue()).toEqual([]);
});

it("sendOrQueue: no answer, and signed out meanwhile: the save failed", async () => {
  await expect(
    sendOrQueue(write("a"), async () => {
      await clearOfflineData();
      return offline();
    }),
  ).rejects.toThrow("Failed to fetch");
  expect(await listQueue()).toEqual([]);
});

it("sendOrQueue: other tabs hear when the entry is gone", async () => {
  const otherTab = new BroadcastChannel(QUEUE_EVENT);
  const heard = new Promise((resolve) => {
    otherTab.onmessage = resolve;
  });
  await sendOrQueue(write("a"), async () => "ok");
  await heard;
  otherTab.close();
});

it("an entry that replaces another says so: the server may never have had it", async () => {
  await enqueue(write("a"));
  expect((await listQueue())[0].edited).toBeUndefined();
  await enqueue(write("a", { body: at(1) }));
  expect((await listQueue())[0].edited).toBe(true);
  // Also after the server refused it and the user tries again.
  server(all("refused"));
  await sendQueue();
  const [{ seq }] = await listQueue();
  await retryQueued(seq);
  const [entry] = await listQueue();
  expect(entry.error).toBeUndefined();
  expect(entry.edited).toBe(true);
});

it("sendOrQueue: a 401 keeps the write for after the sign-in", async () => {
  const error = Object.assign(new Error(), { status: 401 });
  expect(await sendOrQueue(write("a"), () => Promise.reject(error))).toEqual({
    queued: true,
  });
  expect((await listQueue()).map(isHeld)).toEqual([false]);
});

it("sendOrQueue: any other answer from the server is never queued", async () => {
  for (const status of [400, 403, 422, 500]) {
    const error = Object.assign(new Error(), { status });
    expect(isUnreachable(error)).toBe(false);
    await expect(
      sendOrQueue(write("a"), () => Promise.reject(error)),
    ).rejects.toBe(error);
  }
  expect(await listQueue()).toEqual([]);
});

it("sendOrQueue: a row with a queued version joins the queue instead of passing it", async () => {
  await enqueue(write("a"));
  const send = vi.fn();
  await sendOrQueue(write("a", { body: at(3) }), send);
  expect(send).not.toHaveBeenCalled();
  expect(await listQueue()).toMatchObject([{ id: "a", body: at(3) }]);
});

it.each([
  ["refused (private mode)", "open"],
  ["full", "add"],
])(
  "sendOrQueue: with a database that is %s the save fails at once",
  async (_, broken) => {
    const error = new TypeError("Failed to fetch");
    const quota = new DOMException("full", "QuotaExceededError");
    if (broken === "open") {
      // A fresh module, with no database open yet.
      vi.resetModules();
      const fresh = await import("@lifeboard/api-client");
      vi.spyOn(indexedDB, "open").mockImplementation(() => {
        throw new DOMException("no", "SecurityError");
      });
      await expect(
        fresh.sendOrQueue(write("a"), () => Promise.reject(error)),
      ).rejects.toBe(error);
    } else {
      vi.spyOn(IDBObjectStore.prototype, "add").mockImplementation(() => {
        throw quota;
      });
      await expect(
        sendOrQueue(write("a"), () => Promise.reject(error)),
      ).rejects.toBe(error);
    }
    vi.restoreAllMocks();
    expect(await listQueue()).toEqual([]);
  },
);

it("a full disk while replacing an entry keeps the old one", async () => {
  await enqueue(write("a"));
  vi.spyOn(IDBObjectStore.prototype, "add").mockImplementation(() => {
    throw new DOMException("full", "QuotaExceededError");
  });
  await expect(enqueue(write("a", { body: at(5) }))).rejects.toThrow("full");
  vi.restoreAllMocks();
  expect(await listQueue()).toMatchObject([{ id: "a", body: at(0) }]);
});

it("reports every change", async () => {
  const seen: unknown[] = [];
  const listen = (e: Event) => seen.push((e as CustomEvent).detail);
  window.addEventListener(QUEUE_EVENT, listen);
  await enqueue(write("a"));
  server(all("applied"));
  await sendQueue();
  window.removeEventListener(QUEUE_EVENT, listen);
  // Plain events come from other tabs too, so only the first kind is counted.
  expect(seen.filter((detail) => detail === "added")).toHaveLength(1);
  expect(seen.at(-1)).toBeNull();
});

it("withSyncLock lets one sender run at a time, so nothing is sent twice", async () => {
  for (const id of ["a", "b"]) await enqueue(write(id));
  const sent = server(all("applied"));
  await Promise.all([withSyncLock(sendQueue), withSyncLock(sendQueue)]);
  expect(ids(sent)).toEqual([["a", "b"]]);
  await expect(
    withSyncLock(() => Promise.reject(new Error("x"))),
  ).rejects.toThrow("x");
  expect(await withSyncLock(async () => 1)).toBe(1); // a failure frees it
});

it("a copy grows page by page, and is complete only when a page says so", async () => {
  const row = (id: string, title = id) => ({ id, title });
  await updateCopy("library/items", {
    put: [row("a"), row("b")],
    remove: [],
    cursor: 1,
  });
  await updateCopy("other/items", { put: [row("z")], remove: [], cursor: 9 });
  expect(await readCopy("library/items")).toEqual({
    rows: [row("a"), row("b")],
    cursor: 1,
    syncedAt: undefined,
  });
  await updateCopy("library/items", {
    put: [row("b", "B2")],
    remove: ["a", "never-had-it"],
    cursor: 2,
    syncedAt: "t",
  });
  await updateCopy("library/items", { put: [], remove: [], cursor: 3 });
  expect(await readCopy("library/items")).toEqual({
    rows: [row("b", "B2")],
    cursor: 3,
    syncedAt: "t",
  });
  expect(await copyCursor("library/items")).toBe(3);
  expect(await copyCursor("none")).toBeUndefined();
});

it("the end of a session forgets the copies, signing out forgets everything", async () => {
  await enqueue(write("a"));
  const page = { put: [{ id: "x" }], remove: [], cursor: 1, syncedAt: "t" };
  await updateCopy("library/items", page);
  await clearCopies();
  expect(await readCopy("library/items")).toEqual({ rows: [] });
  expect(await queued()).toEqual(["a"]);
  await updateCopy("library/items", page);
  await clearOfflineData();
  expect(await readCopy("library/items")).toEqual({ rows: [] });
  expect(await listQueue()).toEqual([]);
});

it("refreshCopy: in turn with the sync, one pull for the saves made meanwhile, errors ignored", async () => {
  const steps: string[] = [];
  let finish = () => {};
  const first = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const syncing = withSyncLock(async () => {
    await first;
    steps.push("sync done");
  });
  let pulls = 0;
  const pull = async () => {
    const n = ++pulls;
    steps.push(`pull ${n} starts`);
    if (n === 1) refreshCopy(pull); // a save while it runs needs another one
    await Promise.resolve();
    steps.push(`pull ${n} ends`);
    throw new Error("the copy stays as it was");
  };
  refreshCopy(pull);
  refreshCopy(pull);
  expect(steps).toEqual([]);
  finish();
  await syncing;
  await vi.waitFor(() => expect(steps).toContain("pull 2 ends"));
  await withSyncLock(async () => {});
  expect(steps).toEqual([
    "sync done",
    "pull 1 starts",
    "pull 1 ends",
    "pull 2 starts",
    "pull 2 ends",
  ]);
});

// Last: the second tab's copy of the module keeps listening.
it("sendOrQueue: no answer, and signed out in another tab meanwhile: the save failed", async () => {
  vi.resetModules();
  const otherTab = await import("@lifeboard/api-client");
  expect(otherTab.clearOfflineData).not.toBe(clearOfflineData);
  let events = 0;
  const count = () => {
    events++;
  };
  window.addEventListener(QUEUE_EVENT, count);
  await expect(
    sendOrQueue(write("a"), async () => {
      await otherTab.clearOfflineData();
      // Its own, and this tab's on hearing of it.
      await vi.waitFor(() => expect(events).toBe(2));
      return offline();
    }),
  ).rejects.toThrow("Failed to fetch");
  window.removeEventListener(QUEUE_EVENT, count);
  expect(await listQueue()).toEqual([]);
});

// ---- files (photos that wait) ----

const file = (id: string, size: number, plugin = "library") => ({
  plugin,
  id,
  parent: "item",
  blob: new Blob([new Uint8Array(size)], { type: "image/jpeg" }),
  label: `Photo ${id}`,
});

it("keeps files in order, refuses past the limits, and keeps each plugin's own count", async () => {
  const limits = { count: 2, bytes: 10 };
  await queueFile(file("a", 4), limits);
  await queueFile(file("b", 4), limits);
  await expect(queueFile(file("c", 1), limits)).rejects.toMatchObject({
    reason: "count",
  });
  await queueFile(file("x", 9, "other"), limits); // another plugin has its own room
  await removeFile("b");
  await expect(queueFile(file("c", 7), limits)).rejects.toMatchObject({
    reason: "bytes",
  });
  await queueFile(file("c", 6), limits);
  const mine = await listFiles("library");
  expect(mine.map((f) => [f.id, f.blob.size, f.blob.type])).toEqual([
    ["a", 4, "image/jpeg"],
    ["c", 6, "image/jpeg"],
  ]);
  expect(await countFiles()).toBe(3);
});

it("refuses a file whose id is already kept, and leaves the first one as it was", async () => {
  await queueFile(file("a", 4), { count: 5, bytes: 100 });
  await expect(
    queueFile(file("a", 9), { count: 5, bytes: 100 }),
  ).rejects.toThrow();
  const [kept] = await listFiles("library");
  expect(kept.blob.size).toBe(4);
  expect(await countFiles()).toBe(1);
});

it("lists the files of every plugin, oldest first", async () => {
  const limits = { count: 5, bytes: 100 };
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    for (const [id, plugin] of [
      ["a", "library"],
      ["x", "other"],
      ["b", "library"],
    ]) {
      await queueFile(file(id, 1, plugin), limits);
      vi.advanceTimersByTime(10);
    }
  } finally {
    vi.useRealTimers();
  }
  expect((await listAllFiles()).map((f) => f.id)).toEqual(["a", "x", "b"]);
});

it("discarding an entry drops the files that wait for its row, and only those", async () => {
  const limits = { count: 5, bytes: 100 };
  await enqueue(write("item")); // the row the files are for ("item")
  await enqueue(write("elsewhere"));
  await queueFile(file("a", 1), limits);
  await queueFile({ ...file("b", 1), parent: "elsewhere" }, limits);
  await queueFile({ ...file("c", 1, "other"), parent: "item" }, limits); // another plugin's
  const [entry] = await listQueue();
  await discardQueued(entry.seq);
  expect((await listAllFiles()).map((f) => f.id)).toEqual(["b", "c"]);
  expect(await listQueue()).toHaveLength(1);
});

it("discarding an entry that lost to a newer row, or replaced an older version, keeps the files", async () => {
  const limits = { count: 5, bytes: 100 };
  await enqueue(write("item"));
  await queueFile(file("a", 1), limits);
  await keepQueued((await listQueue())[0].seq); // the server has the row
  await discardQueued((await listQueue())[0].seq);
  expect(await listFiles("library")).toHaveLength(1);

  await enqueue(write("edited", { body: at(1) }));
  await editQueued(
    { plugin: "library", kind: "items", id: "edited" },
    (entry, updated_at) => ({ ...entry, body: { updated_at } }),
  ); // the server may have the first version
  await queueFile({ ...file("b", 1), parent: "edited" }, limits);
  await discardQueued((await listQueue())[0].seq);
  expect((await listFiles("library")).map((f) => f.id)).toEqual(["a", "b"]);
});

it("marks a file as refused with a reason, and says when it is gone", async () => {
  await queueFile(file("a", 1), { count: 5, bytes: 100 });
  expect(await refuseFile("a", "no")).toBe(true);
  expect((await listFiles("library"))[0].error).toBe("no");
  await removeFile("a");
  expect(await refuseFile("a", "no")).toBe(false);
});

it("an ended session keeps the files; signing out forgets them", async () => {
  await queueFile(file("a", 1), { count: 5, bytes: 100 });
  await clearCopies();
  expect(await listFiles("library")).toHaveLength(1);
  await clearOfflineData();
  expect(await listFiles("library")).toEqual([]);
});

it("tells the window and other tabs when files change", async () => {
  const seen = vi.fn();
  window.addEventListener(QUEUE_EVENT, seen);
  await queueFile(file("a", 1), { count: 5, bytes: 100 });
  expect(seen).toHaveBeenLastCalledWith(
    expect.objectContaining({ detail: "added" }), // so the shell sends it
  );
  seen.mockClear();
  await removeFile("a");
  window.removeEventListener(QUEUE_EVENT, seen);
  expect(seen).toHaveBeenCalled(); // so lists of waiting files refresh
});
