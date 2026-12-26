import type { LibraryItemOut } from "@lifeboard/api-client";
import { useEffect, useState } from "react";
import { display, STATUS_LABEL, timeAgo } from "./lib";
import type { LocalItem } from "./offline";
import { useFirstPhoto } from "./photo-api";

export const inputCls =
  "w-full rounded-md border bg-background px-3 py-2 text-sm";
export const primaryBtn =
  "rounded-md bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50";
export const secondaryBtn =
  "rounded-md border px-4 py-2 text-sm disabled:opacity-50";

export function UnsentChip({ item }: { item: LocalItem }) {
  if (!item.unsent || item.unsent === "sending") return null;
  return (
    <span className="inline-flex rounded-full border border-amber-500 px-2 py-0.5 text-xs">
      {item.unsent === "waiting" ? "Waiting to send" : "Not saved"}
    </span>
  );
}

// Nothing else renders an open page again, so the age keeps its own clock.
const TICK_MS = 30_000;

function Ago({ iso }: { iso: string }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => tick((n) => n + 1), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return timeAgo(iso);
}

// Where an offline answer comes from, or nothing for the server's.
export function CopyNote({ offline }: { offline?: { copiedAt?: string } }) {
  if (!offline) return null;
  return (
    <p className="text-sm">
      Offline answer from the copy on this device,{" "}
      {offline.copiedAt ? (
        <>
          last updated <Ago iso={offline.copiedAt} />.
        </>
      ) : (
        "which is incomplete."
      )}
    </p>
  );
}

// `prefix` marks a status that is only this row's, not the answer ("This one: Owned").
export function StatusChip({
  status,
  prefix,
}: {
  status: string;
  prefix?: string;
}) {
  return (
    <span className="inline-flex rounded-full border px-2 py-0.5 text-xs">
      {prefix && <span className="mr-1 text-neutral-500">{prefix}</span>}
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

// "Series #volume" text, or an empty string.
export function seriesText(item: LibraryItemOut): string {
  const series = display(item, "series").value;
  const index = display(item, "series_index").value;
  return [series, index && `#${index}`].filter(Boolean).join(" ");
}

export const itemTitle = (item: LibraryItemOut) =>
  display(item, "title").value || "(untitled)";

// NDL thumbnail, falling back to a plain title card.
export function Cover({ item }: { item: LibraryItemOut }) {
  const [failed, setFailed] = useState(false);
  const title = itemTitle(item);
  const photo = useFirstPhoto(item.id);
  if (photo)
    return (
      <img
        className="aspect-[2/3] w-full rounded-md border object-cover"
        src={photo.url}
        alt={title}
        loading="lazy"
      />
    );
  if (!item.isbn13 || failed) {
    return (
      <div className="flex aspect-[2/3] w-full items-center justify-center rounded-md border p-2 text-center text-xs">
        {title}
      </div>
    );
  }
  return (
    <img
      className="aspect-[2/3] w-full rounded-md border object-cover"
      src={`https://ndlsearch.ndl.go.jp/thumbnail/${item.isbn13}.jpg`}
      alt={title}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}

export function useDebounced<T>(value: T, ms = 250): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

export interface DetailHandle {
  // False while a save is running, or when the user keeps the unsaved edits.
  canLeave: () => boolean;
}

// "x2" next to the status when a row holds several identical copies.
export function QuantityChip({ item }: { item: LibraryItemOut }) {
  const quantity = item.quantity ?? 1; // a row copied before the column existed
  if (quantity < 2) return null;
  return (
    <span className="inline-flex rounded-full border px-2 py-0.5 text-xs">
      ×{quantity}
    </span>
  );
}

// The second line of a row: a book's series, a figure's or goods item's franchise, line,
// characters and edition (split copies of one title differ in those).
export function subline(item: LibraryItemOut): string {
  if (item.kind !== "figure" && item.kind !== "goods") return seriesText(item);
  const a = item.attrs as Record<string, unknown>;
  const line = item.kind === "goods" ? a.type : a.line;
  const names = Array.isArray(a.characters)
    ? a.characters.filter((c) => typeof c === "string" && c).join(", ")
    : "";
  return [item.franchise, typeof line === "string" && line, names, item.edition]
    .filter(Boolean)
    .join(" · ");
}

// The third column: a book's creators, a figure's or goods item's maker.
export function makers(item: LibraryItemOut): string {
  if (item.kind !== "figure" && item.kind !== "goods")
    return display(item, "creators").value;
  const maker = (item.attrs as Record<string, unknown>).maker;
  return typeof maker === "string" ? maker : "";
}
