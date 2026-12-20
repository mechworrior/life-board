import {
  discardQueued,
  type QueueEntry,
  retryQueued,
} from "@lifeboard/api-client";
import { Button } from "@/components/ui/button";
import { useQueue } from "@/offline/hooks";
import { sendNow } from "@/offline/sync";
import { usePlugins } from "@/plugins-context";

function Entry({ entry, app }: { entry: QueueEntry; app: string }) {
  const { seq, label, queuedAt, error } = entry;
  const discard = () => {
    if (window.confirm(`Discard "${label}"? It is only on this device.`))
      void discardQueued(seq);
  };
  return (
    <li className="space-y-2 py-3 text-sm">
      <p className="font-medium break-words">{label}</p>
      <p className="text-xs text-foreground/60">
        {app}, {new Date(queuedAt).toLocaleString()}
      </p>
      {error === undefined ? (
        <p>Waiting to send</p>
      ) : (
        <p className="text-destructive">Not saved: {error}</p>
      )}
      <div className="flex gap-2">
        {error !== undefined && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => void retryQueued(seq)}
          >
            Try again
          </Button>
        )}
        <Button size="sm" variant="outline" onClick={discard}>
          Discard
        </Button>
      </div>
    </li>
  );
}

// Everything on this device that the server does not have.
export function Sync() {
  const queue = useQueue();
  const { plugins } = usePlugins();
  const name = (id: string) => plugins.find((p) => p.web.id === id)?.name ?? id;
  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Sync</h2>
      {queue.length === 0 && (
        <p className="text-sm text-foreground/60">
          Everything is on the server.
        </p>
      )}
      <ul className="divide-y">
        {queue.map((entry) => (
          <Entry key={entry.seq} entry={entry} app={name(entry.plugin)} />
        ))}
      </ul>
      {queue.some((e) => e.error === undefined) && (
        <Button variant="outline" onClick={sendNow}>
          Send now
        </Button>
      )}
    </div>
  );
}
