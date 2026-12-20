import type {
  CheckOwnedResponse,
  LibraryCollectionOut,
  LibraryItemIn,
  LibraryItemOut,
  LookupResult,
} from "@lifeboard/api-client";
import {
  ApiError,
  createApiClient,
  discardQueued,
  editQueued,
  findQueued,
  isNewer,
  isUnreachable,
  keepQueued,
  sendOrQueue,
  waitForServer,
} from "@lifeboard/api-client";
import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { sameInstant, toInput } from "./lib";
import {
  bodyOf,
  checkOwnedOffline,
  fromBody,
  type ItemFilters,
  isAhead,
  type LocalItem,
  listOffline,
  matches,
  NoCopyError,
  queueKey,
  withUnsent,
} from "./offline";
import { itemTitle } from "./ui";

export interface CheckOwnedParams {
  isbn?: string;
  title?: string;
}

// Created per call so the current global fetch is used.
const api = () => createApiClient(window.location.origin);

// A 422 from /lookup or /check-owned means the ISBN (or the input) was rejected.
export const isInvalidInput = (e: unknown) =>
  e instanceof ApiError && e.status === 422;

function unwrap<T>(res: { data?: T; error?: unknown; response: Response }): T {
  if (res.data === undefined)
    throw new ApiError(res.response.status, res.error);
  return res.data;
}

const clean = (s: string | undefined) => (s?.trim() ? s.trim() : undefined);

// Set on an answer that came from the copy on this device.
export interface FromCopy {
  offline?: { copiedAt?: string }; // unset copiedAt: the copy is incomplete
}

// How long to wait for the server before answering from this device, or queueing a save. The
// server itself may wait 4 s for NDL before it answers check-owned.
const FALLBACK_MS = 8_000;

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
          const all = await withUnsent(items);
          return { items: all.filter((i) => !i.unsent || matches(i, query)) };
        },
        () => listOffline(query),
      ),
  });
}

const getItem = async (id: string, signal?: AbortSignal) =>
  unwrap(
    await api().GET("/api/library/items/{item_id}", {
      params: { path: { item_id: id } },
      signal,
    }),
  );

// The server's row, or undefined when it has none or can't be asked.
const getItemIfAny = (id: string) =>
  getItem(id, waitForServer(FALLBACK_MS)).catch((error) => {
    if (isUnreachable(error) || (error as ApiError).status === 404)
      return undefined;
    throw error;
  });

const findWaiting = (id: string) =>
  findQueued(queueKey(id)).catch(() => undefined);

// The current version of an item, starting from `known` (a row of a list).
export function useItem(known: LibraryItemOut): LibraryItemOut {
  const { id } = known;
  const { data } = useQuery({
    queryKey: ["library", "item", id],
    queryFn: async (): Promise<LibraryItemOut> => {
      const entry = await findWaiting(id);
      if (!entry) return getItem(id);
      const row = await getItemIfAny(id);
      if (isAhead(entry, row)) return fromBody(id, bodyOf(entry), row);
      return row ?? getItem(id);
    },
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

// An edit without an answer fails after this long, so a form never hangs.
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

// Saves a new book, or queues it when the server can't be reached.
export function useSaveItem() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: queue now, don't wait for a connection
    mutationFn: (save: { id: string; body: LibraryItemIn; label: string }) =>
      sendOrQueue({ ...queueKey(save.id), ...save }, () =>
        putItem(save.id, save.body, waitForServer(FALLBACK_MS)),
      ),
    onSuccess: () => refetchItems(qc),
  });
}

export interface EditResult {
  item: LibraryItemOut; // the server's row now
  // kept: the server kept a newer change; deleted: nothing was sent;
  // queued: the item had not been sent yet, and now waits in its new version
  outcome: "saved" | "kept" | "deleted" | "queued";
}

// Edits the version that waits in the queue, if it still does.
async function editWaiting(
  id: string,
  changes: (fresh: LibraryItemOut) => Partial<LibraryItemIn>,
  row?: LibraryItemOut,
): Promise<EditResult | undefined> {
  let edited: EditResult | undefined;
  await editQueued(queueKey(id), (entry, updated_at) => {
    const waiting = fromBody(id, bodyOf(entry), row);
    if (waiting.deleted_at) {
      edited = { item: waiting, outcome: "deleted" };
      return undefined;
    }
    const body = { ...toInput(waiting, changes(waiting)), updated_at };
    const item = fromBody(id, body, row);
    edited = { item, outcome: "queued" };
    const label = item.title ? itemTitle(item) : entry.label;
    return { ...queueKey(id), body, label };
  });
  return edited;
}

// Edits an existing item: re-reads it and applies only `changes`, so another
// device's edits survive and a deleted item stays deleted. That read is why an
// item the server has cannot be edited offline: a full PUT from an old copy
// would undo what other devices changed since. An item that waits here in a
// version the server does not have is edited in the queue instead.
export function useEditItem(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async (
      changes: (fresh: LibraryItemOut) => Partial<LibraryItemIn>,
    ): Promise<EditResult> => {
      const entry = await findWaiting(id);
      // One that lost to a newer row is no base for an edit.
      if (entry && !entry.kept) {
        const row = await getItemIfAny(id);
        const edited =
          isAhead(entry, row) && (await editWaiting(id, changes, row));
        if (edited) return edited;
      }
      const signal = AbortSignal.timeout(SAVE_TIMEOUT_MS);
      const fresh = await getItem(id, signal);
      if (fresh.deleted_at) return { item: fresh, outcome: "deleted" };
      const body = toInput(fresh, changes(fresh));
      const item = await putItem(id, body, signal);
      // The server keeps its row when ours is not newer.
      const won = sameInstant(item.updated_at, body.updated_at);
      // What waited is now older than the server's row. It may go unseen only if the server has
      // had it: as the first version, which is where its row comes from, or as the row re-read
      // above. Otherwise it has lost, and the Sync screen says so.
      if (won && entry) {
        const { seq, edited, body: waited } = entry;
        const had = !edited || !isNewer(fresh.updated_at, waited.updated_at);
        await (had ? discardQueued(seq) : keepQueued(seq)).catch(() => {});
      }
      return { item, outcome: won ? "saved" : "kept" };
    },
    onSuccess: ({ item }) => {
      qc.setQueryData(["library", "item", id], item);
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
