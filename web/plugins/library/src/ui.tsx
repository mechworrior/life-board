import type { LibraryItemOut } from "@lifeboard/api-client";
import { useEffect, useState } from "react";
import { display, STATUS_LABEL } from "./lib";

export const inputCls =
  "w-full rounded-md border bg-background px-3 py-2 text-sm";
export const primaryBtn =
  "rounded-md bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50";
export const secondaryBtn =
  "rounded-md border px-4 py-2 text-sm disabled:opacity-50";

export function StatusChip({ status }: { status: string }) {
  return (
    <span className="inline-flex rounded-full border px-2 py-0.5 text-xs">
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
