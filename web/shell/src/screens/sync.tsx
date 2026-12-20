import {
  discardQueued,
  type QueueEntry,
  retryQueued,
} from "@lifeboard/api-client";
import { useRef } from "react";
import { Button } from "@/components/ui/button";
import { useQueue } from "@/offline/hooks";
import { sendNow } from "@/offline/sync";
import { usePlugins } from "@/plugins-context";

function Entry({
  entry,
  app,
  onGone,
}: {
  entry: QueueEntry;
  app: string;
  onGone: () => void;
}) {
  const { seq, label, queuedAt, error, kept } = entry;
  const discard = () => {
    if (window.confirm(`Discard "${label}"? It is only on this device.`))
      void discardQueued(seq).then(onGone);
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
        {error !== undefined && !kept && (
          <Button
            size="sm"
            variant="outline"
            aria-label={`Try again: ${label}`}
            onClick={() => void retryQueued(seq)}
          >
            Try again
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          aria-label={`Discard: ${label}`}
          onClick={discard}
        >
          Discard
        </Button>
      </div>
    </li>
  );
}

// Everything on this device that the server does not have.
export function Sync() {
  const queue = useQueue();
  const heading = useRef<HTMLHeadingElement>(null);
  const { plugins } = usePlugins();
  const name = (id: string) => plugins.find((p) => p.web.id === id)?.name ?? id;
  return (
    <div className="space-y-4">
      <h2 ref={heading} tabIndex={-1} className="text-xl font-semibold">
        Sync
      </h2>
      {queue.length === 0 && (
        <p className="text-sm text-foreground/60">
          Everything is on the server.
        </p>
      )}
      <ul className="divide-y">
        {queue.map((entry) => (
          <Entry
            key={entry.seq}
            entry={entry}
            app={name(entry.plugin)}
            onGone={() => heading.current?.focus()}
          />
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
