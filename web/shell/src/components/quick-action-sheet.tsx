import { Suspense, useCallback, useState } from "react";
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
  const action = target
    ? plugins
        .find((p) => p.web.id === target.pluginId)
        ?.web.quickActions?.find((a) => a.id === target.actionId)
    : undefined;
  const element = action ? (
    <Sheet open onClose={close} title={action.label}>
      <Suspense fallback={<p className="text-sm">Loading...</p>}>
        <action.Sheet />
      </Suspense>
    </Sheet>
  ) : null;
  return { open: setTarget, element };
}
