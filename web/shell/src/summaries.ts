import type { Summaries } from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export type SummaryResult = Summaries["results"][string];

const POLL_MS = 5000;

// busy/timeout mean the plugin is still working: keep polling until it settles.
export const isStillWorking = (r: SummaryResult | undefined) =>
  r?.status === "error" && (r.kind === "busy" || r.kind === "timeout");

export function useSummaries() {
  return useQuery({
    queryKey: ["summaries"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/summaries");
      if (error || !data) throw new Error("failed to load summaries");
      return data;
    },
    refetchInterval: (query) =>
      Object.values(query.state.data?.results ?? {}).some(isStillWorking)
        ? POLL_MS
        : false,
  });
}
