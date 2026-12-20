import type {
  CheckOwnedResponse,
  LibraryCollectionOut,
  LibraryItemIn,
  LibraryItemOut,
  LookupResult,
} from "@lifeboard/api-client";
import { createApiClient } from "@lifeboard/api-client";
import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { sameInstant, toInput } from "./lib";

export interface ItemFilters {
  q?: string;
  status?: string;
  collection_id?: string;
  series?: string;
}

export interface CheckOwnedParams {
  isbn?: string;
  title?: string;
  creator?: string;
}

// Created per call so the current global fetch is used.
const api = () => createApiClient(window.location.origin);

export class ApiError extends Error {
  constructor(
    readonly status: number,
    detail: unknown,
  ) {
    super(`Request failed: ${JSON.stringify(detail ?? null)}`);
  }
}

// A 422 from /lookup or /check-owned means the ISBN (or the input) was rejected.
export const isInvalidInput = (e: unknown) =>
  e instanceof ApiError && e.status === 422;

function unwrap<T>(res: { data?: T; error?: unknown; response: Response }): T {
  if (res.data === undefined)
    throw new ApiError(res.response.status, res.error);
  return res.data;
}

const clean = (s: string | undefined) => (s?.trim() ? s.trim() : undefined);

export function useItems(filters: ItemFilters) {
  const query = {
    q: clean(filters.q),
    status: clean(filters.status) as LibraryItemIn["status"] | undefined,
    collection_id: clean(filters.collection_id),
    series: clean(filters.series),
  };
  return useQuery({
    queryKey: ["library", "items", query],
    queryFn: async (): Promise<LibraryItemOut[]> =>
      unwrap(await api().GET("/api/library/items", { params: { query } }))
        .items,
  });
}

// The current row of an item, starting from `known` (a row of a list).
export function useItem(known: LibraryItemOut): LibraryItemOut {
  const { data } = useQuery({
    queryKey: ["library", "item", known.id],
    queryFn: async (): Promise<LibraryItemOut> =>
      unwrap(
        await api().GET("/api/library/items/{item_id}", {
          params: { path: { item_id: known.id } },
        }),
      ),
  });
  // A row cached from an earlier visit may be older than the list's.
  return data && Date.parse(data.updated_at) >= Date.parse(known.updated_at)
    ? data
    : known;
}

export function useCollections() {
  return useQuery({
    queryKey: ["library", "collections"],
    queryFn: async (): Promise<LibraryCollectionOut[]> =>
      unwrap(await api().GET("/api/library/collections")).collections,
  });
}

// A save without an answer fails after this long, so a form never hangs.
const SAVE_TIMEOUT_MS = 20_000;

// Not awaited by the saves: a slow refetch must not keep them pending.
function refetchItems(qc: QueryClient) {
  for (const key of ["items", "item", "check-owned"])
    void qc.invalidateQueries({ queryKey: ["library", key] });
}

async function putItem(id: string, body: LibraryItemIn, signal: AbortSignal) {
  return unwrap(
    await api().PUT("/api/library/items/{item_id}", {
      params: { path: { item_id: id } },
      body,
      signal,
    }),
  );
}

export function useSaveItem() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: fail now, don't wait for a connection
    mutationFn: ({ id, body }: { id: string; body: LibraryItemIn }) =>
      putItem(id, body, AbortSignal.timeout(SAVE_TIMEOUT_MS)),
    onSuccess: () => refetchItems(qc),
  });
}

export interface EditResult {
  item: LibraryItemOut; // the server's row now
  // kept: the server kept a newer change; deleted: nothing was sent
  outcome: "saved" | "kept" | "deleted";
}

// Edits an existing item: re-reads it and applies only `changes`, so another
// device's edits survive and a deleted item stays deleted.
export function useEditItem(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async (
      changes: (fresh: LibraryItemOut) => Partial<LibraryItemIn>,
    ): Promise<EditResult> => {
      const signal = AbortSignal.timeout(SAVE_TIMEOUT_MS);
      const fresh = unwrap(
        await api().GET("/api/library/items/{item_id}", {
          params: { path: { item_id: id } },
          signal,
        }),
      );
      if (fresh.deleted_at) return { item: fresh, outcome: "deleted" };
      const body = toInput(fresh, changes(fresh));
      const item = await putItem(id, body, signal);
      // The server keeps its row when ours is not newer.
      const won = sameInstant(item.updated_at, body.updated_at);
      return { item, outcome: won ? "saved" : "kept" };
    },
    onSuccess: ({ item }) => {
      qc.setQueryData(["library", "item", id], item);
      refetchItems(qc);
    },
  });
}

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
        }),
      ),
  });
}

export function useCheckOwned(params: CheckOwnedParams | null) {
  return useQuery({
    queryKey: ["library", "check-owned", params],
    enabled: params !== null,
    networkMode: "always", // offline: fail now, don't wait silently
    retry: false,
    queryFn: async (): Promise<CheckOwnedResponse> =>
      unwrap(
        await api().GET("/api/library/check-owned", {
          params: { query: params ?? {} },
        }),
      ),
  });
}
