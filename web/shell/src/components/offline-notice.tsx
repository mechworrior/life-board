import { Button } from "@/components/ui/button";
import { useOffline } from "@/offline/hooks";

export function OfflineNotice({
  what,
  onRetry,
}: {
  what: string;
  onRetry: () => void;
}) {
  if (useOffline()) return null; // the layout's one OfflineBanner says it
  return (
    <div
      role="status"
      className="flex items-center gap-3 text-xs text-foreground/60"
    >
      <span>Offline &mdash; showing last known {what}</span>
      <Button type="button" size="sm" variant="outline" onClick={onRetry}>
        Retry
      </Button>
    </div>
  );
}

export function OfflineBanner() {
  if (!useOffline()) return null;
  return (
    <p role="status" className="text-xs text-foreground/60">
      Offline &mdash; showing what this device last loaded
    </p>
  );
}

export function LoadError({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div role="alert" className="flex items-center gap-3 text-sm">
      <span>{message}</span>
      <Button type="button" size="sm" variant="outline" onClick={onRetry}>
        Retry
      </Button>
    </div>
  );
}
