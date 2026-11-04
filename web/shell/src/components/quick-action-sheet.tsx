import { Suspense, useCallback, useState } from "react";
import { PluginErrorBoundary } from "@/components/plugin-error-boundary";
import { Sheet } from "@/components/ui/sheet";
import type { ResolvedPlugin } from "@/plugins-context";

export interface QuickActionTarget {
  pluginId: string;
  actionId: string;
}

// State + element for opening a plugin quick action's Sheet.
export function useQuickActionSheet(plugins: ResolvedPlugin[]) {
  const [target, setTarget] = useState<QuickActionTarget | null>(null);
  const close = useCallback(() => setTarget(null), []);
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
