import type { PluginInfo } from "@lifeboard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
} from "react";
import { useSignedIn } from "@/auth/session";
import { useIsDesktop } from "@/hooks/use-is-desktop";
import { api } from "@/lib/api";
import { remember, remembered } from "./offline/remembered";
import type { WebPlugin } from "./plugin";
import { plugins as registry } from "./registry";
import { retryUnlessCached, STALE_POLL_MS } from "./summaries";

export interface ResolvedPlugin {
  web: WebPlugin;
  name: string;
  description: string;
}

interface PluginsState {
  plugins: ResolvedPlugin[];
  isLoading: boolean;
  // Error with nothing cached: the page cannot render.
  isError: boolean;
  // Refetch failed but cached data is still shown.
  isStale: boolean;
  refetch: () => void;
}

const PluginsContext = createContext<PluginsState>({
  plugins: [],
  isLoading: true,
  isError: false,
  isStale: false,
  refetch: () => {},
});

// Web registry joined once with GET /api/plugins by id. Unmatched entries are
// skipped and duplicate web ids keep the first; each problem warns once.
export function PluginsProvider({
  plugins: web = registry,
  children,
}: {
  plugins?: WebPlugin[];
  children: ReactNode;
}) {
  const client = useQueryClient();
  const signedIn = useSignedIn();
  const query = useQuery({
    queryKey: ["plugins"],
    // Anonymous requests only 401; wait for the session.
    enabled: signedIn,
    // Last known, until the server answers; opening offline it is all there is.
    initialData: () => remembered<PluginInfo[]>("plugins"),
    initialDataUpdatedAt: 0,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/plugins", { signal });
      if (error || !data) throw new Error("failed to load plugins");
      remember("plugins", data);
      return data;
    },
    retry: retryUnlessCached(client, ["plugins"]),
    // Keep checking while showing cached apps after a failed refetch.
    refetchInterval: (q) =>
      q.state.status === "error" && q.state.data !== undefined
        ? STALE_POLL_MS
        : false,
  });
  const server = query.data;
  const { plugins, warnings } = useMemo(() => {
    const resolved: ResolvedPlugin[] = [];
    const warnings: string[] = [];
    if (!server) return { plugins: resolved, warnings };
    const seen = new Set<string>();
    for (const p of web) {
      if (seen.has(p.id)) {
        warnings.push(`Duplicate web plugin "${p.id}"; keeping the first`);
        continue;
      }
      seen.add(p.id);
      const s = server.find((x) => x.id === p.id);
      if (!s) {
        warnings.push(`Web plugin "${p.id}" has no server plugin; skipping`);
        continue;
      }
      resolved.push({ web: p, name: s.name, description: s.description });
    }
    for (const s of server) {
      if (!seen.has(s.id)) {
        warnings.push(`Server plugin "${s.id}" has no web plugin; skipping`);
      }
    }
    return { plugins: resolved, warnings };
  }, [web, server]);
  useEffect(() => {
    for (const w of warnings) console.warn(w);
  }, [warnings]);
  const { refetch } = query;
  const isError = query.isError && !server;
  const isStale = query.isError && !!server;
  const value = useMemo(
    () => ({
      plugins,
      isLoading: query.isPending,
      isError,
      isStale,
      refetch: () => void refetch(),
    }),
    [plugins, query.isPending, isError, isStale, refetch],
  );
  return (
    <PluginsContext.Provider value={value}>{children}</PluginsContext.Provider>
  );
}

export function usePlugins() {
  return useContext(PluginsContext);
}

// Plugins visible on the current surface (phone vs desktop).
export function useVisiblePlugins() {
  const isDesktop = useIsDesktop();
  const { plugins, ...rest } = usePlugins();
  const visible = useMemo(
    () =>
      plugins.filter(
        (p) =>
          p.web.surface === "both" ||
          p.web.surface === (isDesktop ? "desktop" : "mobile"),
      ),
    [plugins, isDesktop],
  );
  return { plugins: visible, ...rest };
}
