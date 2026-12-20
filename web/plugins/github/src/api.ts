import {
  ApiError,
  createApiClient,
  type GithubOverview,
} from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";

// The server answers from its own copy, so asking often is cheap.
const POLL_MS = 60_000;
const FIRST_POLL_MS = 3_000; // until the server has heard from GitHub once

export function useOverview() {
  return useQuery<GithubOverview>({
    queryKey: ["github", "overview"],
    networkMode: "always", // offline: fail now, don't wait silently
    refetchInterval: (q) =>
      q.state.data?.status === "waiting" ? FIRST_POLL_MS : POLL_MS,
    queryFn: async ({ signal }) => {
      const api = createApiClient(window.location.origin);
      const { data, error, response } = await api.GET("/api/github/overview", {
        signal,
      });
      if (!data) throw new ApiError(response.status, error);
      return data;
    },
  });
}
