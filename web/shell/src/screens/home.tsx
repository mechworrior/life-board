import { Link } from "@tanstack/react-router";
import { LoaderCircle, TriangleAlert } from "lucide-react";
import { useEffect, useMemo } from "react";
import { LoadError, OfflineNotice } from "@/components/offline-notice";
import {
  ErrorState,
  PluginErrorBoundary,
} from "@/components/plugin-error-boundary";
import { useQuickActionSheet } from "@/components/quick-action-sheet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useIsDesktop } from "@/hooks/use-is-desktop";
import { useOffline } from "@/offline/hooks";
import { type ResolvedPlugin, useVisiblePlugins } from "@/plugins-context";
import { isWaiting, useSummaries } from "@/summaries";

function useSummaryFor(id: string) {
  const { data, isPending, isError, retry } = useSummaries();
  const result = data?.results[id];
  return { result, waiting: isWaiting(data, id), isPending, isError, retry };
}

function StillWorking() {
  return (
    <p
      role="status"
      className="flex items-center gap-2 text-sm text-foreground/60"
    >
      <LoaderCircle className="size-4 animate-spin" />
      Still working...
    </p>
  );
}

function RetryButton({ onRetry }: { onRetry: () => void }) {
  // relative z-10 keeps it clickable above the stretched link.
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      className="relative z-10"
      onClick={onRetry}
    >
      Retry
    </Button>
  );
}

function TileBody({ plugin }: { plugin: ResolvedPlugin }) {
  const { result, waiting, isPending, isError, retry } = useSummaryFor(
    plugin.web.id,
  );
  if (isPending)
    return <p className="text-sm text-foreground/60">Loading...</p>;
  if (waiting)
    return (
      <div className="flex flex-wrap items-center gap-2">
        <StillWorking />
        <RetryButton onRetry={() => void retry()} />
      </div>
    );
  if (isError || !result || result.status === "error")
    return (
      <ErrorState>
        <RetryButton onRetry={() => void retry()} />
      </ErrorState>
    );
  return (
    <PluginErrorBoundary message="This tile failed to render">
      <plugin.web.Tile summary={result.summary} />
    </PluginErrorBoundary>
  );
}

function PhoneHome({ plugins }: { plugins: ResolvedPlugin[] }) {
  const sheet = useQuickActionSheet(plugins);
  const { isStale, retry } = useSummaries();
  const offline = useOffline();
  const actions = plugins.flatMap((p) =>
    (p.web.quickActions ?? []).map((a) => ({
      pluginId: p.web.id,
      pluginName: p.name,
      action: a,
    })),
  );
  return (
    <div className="space-y-6">
      {isStale && (
        <OfflineNotice what="summaries" onRetry={() => void retry()} />
      )}
      {actions.length > 0 && (
        <section
          aria-label="Quick actions"
          className="flex gap-2 overflow-x-auto"
        >
          {actions.map(({ pluginId, pluginName, action }) => (
            <Button
              key={`${pluginId}/${action.id}`}
              variant="outline"
              aria-label={`${pluginName}: ${action.label}`}
              disabled={offline && !action.worksOffline}
              onClick={() => sheet.open({ pluginId, actionId: action.id })}
            >
              <action.icon />
              <span className="text-foreground/60">{pluginName} &middot;</span>{" "}
              {action.label}
            </Button>
          ))}
        </section>
      )}
      <section aria-label="Tiles" className="space-y-3">
        {plugins.map((p) => (
          // The header link stretches over the card; Retry sits above it.
          <Card key={p.web.id} className="relative">
            <CardHeader>
              <p.web.icon className="size-4" />
              <Link
                to="/apps/$id"
                params={{ id: p.web.id }}
                className="after:absolute after:inset-0"
              >
                <CardTitle>{p.name}</CardTitle>
              </Link>
            </CardHeader>
            <CardContent>
              <TileBody plugin={p} />
            </CardContent>
          </Card>
        ))}
      </section>
      {sheet.element}
    </div>
  );
}

function LauncherEntry({ plugin }: { plugin: ResolvedPlugin }) {
  const { result, waiting, retry } = useSummaryFor(plugin.web.id);
  const count = result?.status === "ok" ? result.summary.attention.length : 0;
  return (
    // The link stretches over the box; the status row and Retry sit above it.
    <div className="relative flex flex-col items-center gap-2 rounded-xl border p-5 text-sm font-medium shadow-xs transition-colors hover:bg-accent">
      <Link
        to="/apps/$id"
        params={{ id: plugin.web.id }}
        aria-label={
          count > 0
            ? `${plugin.name}, ${count} ${count === 1 ? "item needs" : "items need"} attention`
            : undefined
        }
        className="flex flex-col items-center gap-2 after:absolute after:inset-0"
      >
        <plugin.web.icon className="size-8" />
        {plugin.name}
        {count > 0 && (
          <Badge className="absolute top-2 right-2" aria-hidden="true">
            {count}
          </Badge>
        )}
      </Link>
      {result?.status === "error" && (
        <div className="flex flex-col items-center gap-1 text-xs">
          {waiting ? (
            <span className="flex items-center gap-1 text-foreground/60">
              <LoaderCircle className="size-3 animate-spin" />
              Still working...
            </span>
          ) : (
            <span className="flex items-center gap-1 text-destructive">
              <TriangleAlert className="size-3" />
              Summary unavailable
            </span>
          )}
          <RetryButton onRetry={() => void retry()} />
        </div>
      )}
    </div>
  );
}

function DesktopHome({ plugins }: { plugins: ResolvedPlugin[] }) {
  const sheet = useQuickActionSheet(plugins);
  const { data, isPending, isError, isStale, retry } = useSummaries();
  const offline = useOffline();
  const items = useMemo(
    () =>
      plugins.flatMap((p) => {
        const r = data?.results[p.web.id];
        if (r?.status !== "ok") return [];
        return r.summary.attention.map((item) => ({
          plugin: p,
          item,
          // A quick item whose action this plugin lacks falls back to an open link.
          quick:
            item.action === "quick"
              ? p.web.quickActions?.find((a) => a.id === item.quick_action)
              : undefined,
        }));
      }),
    [plugins, data],
  );
  const unknown = useMemo(
    () => items.filter((i) => i.item.action === "quick" && !i.quick),
    [items],
  );
  useEffect(() => {
    for (const { plugin, item } of unknown) {
      console.warn(
        `Plugin "${plugin.web.id}" attention item "${item.id}" names unknown quick action "${item.quick_action}"`,
      );
    }
  }, [unknown]);
  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <section aria-label="Apps" className="space-y-4">
        <h2 className="text-xl font-semibold">Apps</h2>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] gap-4">
          {plugins.map((p) => (
            <LauncherEntry key={p.web.id} plugin={p} />
          ))}
        </div>
      </section>
      <section aria-label="Attention" className="space-y-4">
        <h2 className="text-xl font-semibold">Needs your attention</h2>
        {isStale && (
          <OfflineNotice what="summaries" onRetry={() => void retry()} />
        )}
        {isPending ? (
          <p className="text-sm text-foreground/60">Loading...</p>
        ) : isError ? (
          <LoadError
            message="Could not load summaries."
            onRetry={() => void retry()}
          />
        ) : items.length === 0 ? (
          <p className="text-sm text-foreground/60">Nothing needs attention.</p>
        ) : (
          <ul className="space-y-2">
            {items.map(({ plugin, item, quick }) => {
              const body = (
                <>
                  <span className="block text-sm font-medium">
                    {item.title}
                  </span>
                  <span className="block text-xs text-foreground/60">
                    {plugin.name}
                  </span>
                  {item.detail && (
                    <span className="block text-xs text-foreground/60">
                      {item.detail}
                    </span>
                  )}
                </>
              );
              const cls =
                "block w-full rounded-lg border p-3 text-left transition-colors hover:bg-accent";
              return (
                <li key={`${plugin.web.id}/${item.id}`}>
                  {quick ? (
                    <button
                      type="button"
                      className={cls}
                      disabled={offline && !quick.worksOffline}
                      onClick={() =>
                        sheet.open({
                          pluginId: plugin.web.id,
                          actionId: item.quick_action as string,
                        })
                      }
                    >
                      {body}
                    </button>
                  ) : item.action === "sync" ? (
                    <Link to="/sync" className={cls}>
                      {body}
                    </Link>
                  ) : (
                    <Link
                      to="/apps/$id"
                      params={{ id: plugin.web.id }}
                      className={cls}
                    >
                      {body}
                    </Link>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
      {sheet.element}
    </div>
  );
}

export function Home() {
  const isDesktop = useIsDesktop();
  const { plugins, isLoading, isError, refetch } = useVisiblePlugins();
  if (isLoading) return <p className="text-sm">Loading...</p>;
  if (isError)
    return <LoadError message="Could not load apps." onRetry={refetch} />;
  return isDesktop ? (
    <DesktopHome plugins={plugins} />
  ) : (
    <PhoneHome plugins={plugins} />
  );
}
