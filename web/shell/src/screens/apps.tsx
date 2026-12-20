import { Link } from "@tanstack/react-router";
import { Suspense } from "react";
import { LoadError } from "@/components/offline-notice";
import { PluginErrorBoundary } from "@/components/plugin-error-boundary";
import { Card, CardHeader, CardTitle } from "@/components/ui/card";
import { useIsDesktop } from "@/hooks/use-is-desktop";
import { useOffline } from "@/offline/hooks";
import { usePlugins, useVisiblePlugins } from "@/plugins-context";

export function AppsList() {
  const { plugins, isLoading, isError, refetch } = useVisiblePlugins();
  if (isLoading) return <p className="text-sm">Loading...</p>;
  if (isError)
    return <LoadError message="Could not load apps." onRetry={refetch} />;
  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Apps</h2>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {plugins.map((p) => (
          <li key={p.web.id}>
            <Link to="/apps/$id" params={{ id: p.web.id }} className="block">
              <Card>
                <CardHeader>
                  <p.web.icon className="size-4" />
                  <CardTitle>{p.name}</CardTitle>
                </CardHeader>
                <p className="text-sm text-foreground/60">{p.description}</p>
              </Card>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function AppPage({ id }: { id: string }) {
  const offline = useOffline();
  const isDesktop = useIsDesktop();
  const { plugins, isLoading, isError, refetch } = usePlugins();
  if (isLoading) return <p className="text-sm">Loading...</p>;
  if (isError)
    return <LoadError message="Could not load apps." onRetry={refetch} />;
  const plugin = plugins.find((p) => p.web.id === id);
  if (!plugin) return <p>App not found.</p>;
  const Page =
    !isDesktop && plugin.web.MobilePage
      ? plugin.web.MobilePage
      : plugin.web.Page;
  return (
    <PluginErrorBoundary lazy key={id} message="This app failed to load">
      {offline && !plugin.web.offlineWrites && (
        <p className="text-xs text-foreground/60">
          Changes here need a connection.
        </p>
      )}
      <Suspense fallback={<p className="text-sm">Loading...</p>}>
        <Page />
      </Suspense>
    </PluginErrorBoundary>
  );
}
