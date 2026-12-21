// The Library without a connection: the copy of the catalogue on this device, plus the books
// that are still waiting to be sent.
import {
  ApiError,
  copyCursor,
  createApiClient,
  type LibraryItemOut,
  type LocalRow,
  NoCopyError,
  readCopy,
  updateCopy,
  withUnsent,
} from "@lifeboard/api-client";
import { ITEMS } from "./items";
import { display, isBook } from "./lib";
import { type Asked, checkOwned, normalizeText, parseVolume } from "./matching";

const COPY = "library/items";
const PULL_TIMEOUT_MS = 20_000;

// The row key the queue uses.
export const queueKey = (id: string) => ({
  plugin: ITEMS.plugin,
  kind: ITEMS.kind,
  id,
});

/** An item as this device knows it. */
export type LocalItem = LocalRow<LibraryItemOut>;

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

// ---- offline answers ----

/** Everything on this device; copiedAt is unset when the copy was never finished. */
async function localItems() {
  const { rows, syncedAt } = await readCopy<LibraryItemOut>(COPY);
  return {
    items: await withUnsent(ITEMS, rows, { copiedAt: syncedAt }),
    copiedAt: syncedAt,
  };
}

export async function checkOwnedOffline(asked: Asked) {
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
  kind?: string; // book, figure or goods; books include rows of an older kind
}

const SEARCHED = [
  "title",
  "subtitle",
  "title_yomi",
  "series",
  "creators",
] as const;

// What else the server's full-text index holds: the franchise and the characters.
const characters = (item: LibraryItemOut): string[] => {
  const list = (item.attrs as { characters?: unknown }).characters;
  return Array.isArray(list)
    ? list.filter((c): c is string => typeof c === "string")
    : [];
};

/** The server's filters, with a plain substring search. */
export function matches(item: LibraryItemOut, f: ItemFilters): boolean {
  const q = normalizeText(f.q ?? "");
  const text = SEARCHED.map((field) => display(item, field).value);
  return (
    !item.deleted_at &&
    (!f.status || item.status === f.status) &&
    (!f.kind || (f.kind === "book" ? isBook(item) : item.kind === f.kind)) &&
    (!f.collection_id || item.collection_ids.includes(f.collection_id)) &&
    (!f.series ||
      normalizeText(display(item, "series").value) ===
        normalizeText(f.series)) &&
    (!q ||
      [
        ...text,
        item.isbn13 ?? "",
        item.franchise ?? "",
        ...characters(item),
      ].some((t) => normalizeText(t).includes(q)))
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
