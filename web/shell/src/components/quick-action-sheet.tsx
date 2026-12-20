import { useQueryClient } from "@tanstack/react-query";
import { Suspense, useCallback, useEffect, useState } from "react";
import { PluginErrorBoundary } from "@/components/plugin-error-boundary";
import { Sheet } from "@/components/ui/sheet";
import type { ResolvedPlugin } from "@/plugins-context";
import { SUMMARIES_KEY } from "@/summaries";

export interface QuickActionTarget {
  pluginId: string;
  actionId: string;
}

// State + element for opening a plugin quick action's Sheet.
export function useQuickActionSheet(plugins: ResolvedPlugin[]) {
  const [target, setTarget] = useState<QuickActionTarget | null>(null);
  const client = useQueryClient();
  // The action may have changed data a tile shows: refetch the summaries.
  const refetch = useCallback(
    () => void client.invalidateQueries({ queryKey: SUMMARIES_KEY }),
    [client],
  );
  const close = useCallback(() => {
    setTarget(null);
    refetch();
  }, [refetch]);
  // And when a plugin's save finishes, which may be after its Sheet closed. A
  // failed one counts too: the server may have saved it and lost the answer.
  useEffect(
    () =>
      client.getMutationCache().subscribe((event) => {
        if (
          event.type === "updated" &&
          (event.action.type === "success" || event.action.type === "error")
        )
          refetch();
      }),
    [client, refetch],
  );
  const plugin = target
    ? plugins.find((p) => p.web.id === target.pluginId)
    : undefined;
  const action = target
    ? plugin?.web.quickActions?.find((a) => a.id === target.actionId)
    : undefined;
  const element =
    plugin && action ? (
      <Sheet open onClose={close} title={`${plugin.name} · ${action.label}`}>
        <PluginErrorBoundary lazy message="This action failed to load">
          <Suspense fallback={<p className="text-sm">Loading...</p>}>
            <action.Sheet />
          </Suspense>
        </PluginErrorBoundary>
      </Sheet>
    ) : null;
  return { open: setTarget, element };
}
