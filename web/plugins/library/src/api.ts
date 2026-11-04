import type {
  CheckOwnedResponse,
  LibraryCollectionOut,
  LibraryItemIn,
  LibraryItemOut,
  LookupResult,
} from "@lifeboard/api-client";
import { createApiClient } from "@lifeboard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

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

export function useItem(id: string | null) {
  return useQuery({
    queryKey: ["library", "item", id],
    enabled: id !== null,
    queryFn: async (): Promise<LibraryItemOut> =>
      unwrap(
        await api().GET("/api/library/items/{item_id}", {
          params: { path: { item_id: id as string } },
        }),
      ),
  });
}

export function useCollections() {
  return useQuery({
    queryKey: ["library", "collections"],
    queryFn: async (): Promise<LibraryCollectionOut[]> =>
      unwrap(await api().GET("/api/library/collections")).collections,
  });
}

export function useSaveItem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      id,
      body,
    }: {
      id: string;
      body: LibraryItemIn;
    }): Promise<LibraryItemOut> =>
      unwrap(
        await api().PUT("/api/library/items/{item_id}", {
          params: { path: { item_id: id } },
          body,
        }),
      ),
    onSuccess: () =>
      Promise.all(
        ["items", "item", "check-owned"].map((key) =>
          qc.invalidateQueries({ queryKey: ["library", key] }),
        ),
      ),
  });
}

export function useLookup(isbn: string | null) {
  return useQuery({
    queryKey: ["library", "lookup", isbn],
    enabled: isbn !== null,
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
    retry: false,
    queryFn: async (): Promise<CheckOwnedResponse> =>
      unwrap(
        await api().GET("/api/library/check-owned", {
          params: { query: params ?? {} },
        }),
      ),
  });
}
