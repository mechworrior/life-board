// What this device keeps in IndexedDB, shared by the shell and the plugins (ADR 0017):
// - the queue: writes that could not reach the server, sent later through POST /api/sync;
// - copies: a plugin's rows, kept to answer from while offline;
// - files: binary uploads (a photo) that wait for a connection; the plugin sends them.
// Every function rejects where IndexedDB is missing or refused (private modes, a full disk);
// callers then behave as if this module did not exist.
import { createApiClient, isUnreachable } from "./client";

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
  kept?: string; // when it lost to a newer row on the server; sending it again is no use
  heldUntil?: number; // see isHeld
  edited?: true; // it replaced an older version, so the server may never have had this one
}

// Fired on window when the queue changed, in this tab (detail "added": something new to send)
// or in another one.
export const QUEUE_EVENT = "lifeboard:queue";

// ---- database ----

const STORES = ["queue", "rows", "copies", "files"] as const;
type Store = (typeof STORES)[number];

let opening: Promise<IDBDatabase> | undefined;

function openDb(): Promise<IDBDatabase> {
  opening ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("lifeboard", 2);
    request.onupgradeneeded = (event) => {
      const db = request.result;
      if (event.oldVersion < 1) {
        // A key that autoIncrement handed out is never handed out again.
        db.createObjectStore("queue", {
          keyPath: "seq",
          autoIncrement: true,
        }).createIndex("row", ["plugin", "kind", "id"], { unique: true });
        db.createObjectStore("rows"); // key: [copy name, row id]
        db.createObjectStore("copies"); // key: copy name
      }
      // Version 2: files that wait to be sent (photos).
      if (event.oldVersion < 2)
        db.createObjectStore("files", { keyPath: "id" });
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
// How often the queue was cleared, in any tab.
let clears = 0;
otherTabs?.addEventListener("message", (event) => {
  if (event.data === "cleared") clears++;
  window.dispatchEvent(new CustomEvent(QUEUE_EVENT));
});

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

// Microseconds: the server compares them, a Date drops them.
const micros = (iso: string) =>
  Date.parse(iso) * 1000 +
  Number((/\.\d{3}(\d{1,3})/.exec(iso)?.[1] ?? "").padEnd(3, "0"));

/** Whether updated_at `a` is later than `b`, as the server sees it. */
export const isNewer = (a: string, b: string) => micros(a) > micros(b);

function nextMicrosecond(iso: string): string {
  const next = micros(iso) + 1;
  const rest = String(next % 1000).padStart(3, "0");
  return new Date(Math.floor(next / 1000))
    .toISOString()
    .replace("Z", `${rest}Z`);
}

// Longer than a form waits for its own request.
const HOLD_MS = 10_000;

/** Being sent by the form that made it; left alone until then, in case that app is closed. */
export function isHeld(entry: QueueEntry) {
  const left = (entry.heldUntil ?? 0) - Date.now();
  return left > 0 && left <= HOLD_MS; // more: the clock was set back
}

async function addEntry(
  store: IDBObjectStore,
  { plugin, kind, id, body, label }: QueuedWrite,
  old?: QueueEntry,
  heldUntil?: number,
): Promise<number> {
  if (old) await result(store.delete(old.seq));
  const edited = old && true;
  const entry = { plugin, kind, id, body, label, heldUntil, edited };
  const queuedAt = new Date().toISOString();
  return (await result(store.add({ ...entry, queuedAt }))) as number;
}

// Ask the browser not to evict the queue when the disk fills up. Best effort.
const persist = () => void navigator.storage?.persist?.().catch(() => {});

/**
 * Keeps a write until it is sent. A body is the whole row, so a newer one replaces the entry
 * the row already has, and an older one (a slow request that gave up late) is dropped.
 */
export async function enqueue(write: QueuedWrite) {
  await transact(["queue"], "readwrite", async (store) => {
    const old = await findRow(store("queue"), write);
    if (old && isNewer(old.body.updated_at, write.body.updated_at)) return;
    await addEntry(store("queue"), write, old);
  });
  persist();
  changed("added");
}

/**
 * Edits a row that still waits; false when there is none to edit. The server may have the row
 * after all (its answer was lost) and another device may have changed it since. So the new
 * version is only a microsecond newer than the one it replaces: it beats that one, and loses
 * to any edit made elsewhere, which is at least a millisecond newer. Use the given updated_at.
 */
export async function editQueued(
  row: Row,
  edit: (entry: QueueEntry, updated_at: string) => QueuedWrite | undefined,
): Promise<boolean> {
  const found = await transact(["queue"], "readwrite", async (store) => {
    const old = await findRow(store("queue"), row);
    if (!old || old.kept) return false;
    const write = edit(old, nextMicrosecond(old.body.updated_at));
    if (write) await addEntry(store("queue"), write, old);
    return true;
  });
  if (found) changed("added");
  return found;
}

// By seq, so an entry replaced meanwhile is left alone.
async function settle(
  changes: { seq: number; error?: string; kept?: string }[],
  quiet = false, // here; other tabs may be listing the entry
) {
  if (changes.length === 0) return;
  await transact(["queue"], "readwrite", async (store) => {
    for (const { seq, error, kept } of changes) {
      if (error === undefined) await result(store("queue").delete(seq));
      else {
        const entry = await result<QueueEntry | undefined>(
          store("queue").get(seq),
        );
        // Gone if a newer version took its place meanwhile.
        if (entry) await result(store("queue").put({ ...entry, error, kept }));
      }
    }
  });
  if (quiet) otherTabs?.postMessage(null);
  else changed();
}

const lost = (seq: number) => ({
  seq,
  error: KEPT,
  kept: new Date().toISOString(),
});

/**
 * Whether discarding this entry also drops the files that wait for its row. Not when the server
 * has the row (it lost to a newer one) or may have it (this entry replaced an older version): the
 * files can still be sent there.
 */
export const discardDropsFiles = (entry: QueueEntry) =>
  !entry.kept && !entry.edited;

/** The files that wait for the row of an entry. */
export const filesOfEntry = <F extends { plugin: string; parent: string }>(
  entry: QueueEntry,
  files: F[],
) => files.filter((f) => f.plugin === entry.plugin && f.parent === entry.id);

/** Drops an entry the user gave up, and with it the files that wait for its row (a photo of an
 * item the server will never have). */
export async function discardQueued(seq: number) {
  await transact(["queue", "files"], "readwrite", async (store) => {
    const entry = await result<QueueEntry | undefined>(store("queue").get(seq));
    if (!entry) return;
    await result(store("queue").delete(seq));
    if (!discardDropsFiles(entry)) return;
    const files = await result<StoredFile[]>(store("files").getAll());
    for (const f of filesOfEntry(entry, files))
      await result(store("files").delete(f.id));
  });
  changed();
}

/** Marks an entry as lost to a newer row, as sending it would. */
export const keepQueued = (seq: number) => settle([lost(seq)]);

export async function retryQueued(seq: number) {
  await transact(["queue"], "readwrite", async (store) => {
    const entry = await result<QueueEntry | undefined>(store("queue").get(seq));
    if (!entry) return;
    const { error: _, ...pending } = entry;
    await result(store("queue").put(pending));
  });
  changed("added");
}

/**
 * Sends a write, or queues it when the server can't be reached or wants a new sign-in. It is
 * queued first, so closing the app meanwhile loses nothing, and taken out again once the server
 * has answered. While an older version of the row waits the new one joins the queue, so it
 * cannot be overtaken.
 */
export async function sendOrQueue<T>(
  write: QueuedWrite,
  send: () => Promise<T>,
): Promise<{ sent: T } | { queued: true }> {
  let seq: number | undefined;
  try {
    seq = await transact(["queue"], "readwrite", async (store) => {
      if (await findRow(store("queue"), write)) return undefined;
      const until = Date.now() + HOLD_MS;
      return addEntry(store("queue"), write, undefined, until);
    });
  } catch {
    return { sent: await send() }; // no IndexedDB: as if there were no queue
  }
  if (seq === undefined) {
    await enqueue(write);
    return { queued: true };
  }
  persist();
  const remove = () => settle([{ seq }], true).catch(() => {});
  const clearsBefore = clears;
  let sent: T;
  try {
    sent = await send();
  } catch (error) {
    const { status } = (error ?? {}) as { status?: number };
    if (!isUnreachable(error) && status !== 401) {
      await remove();
      throw error;
    }
    // Missing: a sync has sent it meanwhile, or the user signed out. If the disk fails now, the
    // entry is there all the same and its time runs out by itself.
    const found = await release(write).catch(() => true);
    if (!found && clears !== clearsBefore) throw error;
    return { queued: true };
  }
  await remove();
  return { sent };
}

async function release(row: Row): Promise<boolean> {
  const found = await transact(["queue"], "readwrite", async (store) => {
    const entry = await findRow(store("queue"), row);
    if (entry?.heldUntil)
      await result(store("queue").put({ ...entry, heldUntil: undefined }));
    return entry !== undefined;
  });
  changed("added");
  return found;
}

// ---- files ----

// What IndexedDB holds: the bytes and the type, not the Blob. Every browser stores an ArrayBuffer
// the same way, and the Blob that comes back is made by the page that reads it.
interface StoredFile extends Omit<QueuedFile, "blob"> {
  bytes: ArrayBuffer;
  type: string;
}

const restore = ({ bytes, type, ...file }: StoredFile): QueuedFile => ({
  ...file,
  blob: new Blob([bytes], { type }),
});

/** A binary upload kept until its plugin has sent it (a photo made on a phone without signal). */
export interface QueuedFile {
  plugin: string;
  id: string; // made on this device; the plugin sends it so that a retry is one upload
  parent: string; // what it belongs to (the item's id)
  blob: Blob;
  label: string; // what the user calls it
  queuedAt: string;
  error?: string; // why the server refused it; such a file is not sent again by itself
}

/** What a plugin allows to wait on this device. */
export interface FileLimits {
  count: number;
  bytes: number;
}

/** The files do not fit under the limits; the message says which one. */
export class FileQueueFull extends Error {
  constructor(readonly reason: "count" | "bytes") {
    super(
      reason === "count"
        ? "Too many files are waiting."
        : "Too much is waiting.",
    );
  }
}

/** Everything waiting for one plugin, oldest first, refused ones included. */
export const listFiles = async (plugin: string) =>
  (await listAllFiles()).filter((f) => f.plugin === plugin);

/** Every file of every plugin, oldest first, refused ones included: what the Sync screen lists. */
export const listAllFiles = () =>
  transact(["files"], "readonly", async (store) =>
    (await result<StoredFile[]>(store("files").getAll()))
      .map(restore)
      .sort(
        (a, b) =>
          a.queuedAt.localeCompare(b.queuedAt) || (a.id < b.id ? -1 : 1),
      ),
  );

/** Every file of every plugin: what signing out would lose. */
export const countFiles = () =>
  transact(["files"], "readonly", (store) => result(store("files").count()));

/** Keeps a file until it is sent. Refuses, as FileQueueFull, one that would pass the limits, and
 * one whose id is already kept (it would replace that file). */
export async function queueFile(
  file: Omit<QueuedFile, "queuedAt" | "error">,
  limits: FileLimits,
) {
  const { blob, ...rest } = file;
  const bytes = await blob.arrayBuffer(); // before the transaction: it must not wait for this
  await transact(["files"], "readwrite", async (store) => {
    const mine = (await result<StoredFile[]>(store("files").getAll())).filter(
      (f) => f.plugin === file.plugin,
    );
    if (mine.length >= limits.count) throw new FileQueueFull("count");
    const used = mine.reduce((sum, f) => sum + f.bytes.byteLength, 0);
    if (used + bytes.byteLength > limits.bytes)
      throw new FileQueueFull("bytes");
    await result(
      store("files").add({
        ...rest,
        bytes,
        type: blob.type,
        queuedAt: new Date().toISOString(),
      }),
    );
  });
  persist();
  changed("added");
}

/** The file has been sent, or the user dropped it. */
export async function removeFile(id: string) {
  await transact(["files"], "readwrite", (store) =>
    result(store("files").delete(id)),
  );
  changed();
}

/** Marks a file as refused by the server, with the reason; false when it is gone meanwhile. */
export async function refuseFile(id: string, error: string) {
  const found = await transact(["files"], "readwrite", async (store) => {
    const file = await result<QueuedFile | undefined>(store("files").get(id));
    if (file) await result(store("files").put({ ...file, error }));
    return file !== undefined;
  });
  changed();
  return found;
}

// ---- sending ----

const SEND_TIMEOUT_MS = 20_000;
const MAX_BATCH = 50;
// In UTF-16 units, at most 3 bytes each: well under the server's 1 MiB body limit.
const MAX_BATCH_LENGTH = 256 * 1024;
const KEPT = "A newer change was kept; this one was not saved.";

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
    const unsent = (await listQueue()).filter((e) => e.error === undefined);
    const batch = nextBatch(
      unsent.filter((e) => !failed.has(e.seq) && !isHeld(e)),
      max,
    );
    // What is left failed, or is held by a form that will finish or be closed.
    if (batch.length === 0) return unsent.length > 0 ? "retry" : "done";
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
          if (status === "kept") return [lost(seq)];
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

const waitingPulls = new Set<() => Promise<void>>();

/**
 * Pulls a plugin's copy again after a save that reached the server, so that the copy has it too.
 * Don't await it: the save is done, and the server may be slow. Pulls run one at a time, so an
 * older answer never replaces a newer one, and saves made while one waits share it. A copy that
 * can't be refreshed stays as old as it says it is.
 */
export function refreshCopy(pull: () => Promise<void>): void {
  if (waitingPulls.has(pull)) return;
  waitingPulls.add(pull);
  withSyncLock(() => {
    waitingPulls.delete(pull); // a save from here on may come too late for this one
    return pull();
  }).catch(() => {});
}

const clear = (stores: readonly Store[]) =>
  transact(stores, "readwrite", async (store) => {
    for (const name of stores) await result(store(name).clear());
  });

/** Forgets the copies but keeps the queue: the session ended, the unsent entries have not. */
export const clearCopies = () => clear(["rows", "copies"]);

/** Forgets everything, unsent entries too: the user signed out. */
export async function clearOfflineData() {
  await clear(STORES);
  clears++;
  window.dispatchEvent(new CustomEvent(QUEUE_EVENT));
  otherTabs?.postMessage("cleared");
}
