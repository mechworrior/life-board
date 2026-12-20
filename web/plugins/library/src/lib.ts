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

export function metaText(item: LibraryItemOut, field: string): string {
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

export const BAD_CHECK_DIGIT = "Check the ISBN; the check digit doesn't match.";

function isbnDigits(raw: string): string {
  return raw
    .normalize("NFKC")
    .replace(/[\s\-‐-―−]/g, "")
    .toUpperCase();
}

// True for a 10 or 13 character ISBN shape, whatever its check digit.
export const looksLikeIsbn = (raw: string) =>
  /^(\d{13}|\d{9}[\dX])$/.test(isbnDigits(raw));

function isbn13Check(first12: string): string {
  let total = 0;
  for (let i = 0; i < 12; i++) {
    total += Number(first12[i]) * (i % 2 === 0 ? 1 : 3);
  }
  return String((10 - (total % 10)) % 10);
}

// A valid ISBN-13 for a valid ISBN-10 or ISBN-13 (check digit verified), else
// null; mirrors the server's normalize_isbn.
export function normalizeIsbn(raw: string): string | null {
  const s = isbnDigits(raw);
  if (!looksLikeIsbn(raw)) return null;
  if (s.length === 13) return isbn13Check(s.slice(0, 12)) === s[12] ? s : null;
  let total = 0;
  for (let i = 0; i < 9; i++) total += (10 - i) * Number(s[i]);
  total += s[9] === "X" ? 10 : Number(s[9]);
  if (total % 11 !== 0) return null;
  return `978${s.slice(0, 9)}${isbn13Check(`978${s.slice(0, 9)}`)}`;
}

// The ISBN among scanned EAN-13 values, else null. Japanese books carry a
// second 191/192 code that can pass the checksum, so require 978/979.
export function pickIsbn(values: string[]): string | null {
  for (const v of values) {
    const isbn = normalizeIsbn(v);
    if (isbn && /^97[89]/.test(isbn)) return isbn;
  }
  return null;
}

// One creator per line; a line naming an existing creator keeps its reading
// and role.
export function parseCreators(
  text: string,
  existing: Creator[] = [],
): Creator[] {
  return text
    .split(/\r?\n/)
    .map((n) => n.trim())
    .filter(Boolean)
    .map((name) => existing.find((c) => c.name === name) ?? { name });
}

export const creatorsText = (list: Creator[]) =>
  list.map((c) => c.name).join("\n");

export const lookedUpCreators = (item: LibraryItemOut) =>
  names(item.metadata?.creators);

// updated_at for an edit: now, but always after the item's stored one, so a
// slow device clock can't make the server keep the old row.
export function nextUpdatedAt(previous: string): string {
  return new Date(Math.max(Date.now(), Date.parse(previous) + 1)).toISOString();
}

export const sameInstant = (a: string, b: string) =>
  Date.parse(a) === Date.parse(b);

// How long ago, in the largest whole unit: "3 hours ago".
export function timeAgo(iso: string): string {
  const minutes = Math.floor((Date.now() - Date.parse(iso)) / 60_000);
  const [n, unit] =
    minutes < 60
      ? [minutes, "minute"]
      : minutes < 24 * 60
        ? [Math.floor(minutes / 60), "hour"]
        : [Math.floor(minutes / (24 * 60)), "day"];
  return n < 1 ? "just now" : `${n} ${unit}${n === 1 ? "" : "s"} ago`;
}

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
    updated_at: nextUpdatedAt(item.updated_at),
  };
}
