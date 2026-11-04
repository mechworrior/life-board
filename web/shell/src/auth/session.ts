import type { Me } from "@lifeboard/api-client";
import {
  queryOptions,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "@/lib/api";
import { usePasskey } from "./passkey";

export const meQueryOptions = queryOptions({
  queryKey: ["auth", "me"],
  retry: false,
  queryFn: async (): Promise<Me | null> => {
    const { data, response } = await api.GET("/api/auth/me");
    if (response.status === 401) return null;
    if (!data) throw new Error(`session check failed (${response.status})`);
    return data;
  },
});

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
    onSuccess: (me) => queryClient.setQueryData(meQueryOptions.queryKey, me),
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
    onSuccess: (me) => queryClient.setQueryData(meQueryOptions.queryKey, me),
  });
}

// Throws on a network error or non-2xx so the caller keeps the session.
export async function logout() {
  const { response } = await api.POST("/api/auth/logout");
  if (!response.ok) throw new Error(`sign-out failed (${response.status})`);
}
