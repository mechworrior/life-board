import type { Me } from "@lifeboard/api-client";
import {
  type QueryClient,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "@/lib/api";
import { usePasskey } from "./passkey";

export const meQueryOptions = queryOptions({
  queryKey: ["auth", "me"],
  // Explicit: fetchQuery (the route guard) would default to no retries.
  // A 401 resolves to null, so only real failures (5xx, network) retry.
  retry: 3,
  queryFn: async (): Promise<Me | null> => {
    const { data, response } = await api.GET("/api/auth/me");
    if (response.status === 401) return null;
    if (!data) throw new Error(`session check failed (${response.status})`);
    return data;
  },
});

// Signed in per the cached session. Never fetches: the route guards do.
export function useSignedIn() {
  return !!useQuery({ ...meQueryOptions, enabled: false }).data;
}

// A new session: data from before sign-in (or its failures) is stale.
function signedIn(queryClient: QueryClient, me: Me) {
  queryClient.setQueryData(meQueryOptions.queryKey, me);
  for (const queryKey of [["plugins"], ["summaries"]])
    void queryClient.invalidateQueries({ queryKey });
}

// Server errors are { detail: string } (e.g. the 503 "not available yet").
function failure(error: unknown, fallback: string) {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return new Error(typeof detail === "string" ? detail : fallback);
}

export function useLogin() {
  const passkey = usePasskey();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const begin = await api.POST("/api/auth/login/begin");
      if (!begin.data) throw failure(begin.error, "Sign-in failed");
      const credential = await passkey.authenticate(begin.data.options);
      const finish = await api.POST("/api/auth/login/finish", {
        body: { flowId: begin.data.flowId, credential },
      });
      if (!finish.data) throw failure(finish.error, "Sign-in failed");
      return finish.data;
    },
    // ensureQueryData in the route guard ignores staleness, so set, not invalidate.
    onSuccess: (me) => signedIn(queryClient, me),
  });
}

export function useRegister() {
  const passkey = usePasskey();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (setupToken: string) => {
      const begin = await api.POST("/api/auth/register/begin", {
        body: { setupToken },
      });
      if (!begin.data) throw failure(begin.error, "Setup failed");
      const credential = await passkey.register(begin.data.options);
      const finish = await api.POST("/api/auth/register/finish", {
        body: { flowId: begin.data.flowId, setupToken, credential },
      });
      if (!finish.data) throw failure(finish.error, "Setup failed");
      return finish.data;
    },
    // ensureQueryData in the route guard ignores staleness, so set, not invalidate.
    onSuccess: (me) => signedIn(queryClient, me),
  });
}

// Throws on a network error or non-2xx so the caller keeps the session.
export async function logout() {
  const { response } = await api.POST("/api/auth/logout");
  if (!response.ok) throw new Error(`sign-out failed (${response.status})`);
}
