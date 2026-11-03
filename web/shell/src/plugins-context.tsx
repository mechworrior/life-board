import { useQuery } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext, useMemo } from "react";
import { useIsDesktop } from "@/hooks/use-is-desktop";
import { api } from "@/lib/api";
import type { WebPlugin } from "./plugin";
import { plugins as registry } from "./registry";

export interface ResolvedPlugin {
  web: WebPlugin;
  name: string;
  description: string;
}

const WebPluginsContext = createContext<WebPlugin[]>(registry);

export function PluginsProvider({
  plugins = registry,
  children,
}: {
  plugins?: WebPlugin[];
  children: ReactNode;
}) {
  return (
    <WebPluginsContext.Provider value={plugins}>
      {children}
    </WebPluginsContext.Provider>
  );
}

// Web registry joined with GET /api/plugins by id; unmatched entries are skipped.
export function usePlugins() {
  const web = useContext(WebPluginsContext);
  const query = useQuery({
    queryKey: ["plugins"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/plugins");
      if (error || !data) throw new Error("failed to load plugins");
      return data;
    },
  });
  const server = query.data;
  const plugins = useMemo(() => {
    if (!server) return [];
    const webIds = new Set(web.map((p) => p.id));
    for (const s of server) {
      if (!webIds.has(s.id)) {
        console.warn(`Server plugin "${s.id}" has no web plugin; skipping`);
      }
    }
    const resolved: ResolvedPlugin[] = [];
    for (const p of web) {
      const s = server.find((x) => x.id === p.id);
      if (!s) {
        console.warn(`Web plugin "${p.id}" has no server plugin; skipping`);
        continue;
      }
      resolved.push({ web: p, name: s.name, description: s.description });
    }
    return resolved;
  }, [web, server]);
  return { plugins, isLoading: query.isPending, isError: query.isError };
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
