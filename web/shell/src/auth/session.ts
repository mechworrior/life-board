import type { Me } from "@lifeboard/api-client";
import {
  type QueryClient,
  QueryObserver,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "@/lib/api";
import { forgetAll, remember, remembered } from "@/offline/remembered";
import { usePasskey } from "./passkey";

// offline: the server did not answer; this is the session as last seen on this device.
export type Session = Me & { offline?: true };

const ME = "me";
// With a remembered session, how long to wait for the server before opening without it.
const OPEN_OFFLINE_MS = 5_000;

export const meQueryOptions = queryOptions({
  queryKey: ["auth", "me"],
  // Explicit: fetchQuery (the route guard) would default to no retries.
  // A 401 resolves to null, so only real failures (5xx, network) retry.
  retry: 3,
  networkMode: "always", // offline: open with the remembered session, don't wait
  queryFn: () => askSession(OPEN_OFFLINE_MS),
});

// The same question while the app is open offline, where nobody waits for the answer: as patient
// as sending the queue, which a slow server would otherwise never get.
export const recheckSessionOptions = {
  ...meQueryOptions,
  retry: 0,
  staleTime: 0,
  queryFn: () => askSession(20_000),
};

async function askSession(patience: number): Promise<Session | null> {
  const last = remembered<Me>(ME);
  const known =
    last && Date.parse(last.expiresAt) > Date.now() ? last : undefined;
  try {
    const { data, response } = await api.GET("/api/auth/me", {
      signal: known && AbortSignal.timeout(patience),
    });
    if (response.status === 401) {
      forgetAll();
      return null;
    }
    if (!data) throw new Error(`session check failed (${response.status})`);
    remember(ME, data);
    return data;
  } catch (error) {
    if (known) return { ...known, offline: true };
    throw error;
  }
}

// Signed in per the cached session. Never fetches: the route guards do.
export function useSignedIn() {
  return !!useQuery({ ...meQueryOptions, enabled: false }).data;
}

// An observer of me outside React. StrictMode's dev double mount briefly
// removes every React observer, which would cancel the check's retries.
export function watchSession(queryClient: QueryClient) {
  const observer = new QueryObserver(queryClient, {
    ...meQueryOptions,
    enabled: false,
  });
  return observer.subscribe(() => {});
}

function signedIn(queryClient: QueryClient, me: Me) {
  remember(ME, me);
  queryClient.setQueryData(meQueryOptions.queryKey, me);
}

// Logout or a dead session: forget it and drop every other cached query and
// every mutation.
// Not clear(): me must stay the same query so its watchers see the null and
// re-render, which rebuilds the removed queries (disabled until sign-in, and
// fetched fresh then). Watchers of a cleared me keep stale data forever.
export function endSession(queryClient: QueryClient) {
  forgetAll(); // first: a query rebuilt below starts from what is remembered
  queryClient.setQueryData(meQueryOptions.queryKey, null);
  queryClient.removeQueries({
    predicate: (q) => q.queryKey[0] !== meQueryOptions.queryKey[0],
  });
  queryClient.getMutationCache().clear();
}

// Server errors are { detail: string } (e.g. the 503 "not available yet").
// A 422 carries an array of validation errors instead, so it is mapped by
// status: `malformed` for a call that sends the setup token, else the fallback.
function failure(
  error: unknown,
  status: number,
  fallback: string,
  malformed?: string,
) {
  if (status === 422) return new Error(malformed ?? fallback);
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return new Error(typeof detail === "string" ? detail : fallback);
}

const MALFORMED_TOKEN =
  "Setup token is malformed. Copy it again from make issue-setup-token.";

export function useLogin() {
  const passkey = usePasskey();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const begin = await api.POST("/api/auth/login/begin");
      if (!begin.data)
        throw failure(begin.error, begin.response.status, "Sign-in failed");
      const credential = await passkey.authenticate(begin.data.options);
      const finish = await api.POST("/api/auth/login/finish", {
        body: { flowId: begin.data.flowId, credential },
      });
      if (!finish.data)
        throw failure(finish.error, finish.response.status, "Sign-in failed");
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
      if (!begin.data)
        throw failure(
          begin.error,
          begin.response.status,
          "Setup failed",
          MALFORMED_TOKEN,
        );
      const credential = await passkey.register(begin.data.options);
      const finish = await api.POST("/api/auth/register/finish", {
        body: { flowId: begin.data.flowId, setupToken, credential },
      });
      if (!finish.data)
        throw failure(
          finish.error,
          finish.response.status,
          "Setup failed",
          MALFORMED_TOKEN,
        );
      return finish.data;
    },
    // ensureQueryData in the route guard ignores staleness, so set, not invalidate.
    onSuccess: (me) => signedIn(queryClient, me),
  });
}

// Throws unless the server can take a sign-out. It also takes one of a session that is over.
export async function checkSession() {
  const { response } = await api.GET("/api/auth/me", {
    signal: AbortSignal.timeout(OPEN_OFFLINE_MS),
  });
  if (!response.ok && response.status !== 401)
    throw new Error(`session check failed (${response.status})`);
}

// Throws on a network error or non-2xx so the caller keeps the session.
export async function logout() {
  const { response } = await api.POST("/api/auth/logout");
  if (!response.ok) throw new Error(`sign-out failed (${response.status})`);
}
