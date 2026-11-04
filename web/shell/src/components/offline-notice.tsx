import { Button } from "@/components/ui/button";

export function OfflineNotice({ what }: { what: string }) {
  return (
    <p role="status" className="text-xs text-foreground/60">
      Offline &mdash; showing last known {what}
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
