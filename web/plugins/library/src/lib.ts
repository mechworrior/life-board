import type { LibraryItemIn, LibraryItemOut } from "@lifeboard/api-client";

export type Status = LibraryItemIn["status"];
export type Creator = LibraryItemIn["creators"][number];

export const STATUSES: Status[] = ["owned", "wishlist", "lent", "gone"];

export const STATUS_LABEL: Record<string, string> = {
  owned: "Owned",
  wishlist: "Wishlist",
  lent: "Lent",
  gone: "Gone",
};

export const VERDICT_LABEL: Record<string, string> = {
  owned: "Already owned",
  different_edition: "You own a different edition",
  lent: "Lent out",
  wishlist: "On your wishlist",
  not_found: "Not in your library",
};

export type DisplayField =
  | "title"
  | "subtitle"
  | "title_yomi"
  | "series"
  | "series_index"
  | "edition"
  | "creators";

export interface Shown {
  value: string;
  fromLookup: boolean; // true when my field is empty and the value is looked up
}

function names(list: unknown): string[] {
  if (!Array.isArray(list)) return [];
  return list
    .map((c) =>
      typeof c === "string" ? c : (c as { name?: unknown } | null)?.name,
    )
    .filter((n): n is string => typeof n === "string" && n.trim() !== "");
}

function metaText(item: LibraryItemOut, field: string): string {
  const v = item.metadata?.[field];
  return typeof v === "string" || typeof v === "number" ? String(v) : "";
}

// Core display rule: my value when set, otherwise the looked-up value.
export function display(item: LibraryItemOut, field: DisplayField): Shown {
  if (field === "creators") {
    const mine = names(item.creators);
    if (mine.length) return { value: mine.join(", "), fromLookup: false };
    const looked = names(item.metadata?.creators);
    return { value: looked.join(", "), fromLookup: looked.length > 0 };
  }
  const mine = item[field];
  if (mine) return { value: mine, fromLookup: false };
  const looked = metaText(item, field);
  return { value: looked, fromLookup: looked !== "" };
}

// Digits only; accepts ISBN-10 (trailing X) or ISBN-13, else null.
export function normalizeIsbn(raw: string): string | null {
  const s = raw.replace(/[\s-]/g, "").toUpperCase();
  return /^(\d{13}|\d{9}[\dX])$/.test(s) ? s : null;
}

export function parseCreators(text: string): Creator[] {
  return text
    .split(/[,、]/)
    .map((n) => n.trim())
    .filter(Boolean)
    .map((name) => ({ name }));
}

export const creatorsText = (list: Creator[]) =>
  list.map((c) => c.name).join(", ");

export const orNull = (s: string): string | null =>
  s.trim() === "" ? null : s.trim();

// Full PUT body from an item's own fields (never id or metadata).
export function toInput(
  item: LibraryItemOut,
  changes: Partial<LibraryItemIn> = {},
): LibraryItemIn {
  return {
    kind: item.kind,
    status: item.status as Status,
    title: item.title,
    subtitle: item.subtitle,
    title_yomi: item.title_yomi,
    series: item.series,
    series_index: item.series_index,
    edition: item.edition,
    creators: item.creators,
    isbn13: item.isbn13,
    attrs: item.attrs,
    location: item.location,
    lent_to: item.lent_to,
    notes: item.notes,
    acquired_at: item.acquired_at,
    collection_ids: item.collection_ids,
    created_at: item.created_at,
    deleted_at: item.deleted_at,
    ...changes,
    updated_at: new Date().toISOString(),
  };
}
