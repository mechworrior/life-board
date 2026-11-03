import type { Summaries } from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export type SummaryResult = Summaries["results"][string];

export function useSummaries() {
  return useQuery({
    queryKey: ["summaries"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/summaries");
      if (error || !data) throw new Error("failed to load summaries");
      return data;
    },
  });
}
