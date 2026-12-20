// The Library without a connection: the copy of the catalogue on this device, plus the books
// that are still waiting to be sent.
import {
  ApiError,
  copyCursor,
  createApiClient,
  isHeld,
  isNewer,
  type LibraryItemIn,
  type LibraryItemOut,
  listQueue,
  type QueueEntry,
  readCopy,
  updateCopy,
} from "@lifeboard/api-client";
import { display } from "./lib";
import { checkOwned, normalizeText, parseVolume } from "./matching";

const COPY = "library/items";
const PULL_TIMEOUT_MS = 20_000;

// The row key the queue uses; "items" is the server's SyncHandler kind.
export const queueKey = (id: string) => ({
  plugin: "library",
  kind: "items",
  id,
});

/** An item as this device knows it. */
export interface LocalItem extends LibraryItemOut {
  unsent?: "sending" | "waiting" | "refused"; // sending: by the form that made it
}

// ---- the copy ----

type Cursor = { after: string; after_id: string } | undefined;

/** Brings the copy up to date; the shell calls it (WebPlugin.pullOffline). */
export async function pullItems() {
  const api = createApiClient(window.location.origin);
  let cursor = (await copyCursor(COPY)) as Cursor;
  for (;;) {
    const askedAt = new Date().toISOString();
    const { data, error, response } = await api.GET("/api/library/changes", {
      params: { query: cursor ?? {} },
      signal: AbortSignal.timeout(PULL_TIMEOUT_MS),
    });
    if (!data) throw new ApiError(response.status, error);
    const last = data.items.at(-1);
    if (last) cursor = { after: last.received_at, after_id: last.id };
    await updateCopy(COPY, {
      put: data.items.filter((i) => !i.deleted_at),
      remove: data.items.filter((i) => i.deleted_at).map((i) => i.id),
      cursor,
      syncedAt: data.more ? undefined : askedAt,
    });
    if (!data.more) return;
  }
}

// ---- waiting books ----

/** A sent or queued body as the item the server will make of it. */
export function fromBody(
  id: string,
  body: LibraryItemIn,
  known?: LibraryItemOut,
): LibraryItemOut {
  return {
    id,
    kind: body.kind,
    status: body.status,
    title: body.title ?? null,
    subtitle: body.subtitle ?? null,
    title_yomi: body.title_yomi ?? null,
    series: body.series ?? null,
    series_index: body.series_index ?? null,
    edition: body.edition ?? null,
    creators: body.creators,
    isbn13: body.isbn13 ?? null,
    attrs: body.attrs,
    location: body.location ?? null,
    lent_to: body.lent_to ?? null,
    notes: body.notes ?? null,
    acquired_at: body.acquired_at ?? null,
    collection_ids: body.collection_ids,
    created_at: body.created_at,
    updated_at: body.updated_at,
    deleted_at: body.deleted_at ?? null,
    lent_at: known?.lent_at ?? null,
    metadata: known?.metadata ?? null,
    metadata_source: known?.metadata_source ?? null,
    metadata_fetched_at: known?.metadata_fetched_at ?? null,
    metadata_pending: known?.metadata_pending ?? false,
    received_at: known?.received_at ?? body.updated_at,
  };
}

export const bodyOf = (entry: QueueEntry) => entry.body as LibraryItemIn;

/** Whether the version that waits is newer than the server's row, if that has one. A kept entry
 * has lost to a newer row, so it never is. */
export const isAhead = (entry: QueueEntry, row?: LibraryItemOut) =>
  !entry.kept && (!row || isNewer(entry.body.updated_at, row.updated_at));

/** The rows with the newer versions that wait here in their place, those first. With
 * `copy`, the rows are this device's copy: an entry that lost since then stands in for the
 * server's row, which the copy does not have yet. */
export async function withUnsent(
  rows: LibraryItemOut[],
  copy?: { copiedAt?: string },
): Promise<LocalItem[]> {
  const queue = await listQueue().catch(() => []);
  const unsent = queue
    .filter((e) => e.plugin === "library" && e.kind === "items")
    .flatMap((entry): LocalItem[] => {
      const row = rows.find((r) => r.id === entry.id);
      const notCopied =
        copy && !row && entry.kept && entry.kept > (copy.copiedAt ?? "");
      if (!isAhead(entry, row) && !notCopied) return [];
      const item = fromBody(entry.id, bodyOf(entry), row);
      const pending = isHeld(entry) ? "sending" : "waiting";
      return [{ ...item, unsent: entry.error ? "refused" : pending }];
    });
  const ids = new Set(unsent.map((i) => i.id));
  return [...unsent, ...rows.filter((r) => !ids.has(r.id))];
}

// ---- offline answers ----

/** Everything on this device; copiedAt is unset when the copy was never finished. */
async function localItems() {
  const { rows, syncedAt } = await readCopy<LibraryItemOut>(COPY);
  return {
    items: await withUnsent(rows, { copiedAt: syncedAt }),
    copiedAt: syncedAt,
  };
}

export class NoCopyError extends Error {}

export async function checkOwnedOffline(asked: {
  isbn?: string;
  title?: string;
}) {
  const { items, copiedAt } = await localItems();
  const { verdict, items: found } = checkOwned(items, asked);
  // "Not found" means something only over a complete copy.
  if (verdict === "not_found" && !copiedAt) throw new NoCopyError();
  return { verdict, items: found, offline: { copiedAt } };
}

export interface ItemFilters {
  q?: string;
  status?: string;
  collection_id?: string;
  series?: string;
}

const SEARCHED = [
  "title",
  "subtitle",
  "title_yomi",
  "series",
  "creators",
] as const;

/** The server's filters, with a plain substring search. */
export function matches(item: LibraryItemOut, f: ItemFilters): boolean {
  const q = normalizeText(f.q ?? "");
  const text = SEARCHED.map((field) => display(item, field).value);
  return (
    !item.deleted_at &&
    (!f.status || item.status === f.status) &&
    (!f.collection_id || item.collection_ids.includes(f.collection_id)) &&
    (!f.series ||
      normalizeText(display(item, "series").value) ===
        normalizeText(f.series)) &&
    (!q ||
      [...text, item.isbn13 ?? ""].some((t) => normalizeText(t).includes(q)))
  );
}

// By series, volume and title, like the server's list.
function bySeries(a: LibraryItemOut, b: LibraryItemOut): number {
  const name = (i: LibraryItemOut) =>
    normalizeText(display(i, "series").value || display(i, "title").value);
  const volume = (i: LibraryItemOut) =>
    parseVolume(display(i, "series_index").value) ?? Number.MAX_SAFE_INTEGER;
  const [x, y] = [name(a), name(b)];
  return x === y ? volume(a) - volume(b) : x < y ? -1 : 1;
}

export async function listOffline(filters: ItemFilters) {
  const { items, copiedAt } = await localItems();
  if (!copiedAt && items.length === 0) throw new NoCopyError();
  return {
    items: items.filter((i) => matches(i, filters)).sort(bySeries),
    offline: { copiedAt },
  };
}
