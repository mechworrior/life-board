// What this device keeps in IndexedDB, shared by the shell and the plugins (ADR 0017):
// - the queue: writes that could not reach the server, sent later through POST /api/sync;
// - copies: a plugin's rows, kept to answer from while offline.
// Every function rejects where IndexedDB is missing or refused (private modes, a full disk);
// callers then behave as if this module did not exist.
import { createApiClient } from "./client";

export interface QueuedWrite {
  plugin: string;
  kind: string; // the plugin's SyncHandler kind
  id: string; // the row's UUID, made on this device
  body: { updated_at: string }; // what the plugin's PUT route takes
  label: string; // what the user calls it
}

export interface QueueEntry extends QueuedWrite {
  seq: number; // send order; a newer version of the same row gets a new one
  queuedAt: string;
  error?: string; // why it was not saved; set entries are not sent again by themselves
}

// Fired on window when the queue changed, in this tab (detail "added": something new to send)
// or in another one.
export const QUEUE_EVENT = "lifeboard:queue";

// ---- database ----

const STORES = ["queue", "rows", "copies"] as const;
type Store = (typeof STORES)[number];

let opening: Promise<IDBDatabase> | undefined;

function openDb(): Promise<IDBDatabase> {
  opening ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("lifeboard", 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      // A key that autoIncrement handed out is never handed out again.
      db.createObjectStore("queue", {
        keyPath: "seq",
        autoIncrement: true,
      }).createIndex("row", ["plugin", "kind", "id"], { unique: true });
      db.createObjectStore("rows"); // key: [copy name, row id]
      db.createObjectStore("copies"); // key: copy name
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      // Reopen on the next use after the browser, or a newer version of the app, closes it.
      const forget = () => {
        opening = undefined;
      };
      db.onclose = forget;
      db.onversionchange = () => {
        db.close();
        forget();
      };
      resolve(db);
    };
  }).catch((error) => {
    opening = undefined;
    throw error;
  });
  return opening;
}

const result = <T>(request: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

// Resolves once the transaction is on disk; any failure undoes all of it.
async function transact<T>(
  stores: readonly Store[],
  mode: IDBTransactionMode,
  run: (store: (name: Store) => IDBObjectStore) => Promise<T>,
): Promise<T> {
  const db = await openDb();
  const tx = db.transaction(stores, mode, { durability: "strict" });
  const committed = new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(tx.error ?? new Error("aborted"));
  });
  committed.catch(() => {}); // reported below, or by run()
  try {
    const value = await run((name) => tx.objectStore(name));
    await committed;
    return value;
  } catch (error) {
    try {
      tx.abort();
    } catch {
      // already over
    }
    throw error;
  }
}

// ---- queue ----

const otherTabs =
  typeof BroadcastChannel === "undefined"
    ? undefined
    : new BroadcastChannel(QUEUE_EVENT);
otherTabs?.addEventListener("message", () =>
  window.dispatchEvent(new CustomEvent(QUEUE_EVENT)),
);

function changed(detail?: "added") {
  window.dispatchEvent(new CustomEvent(QUEUE_EVENT, { detail }));
  otherTabs?.postMessage(null);
}

type Row = Pick<QueuedWrite, "plugin" | "kind" | "id">;

const findRow = (store: IDBObjectStore, { plugin, kind, id }: Row) =>
  result<QueueEntry | undefined>(store.index("row").get([plugin, kind, id]));

/** Everything not sent yet, refused entries included, in send order. */
export const listQueue = () =>
  transact(["queue"], "readonly", (store) =>
    result<QueueEntry[]>(store("queue").getAll()),
  );

/** The unsent version of one row. */
export const findQueued = (row: Row) =>
  transact(["queue"], "readonly", (store) => findRow(store("queue"), row));

/**
 * Keeps a write until it is sent. A body is the whole row, so a newer one replaces the entry
 * the row already has, and an older one (a slow request that gave up late) is dropped.
 */
export async function enqueue(write: QueuedWrite) {
  await transact(["queue"], "readwrite", async (store) => {
    const old = await findRow(store("queue"), write);
    if (old) {
      if (Date.parse(old.body.updated_at) > Date.parse(write.body.updated_at))
        return;
      await result(store("queue").delete(old.seq));
    }
    const { plugin, kind, id, body, label } = write;
    const queuedAt = new Date().toISOString();
    await result(
      store("queue").add({ plugin, kind, id, body, label, queuedAt }),
    );
  });
  // Ask the browser not to evict it when the disk fills up. Best effort.
  void navigator.storage?.persist?.().catch(() => {});
  changed("added");
}

// By seq, so an entry replaced meanwhile is left alone.
async function settle(changes: { seq: number; error?: string }[]) {
  if (changes.length === 0) return;
  await transact(["queue"], "readwrite", async (store) => {
    for (const { seq, error } of changes) {
      if (error === undefined) await result(store("queue").delete(seq));
      else {
        const entry = await result<QueueEntry | undefined>(
          store("queue").get(seq),
        );
        if (entry) await result(store("queue").put({ ...entry, error }));
      }
    }
  });
  changed();
}

export const discardQueued = (seq: number) => settle([{ seq }]);

export async function retryQueued(seq: number) {
  await transact(["queue"], "readwrite", async (store) => {
    const entry = await result<QueueEntry | undefined>(store("queue").get(seq));
    if (!entry) return;
    const { error: _, ...pending } = entry;
    await result(store("queue").put(pending));
  });
  changed("added");
}

/** No answer from the app itself: offline, timed out, or only the proxy is up. */
export function isUnreachable(error: unknown): boolean {
  const { name, status } = (error ?? {}) as { name?: string; status?: number };
  return (
    error instanceof TypeError || // fetch's network error
    name === "TimeoutError" ||
    (status !== undefined && status >= 502 && status <= 504)
  );
}

/**
 * Sends a write, or queues it when the server can't be reached. While an older version of the
 * row is still queued the new one joins the queue, so it cannot be overtaken.
 */
export async function sendOrQueue<T>(
  write: QueuedWrite,
  send: () => Promise<T>,
): Promise<{ sent: T } | { queued: true }> {
  const waiting = await findQueued(write).catch(() => undefined);
  if (waiting) {
    await enqueue(write);
    return { queued: true };
  }
  try {
    return { sent: await send() };
  } catch (error) {
    if (!isUnreachable(error)) throw error;
    await enqueue(write).catch(() => {
      throw error;
    });
    return { queued: true };
  }
}

// ---- sending ----

const SEND_TIMEOUT_MS = 20_000;
const MAX_BATCH = 50;
// In UTF-16 units, at most 3 bytes each: well under the server's 1 MiB body limit.
const MAX_BATCH_LENGTH = 256 * 1024;
const KEPT =
  "A newer change from another device was kept; this one was not saved.";

let tail: Promise<unknown> = Promise.resolve();

/**
 * One holder at a time across tabs: sending, pulling a copy, signing out. Without Web Locks
 * (only missing outside secure contexts, where passkeys don't work either) it orders this tab
 * only; two tabs may then send an entry twice, which the server takes as one.
 */
export function withSyncLock<T>(run: () => Promise<T>): Promise<T> {
  if (navigator.locks)
    return navigator.locks.request("lifeboard-sync", run) as Promise<T>;
  const next = tail.then(run);
  tail = next.catch(() => {});
  return next;
}

function nextBatch(entries: QueueEntry[], max: number) {
  const batch: QueueEntry[] = [];
  let length = 0;
  for (const entry of entries.slice(0, max)) {
    length += JSON.stringify(entry.body).length;
    if (batch.length > 0 && length > MAX_BATCH_LENGTH) break;
    batch.push(entry);
  }
  return batch;
}

/**
 * Sends the queue in order; call it inside withSyncLock. An entry leaves the queue only when the
 * server says what became of it. "retry": some could not be sent now; "signed-out": a 401 (the
 * client has fired UNAUTHORIZED_EVENT) and everything is kept.
 */
export async function sendQueue(): Promise<"done" | "retry" | "signed-out"> {
  const api = createApiClient(window.location.origin);
  const failed = new Set<number>();
  let max = MAX_BATCH;
  for (;;) {
    // Read again each round: the user may have added, changed or discarded something.
    const waiting = (await listQueue()).filter(
      (e) => e.error === undefined && !failed.has(e.seq),
    );
    const batch = nextBatch(waiting, max);
    if (batch.length === 0) return failed.size > 0 ? "retry" : "done";
    const operations = batch.map(({ plugin, kind, id, body }) => ({
      plugin,
      kind,
      id,
      body,
    }));
    const answer = await api
      .POST("/api/sync", {
        body: { operations },
        signal: AbortSignal.timeout(SEND_TIMEOUT_MS),
      })
      .catch(() => undefined); // offline, timed out, or not our server's JSON
    const status = answer?.response.status;
    if (status === 401) return "signed-out";
    const results = answer?.data?.results;
    if (results?.length === batch.length) {
      await settle(
        batch.flatMap(({ seq }, i) => {
          const { status, detail } = results[i];
          if (status === "applied") return [{ seq }];
          if (status === "kept") return [{ seq, error: KEPT }];
          if (status === "refused")
            return [{ seq, error: detail ?? "The server refused it." }];
          failed.add(seq);
          return [];
        }),
      );
    } else if (status === 413 || status === 422) {
      // Something in the batch is unacceptable as a whole: find out which, one at a time.
      if (batch.length > 1) max = 1;
      else
        await settle([
          {
            seq: batch[0].seq,
            error:
              status === 413
                ? "It is too large to send."
                : "The server could not read it.",
          },
        ]);
    } else return "retry";
  }
}

// ---- copies ----

export interface OfflineCopy<T> {
  rows: T[];
  cursor?: unknown; // where the next pull goes on
  syncedAt?: string; // when the copy was last complete; unset while the first pull is unfinished
}

export const readCopy = <T>(name: string): Promise<OfflineCopy<T>> =>
  transact(["rows", "copies"], "readonly", async (store) => {
    // [name, x] for every string x: an array sorts after all strings.
    const range = IDBKeyRange.bound([name], [name, []]);
    const rows = await result<T[]>(store("rows").getAll(range));
    const state = await result(store("copies").get(name));
    return { ...state, rows };
  });

/** The cursor of a copy, without reading its rows. */
export const copyCursor = (name: string): Promise<unknown> =>
  transact(["copies"], "readonly", async (store) => {
    const state = await result(store("copies").get(name));
    return state?.cursor;
  });

/** Applies one pulled page, rows and cursor together; call it inside withSyncLock. */
export const updateCopy = (
  name: string,
  page: {
    put: { id: string }[];
    remove: string[];
    cursor: unknown;
    syncedAt?: string; // set when this page completes the copy
  },
): Promise<void> =>
  transact(["rows", "copies"], "readwrite", async (store) => {
    for (const row of page.put) store("rows").put(row, [name, row.id]);
    for (const id of page.remove) store("rows").delete([name, id]);
    const old = await result(store("copies").get(name));
    const { cursor, syncedAt = old?.syncedAt } = page;
    await result(store("copies").put({ cursor, syncedAt }, name));
  });

const clear = (stores: readonly Store[]) =>
  transact(stores, "readwrite", async (store) => {
    for (const name of stores) await result(store(name).clear());
  });

/** Forgets the copies but keeps the queue: the session ended, the unsent entries have not. */
export const clearCopies = () => clear(["rows", "copies"]);

/** Forgets everything, unsent entries too: the user signed out. */
export async function clearOfflineData() {
  await clear(STORES);
  changed();
}
