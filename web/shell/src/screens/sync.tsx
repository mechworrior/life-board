import {
  discardDropsFiles,
  discardQueued,
  filesOfEntry,
  type QueuedFile,
  type QueueEntry,
  removeFile,
  retryQueued,
} from "@lifeboard/api-client";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { useFiles, useQueue } from "@/offline/hooks";
import { sendNow } from "@/offline/sync";
import { usePlugins } from "@/plugins-context";

function Entry({
  entry,
  app,
  photos,
  onGone,
}: {
  entry: QueueEntry;
  app: string;
  photos: number; // waiting photos that go with it
  onGone: () => void;
}) {
  const { seq, label, queuedAt, error, kept } = entry;
  const discard = () => {
    const text =
      photos > 0 && discardDropsFiles(entry)
        ? `Discard "${label}" and its ${photos} ${photos === 1 ? "photo" : "photos"}? They are only on this device.`
        : `Discard "${label}"? It is only on this device.`;
    if (window.confirm(text)) void discardQueued(seq).then(onGone);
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

// A photo (the only kind of file there is) that waits for the server, or that it refused. The
// photo's own item may be gone, so this is the place that always shows it and can remove it.
function Photo({
  file,
  number,
  app,
  onGone,
}: {
  file: QueuedFile;
  number: number;
  app: string;
  onGone: () => void;
}) {
  const [problem, setProblem] = useState("");
  const state = file.error === undefined ? "waiting to send" : "not sent";
  const remove = () => {
    const text =
      file.error === undefined
        ? `Remove this photo of "${file.label}" from this device? It has not been sent yet.`
        : `Remove this photo of "${file.label}" from this device? The server did not take it.`;
    if (!window.confirm(text)) return;
    setProblem("");
    removeFile(file.id).then(onGone, () =>
      setProblem("The photo could not be removed. Try again."),
    );
  };
  return (
    <li className="space-y-2 py-3 text-sm">
      <p className="font-medium break-words">{file.label}</p>
      <p className="text-xs text-foreground/60">
        Photo, {app}, {new Date(file.queuedAt).toLocaleString()}
      </p>
      {file.error === undefined ? (
        <p>Waiting to send</p>
      ) : (
        <p className="text-destructive">Not sent: {file.error}</p>
      )}
      {problem && (
        <p role="alert" className="text-destructive">
          {problem}
        </p>
      )}
      <Button
        size="sm"
        variant="outline"
        aria-label={`Remove photo ${number}: ${file.label}, ${state}`}
        onClick={remove}
      >
        Remove
      </Button>
    </li>
  );
}

// Everything on this device that the server does not have.
export function Sync() {
  const queue = useQueue();
  const files = useFiles();
  const heading = useRef<HTMLHeadingElement>(null);
  const { plugins } = usePlugins();
  const name = (id: string) => plugins.find((p) => p.web.id === id)?.name ?? id;
  return (
    <div className="space-y-4">
      <h2 ref={heading} tabIndex={-1} className="text-xl font-semibold">
        Sync
      </h2>
      {queue.length === 0 && files.length === 0 && (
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
            photos={filesOfEntry(entry, files).length}
            onGone={() => heading.current?.focus()}
          />
        ))}
      </ul>
      {files.length > 0 && (
        <>
          <h3 className="text-sm font-medium">Photos on this device</h3>
          <ul className="divide-y">
            {files.map((file, i) => (
              <Photo
                key={file.id}
                file={file}
                number={i + 1}
                app={name(file.plugin)}
                onGone={() => heading.current?.focus()}
              />
            ))}
          </ul>
        </>
      )}
      {(queue.some((e) => e.error === undefined) ||
        files.some((f) => f.error === undefined)) && (
        <Button variant="outline" onClick={sendNow}>
          Send now
        </Button>
      )}
    </div>
  );
}
