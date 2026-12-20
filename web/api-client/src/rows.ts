// Reading and editing a plugin's rows while some of them wait in the queue (ADR 0017). A plugin
// describes each kind of row once, as a RowKind, and wraps these functions in its own hooks.
import { type ApiError, isUnreachable, waitForServer } from "./client";
import {
  discardQueued,
  editQueued,
  findQueued,
  isHeld,
  isNewer,
  keepQueued,
  listQueue,
  type QueueEntry,
  sendOrQueue,
} from "./offline";

/** What every row has that is written by last write wins. */
export interface SyncedRow {
  id: string;
  updated_at: string;
  deleted_at?: string | null; // set: the row is deleted
}

/** One kind of row: the server's `Row`, and `Fields`, its PUT body without updated_at. */
export interface RowKind<Row extends SyncedRow, Fields extends object> {
  plugin: string;
  kind: string; // the plugin's SyncHandler kind
  get(id: string, signal?: AbortSignal): Promise<Row>; // rejects with an ApiError
  put(
    id: string,
    body: Fields & { updated_at: string },
    signal: AbortSignal,
  ): Promise<Row>; // the server's row now
  fieldsOf(row: Row): Fields; // all of them: a PUT replaces the whole row
  /** The row the server will make of a body; `known` is the one it has, if that is known. */
  toRow(id: string, body: Fields & { updated_at: string }, known?: Row): Row;
  label(row: Row): string | undefined; // for the Sync screen; undefined keeps the entry's
}

// What a plugin queues is its own body.
const bodyOf = <Fields>(entry: QueueEntry) =>
  entry.body as Fields & { updated_at: string };

/** How long to wait for the server before answering from this device, or queueing a save. The
 * server itself may wait 4 s for another service before it answers. */
export const FALLBACK_MS = 8_000;

// An edit without an answer fails after this long, so a form never hangs.
const SAVE_TIMEOUT_MS = 20_000;

/** updated_at for an edit: now, but always after the row's stored one, so a slow device clock
 * can't make the server keep the old row. */
export const nextUpdatedAt = (previous: string) =>
  new Date(Math.max(Date.now(), Date.parse(previous) + 1)).toISOString();

const sameInstant = (a: string, b: string) => Date.parse(a) === Date.parse(b);

/** Whether the version that waits is newer than the server's row, if that has one. A kept entry
 * has lost to a newer row, so it never is. */
export const isAhead = (entry: QueueEntry, row?: { updated_at: string }) =>
  !entry.kept && (!row || isNewer(entry.body.updated_at, row.updated_at));

// ---- lists ----

/** A row as this device knows it. */
export type LocalRow<Row> = Row & {
  unsent?: "sending" | "waiting" | "refused"; // sending: by the form that made it
};

/** The rows with the newer versions that wait here in their place, those first. They may be
 * deleted, or not belong in the list that was asked for: filter the result. With `copy`, the rows
 * are this device's copy: an entry that lost since then stands in for the server's row, which the
 * copy does not have yet. */
export async function withUnsent<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  rows: Row[],
  copy?: { copiedAt?: string },
): Promise<LocalRow<Row>[]> {
  const queue = await listQueue().catch(() => []);
  const unsent = queue
    .filter((e) => e.plugin === kind.plugin && e.kind === kind.kind)
    .flatMap((entry): LocalRow<Row>[] => {
      const row = rows.find((r) => r.id === entry.id);
      const notCopied =
        copy && !row && entry.kept && entry.kept > (copy.copiedAt ?? "");
      if (!isAhead(entry, row) && !notCopied) return [];
      const local = kind.toRow(entry.id, bodyOf<Fields>(entry), row);
      const pending = isHeld(entry) ? "sending" : "waiting";
      return [{ ...local, unsent: entry.error ? "refused" : pending }];
    });
  const ids = new Set(unsent.map((r) => r.id));
  return [...unsent, ...rows.filter((r) => !ids.has(r.id))];
}

// ---- one row ----

/** Saves a new row, or queues it when the server can't be reached. Call it from a mutation with
 * networkMode "always". */
export function saveRow<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
  fields: Fields,
) {
  const body = { ...fields, updated_at: new Date().toISOString() };
  const label = kind.label(kind.toRow(id, body)) ?? "";
  return sendOrQueue(
    { plugin: kind.plugin, kind: kind.kind, id, body, label },
    () => kind.put(id, body, waitForServer(FALLBACK_MS)),
  );
}

const findWaiting = (of: { plugin: string; kind: string }, id: string) =>
  findQueued({ plugin: of.plugin, kind: of.kind, id }).catch(() => undefined);

// The server's row, or undefined when it has none or can't be asked.
const getIfAny = <Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
) =>
  kind.get(id, waitForServer(FALLBACK_MS)).catch((error) => {
    if (isUnreachable(error) || (error as ApiError).status === 404)
      return undefined;
    throw error;
  });

/** The current version of a row: the server's, or the one that waits here when that is newer. */
export async function readRow<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
): Promise<Row> {
  const entry = await findWaiting(kind, id);
  if (!entry) return kind.get(id);
  const row = await getIfAny(kind, id);
  if (isAhead(entry, row)) return kind.toRow(id, bodyOf<Fields>(entry), row);
  return row ?? kind.get(id);
}

export interface EditResult<Row> {
  row: Row; // the server's row now
  // kept: the server kept a newer change; deleted: nothing was sent;
  // queued: the row had not been sent yet, and now waits in its new version
  outcome: "saved" | "kept" | "deleted" | "queued";
}

// Edits the version that waits in the queue, if it still does.
async function editWaiting<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
  changes: (fresh: Row) => Partial<Fields>,
  known?: Row,
): Promise<EditResult<Row> | undefined> {
  const place = { plugin: kind.plugin, kind: kind.kind, id };
  let edited: EditResult<Row> | undefined;
  await editQueued(place, (entry, updated_at) => {
    const waiting = kind.toRow(id, bodyOf<Fields>(entry), known);
    if (waiting.deleted_at) {
      edited = { row: waiting, outcome: "deleted" };
      return undefined;
    }
    const body = { ...kind.fieldsOf(waiting), ...changes(waiting), updated_at };
    const row = kind.toRow(id, body, known);
    edited = { row, outcome: "queued" };
    return { ...place, body, label: kind.label(row) ?? entry.label };
  });
  return edited;
}

/**
 * Edits an existing row: re-reads it and applies only `changes`, so another device's edits
 * survive and a deleted row stays deleted. That read is why a row the server has cannot be
 * edited offline: a full PUT from an old copy would undo what other devices changed since. A row
 * that waits here in a version the server does not have is edited in the queue instead. Delete a
 * row by changing its deleted_at. Call it from a mutation with networkMode "always".
 */
export async function editRow<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
  changes: (fresh: Row) => Partial<Fields>,
): Promise<EditResult<Row>> {
  const entry = await findWaiting(kind, id);
  // One that lost to a newer row is no base for an edit.
  if (entry && !entry.kept) {
    const known = await getIfAny(kind, id);
    const edited =
      isAhead(entry, known) && (await editWaiting(kind, id, changes, known));
    if (edited) return edited;
  }
  const signal = AbortSignal.timeout(SAVE_TIMEOUT_MS);
  const fresh = await kind.get(id, signal);
  if (fresh.deleted_at) return { row: fresh, outcome: "deleted" };
  const updated_at = nextUpdatedAt(fresh.updated_at);
  const body = { ...kind.fieldsOf(fresh), ...changes(fresh), updated_at };
  const row = await kind.put(id, body, signal);
  // The server keeps its row when ours is not newer.
  const won = sameInstant(row.updated_at, updated_at);
  // What waited is now older than the server's row. It may go unseen only if the server has
  // had it: as the first version, which is where its row comes from, or as the row re-read
  // above. Otherwise it has lost, and the Sync screen says so.
  if (won && entry) {
    const { seq, edited, body: waited } = entry;
    const had = !edited || !isNewer(fresh.updated_at, waited.updated_at);
    await (had ? discardQueued(seq) : keepQueued(seq)).catch(() => {});
  }
  return { row, outcome: won ? "saved" : "kept" };
}
