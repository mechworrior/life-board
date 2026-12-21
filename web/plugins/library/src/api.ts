import type {
  CheckOwnedResponse,
  FromCopy,
  LibraryCollectionOut,
  LibraryItemIn,
  LibraryItemOut,
  LookupResult,
} from "@lifeboard/api-client";
import {
  ApiError,
  askAgain,
  editRow,
  FALLBACK_MS,
  isNewer,
  orOffline,
  readRow,
  refreshCopy,
  saveRow,
  sendOrQueue,
  unwrap,
  waitForServer,
  withUnsent,
} from "@lifeboard/api-client";
import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, ITEMS } from "./items";
import { type NewKind, splitOff } from "./lib";
import {
  checkOwnedOffline,
  type ItemFilters,
  type LocalItem,
  listOffline,
  matches,
  pullItems,
  queueKey,
} from "./offline";

// The question of the "Do I own this?" sheet; the names are the route's.
export interface CheckOwnedParams {
  isbn?: string;
  title?: string;
  jan?: string;
  kind?: "book" | "figure" | "goods";
  maker?: string;
  characters?: string[];
}

// A 422 from /lookup or /check-owned means the ISBN (or the input) was rejected.
export const isInvalidInput = (e: unknown) =>
  e instanceof ApiError && e.status === 422;

const DATE_LABELS: Record<string, string> = {
  acquired_at: "Acquired",
  release: "Release",
  "attrs.release_first": "First release date given",
  "attrs.ordered_at": "Ordered on",
  "attrs.deposit_paid_at": "Deposit paid on",
  "attrs.payment_due": "Payment due",
  "attrs.paid_at": "Paid on",
  "attrs.remind_after": "Remind me after",
};

/** Why the server refused a save (422) when it names a date: the field and the years allowed. */
export function dateProblem(e: unknown): string | null {
  if (!(e instanceof ApiError) || e.status !== 422) return null;
  const detail = (e.detail as { detail?: unknown } | undefined)?.detail;
  const m = /^([a-z_.]+): year must be (\d{4}) to (\d{4})$/.exec(
    typeof detail === "string" ? detail : "",
  );
  const label = m ? DATE_LABELS[m[1]] : undefined;
  return m && label
    ? `${label}: the year must be between ${m[2]} and ${m[3]}.`
    : null;
}

const clean = (s: string | undefined) => (s?.trim() ? s.trim() : undefined);

export function useItems(filters: ItemFilters) {
  const query = {
    q: clean(filters.q),
    status: clean(filters.status) as LibraryItemIn["status"] | undefined,
    collection_id: clean(filters.collection_id),
    series: clean(filters.series),
    kind: clean(filters.kind) as NewKind | undefined,
  };
  return useQuery({
    queryKey: ["library", "items", query],
    networkMode: "always", // offline: answer from the copy
    ...askAgain,
    queryFn: (): Promise<{ items: LocalItem[] } & FromCopy> =>
      orOffline(
        async (signal) => {
          const { items } = unwrap(
            await api().GET("/api/library/items", {
              params: { query },
              signal,
            }),
          );
          const all = await withUnsent(ITEMS, items);
          return { items: all.filter((i) => !i.unsent || matches(i, query)) };
        },
        () => listOffline(query),
      ),
  });
}

// The current version of an item, starting from `known` (a row of a list).
export function useItem(known: LibraryItemOut): LibraryItemOut {
  const { id } = known;
  const { data } = useQuery({
    queryKey: ["library", "item", id],
    queryFn: () => readRow(ITEMS, id),
  });
  // A row cached from an earlier visit may be older than the list's.
  return data && !isNewer(known.updated_at, data.updated_at) ? data : known;
}

export function useCollections() {
  return useQuery({
    queryKey: ["library", "collections"],
    queryFn: async (): Promise<LibraryCollectionOut[]> =>
      unwrap(await api().GET("/api/library/collections")).collections,
  });
}

// Not awaited by the saves: a slow refetch must not keep them pending.
function refetchItems(qc: QueryClient) {
  for (const key of ["items", "item", "check-owned"])
    void qc.invalidateQueries({ queryKey: ["library", key] });
}

// Saves a new book, or queues it when the server can't be reached.
export function useSaveItem() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: queue now, don't wait for a connection
    mutationFn: (save: { id: string; body: LibraryItemIn; label: string }) =>
      sendOrQueue({ ...queueKey(save.id), ...save }, () =>
        ITEMS.put(save.id, save.body, waitForServer(FALLBACK_MS)),
      ),
    onSuccess: (result) => {
      refetchItems(qc);
      if ("sent" in result) refreshCopy(pullItems);
    },
  });
}

// Edits or deletes an existing book; editRow says what becomes of it.
export function useEditItem(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: (changes: (fresh: LibraryItemOut) => Partial<LibraryItemIn>) =>
      editRow(ITEMS, id, changes),
    onSuccess: ({ row, outcome }) => {
      qc.setQueryData(["library", "item", id], row);
      refetchItems(qc);
      if (outcome !== "queued") refreshCopy(pullItems);
    },
  });
}

// Splits one copy off a row of several: the row keeps the rest, and a new row holds the copy,
// with every other field the same. Like any edit of a row the server has, it needs a connection.
export function useSplitItem(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => {
      const now = new Date().toISOString();
      let copy: ReturnType<typeof splitOff>["copy"] | undefined;
      const edited = await editRow(ITEMS, id, (fresh) => {
        if ((fresh.quantity ?? 1) < 2) throw new Error("Nothing to split off");
        const split = splitOff(fresh, now);
        copy = split.copy;
        return split.rest;
      });
      // Only now that the row has lost the copy does the copy get its own row.
      if (copy && (edited.outcome === "saved" || edited.outcome === "queued"))
        await saveRow(ITEMS, crypto.randomUUID(), copy);
      return edited;
    },
    onSuccess: ({ row, outcome }) => {
      qc.setQueryData(["library", "item", id], row);
      refetchItems(qc);
      if (outcome !== "queued") refreshCopy(pullItems);
    },
  });
}

// The server gives NDL 10 s.
const LOOKUP_TIMEOUT_MS = 12_000;

export function useLookup(isbn: string | null) {
  return useQuery({
    queryKey: ["library", "lookup", isbn],
    enabled: isbn !== null,
    networkMode: "always", // offline: fail now, don't wait silently
    retry: false,
    queryFn: async (): Promise<LookupResult> =>
      unwrap(
        await api().GET("/api/library/lookup", {
          params: { query: { isbn: isbn as string } },
          signal: AbortSignal.timeout(LOOKUP_TIMEOUT_MS),
        }),
      ),
  });
}

export function useCheckOwned(params: CheckOwnedParams | null) {
  return useQuery({
    queryKey: ["library", "check-owned", params],
    enabled: params !== null,
    networkMode: "always", // offline: answer now, from the copy
    ...askAgain,
    retry: false,
    queryFn: (): Promise<CheckOwnedResponse & FromCopy> =>
      orOffline(
        async (signal) =>
          unwrap(
            await api().GET("/api/library/check-owned", {
              params: { query: params ?? {} },
              signal,
            }),
          ),
        async () => ({
          ...(await checkOwnedOffline(params ?? {})),
          lookup_unavailable: params?.isbn !== undefined,
        }),
      ),
  });
}
