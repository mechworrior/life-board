import type {
  CheckOwnedResponse,
  LibraryCollectionOut,
  LibraryItemIn,
  LibraryItemOut,
  LookupResult,
} from "@lifeboard/api-client";
import {
  ApiError,
  editRow,
  FALLBACK_MS,
  isNewer,
  isUnreachable,
  readRow,
  sendOrQueue,
  waitForServer,
  withUnsent,
} from "@lifeboard/api-client";
import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, ITEMS, unwrap } from "./items";
import {
  checkOwnedOffline,
  type ItemFilters,
  type LocalItem,
  listOffline,
  matches,
  NoCopyError,
  queueKey,
} from "./offline";

export interface CheckOwnedParams {
  isbn?: string;
  title?: string;
}

// A 422 from /lookup or /check-owned means the ISBN (or the input) was rejected.
export const isInvalidInput = (e: unknown) =>
  e instanceof ApiError && e.status === 422;

const clean = (s: string | undefined) => (s?.trim() ? s.trim() : undefined);

// Set on an answer that came from the copy on this device.
export interface FromCopy {
  offline?: { copiedAt?: string }; // unset copiedAt: the copy is incomplete
}

// The server's answer, or this device's when the server can't be reached.
async function orOffline<T>(
  ask: (signal: AbortSignal) => Promise<T>,
  offline: () => Promise<T>,
): Promise<T> {
  try {
    return await ask(waitForServer(FALLBACK_MS));
  } catch (error) {
    if (!isUnreachable(error)) throw error;
    return offline().catch((e) => {
      throw e instanceof NoCopyError ? e : error;
    });
  }
}

// An offline answer is replaced when the connection is back, or when the server answers again.
const ASK_AGAIN_MS = 20_000;
const askAgain = {
  refetchOnReconnect: true, // not the default with networkMode "always"
  refetchInterval: (query: { state: { data?: FromCopy } }) =>
    query.state.data?.offline ? ASK_AGAIN_MS : (false as const),
};

export function useItems(filters: ItemFilters) {
  const query = {
    q: clean(filters.q),
    status: clean(filters.status) as LibraryItemIn["status"] | undefined,
    collection_id: clean(filters.collection_id),
    series: clean(filters.series),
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
    onSuccess: () => refetchItems(qc),
  });
}

// Edits or deletes an existing book; editRow says what becomes of it.
export function useEditItem(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: (changes: (fresh: LibraryItemOut) => Partial<LibraryItemIn>) =>
      editRow(ITEMS, id, changes),
    onSuccess: ({ row }) => {
      qc.setQueryData(["library", "item", id], row);
      refetchItems(qc);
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
