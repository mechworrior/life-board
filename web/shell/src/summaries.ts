import type { Summaries } from "@lifeboard/api-client";
import {
  type QueryClient,
  type QueryKey,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useSignedIn } from "@/auth/session";
import { api } from "@/lib/api";
import { remember, remembered } from "@/offline/remembered";

export type SummaryResult = Summaries["results"][string];
// Summaries plus, per plugin, consecutive busy/timeout fetches.
export type SummariesData = Summaries & { busyStreak: Record<string, number> };

const POLL_MS = 5000;
// Re-check this often while showing cached data after a failed refetch.
export const STALE_POLL_MS = 10000;
// Give up on a plugin after this many busy/timeout results in a row.
export const MAX_BUSY_RESULTS = 3;
export const SUMMARIES_KEY = ["summaries"];
// Initial loads keep the client's retry setting. With cached data the stale
// poll repeats anyway, so no retries (they would burst per poll).
export const retryUnlessCached =
  (client: QueryClient, key: QueryKey) => (count: number, err: Error) => {
    if (client.getQueryData(key)) return false;
    const base = client.getDefaultOptions().queries?.retry ?? 3;
    return typeof base === "function"
      ? base(count, err)
      : typeof base === "number"
        ? count < base
        : base;
  };
// Clients whose next fetch restarts the busy count (set by Retry).
const resetPending = new WeakSet<object>();

// busy/timeout mean the plugin is still working: keep polling until it settles.
export const isStillWorking = (r: SummaryResult | undefined) =>
  r?.status === "error" && (r.kind === "busy" || r.kind === "timeout");

// Still working and not yet given up on.
export const isWaiting = (data: SummariesData | undefined, id: string) =>
  isStillWorking(data?.results[id]) &&
  (data?.busyStreak[id] ?? 0) < MAX_BUSY_RESULTS;

export function useSummaries() {
  const client = useQueryClient();
  const signedIn = useSignedIn();
  const query = useQuery<SummariesData>({
    queryKey: SUMMARIES_KEY,
    enabled: signedIn,
    initialData: () => {
      const last = remembered<Summaries>("summaries");
      return last && { ...last, busyStreak: {} };
    },
    initialDataUpdatedAt: 0,
    queryFn: async ({ signal }) => {
      const reset = resetPending.has(client);
      const { data, error } = await api.GET("/api/summaries", { signal });
      if (error || !data) throw new Error("failed to load summaries");
      remember("summaries", data);
      // Only a fetch that completed consumes the reset.
      resetPending.delete(client);
      // Counted per fetch (here, not in render) so StrictMode can't double it.
      const prev = reset
        ? {}
        : (client.getQueryData<SummariesData>(SUMMARIES_KEY)?.busyStreak ?? {});
      const busyStreak: Record<string, number> = {};
      for (const [id, r] of Object.entries(data.results))
        busyStreak[id] = isStillWorking(r) ? (prev[id] ?? 0) + 1 : 0;
      return { ...data, busyStreak };
    },
    retry: retryUnlessCached(client, SUMMARIES_KEY),
    refetchInterval: (q) =>
      q.state.status === "error" && q.state.data !== undefined
        ? STALE_POLL_MS
        : Object.keys(q.state.data?.results ?? {}).some((id) =>
              isWaiting(q.state.data, id),
            )
          ? POLL_MS
          : false,
  });
  // Retry starts counting afresh (without touching the query's status).
  const retry = () => {
    resetPending.add(client);
    return query.refetch();
  };
  // Keep cached summaries on a refetch error: only error with nothing cached.
  const isStale = query.isError && !!query.data;
  return { ...query, isError: query.isError && !query.data, isStale, retry };
}
