import type { LibraryItemIn, LibraryItemOut } from "@lifeboard/api-client";

export type Status = LibraryItemIn["status"];
export type Creator = LibraryItemIn["creators"][number];

export const STATUSES: Status[] = [
  "owned",
  "wishlist",
  "lent",
  "gone",
  "preordered",
  "cancelled",
];

export const STATUS_LABEL: Record<string, string> = {
  owned: "Owned",
  wishlist: "Wishlist",
  lent: "Lent",
  gone: "Gone",
  preordered: "On order",
  cancelled: "Cancelled",
};

// Figures and goods never take part in a book question; an older kind is still a book.
export const isBook = (item: { kind: string }) =>
  item.kind !== "figure" && item.kind !== "goods";

export type NewKind = "book" | "figure" | "goods";
export const KINDS: NewKind[] = ["book", "figure", "goods"];
export const KIND_LABEL: Record<string, string> = {
  book: "Book",
  figure: "Figure",
  goods: "Goods",
};

export const VERDICT_LABEL: Record<string, string> = {
  owned: "Already owned",
  different_edition: "You own a different edition",
  lent: "Lent out",
  preordered: "On order",
  wishlist: "On your wishlist",
  maybe: "Maybe: no exact match",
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

export const BAD_JAN_CHECK_DIGIT =
  "Check the JAN; the check digit doesn't match.";

// True for an 8 or 13 digit JAN shape, whatever its check digit.
export const looksLikeJan = (raw: string) =>
  /^(\d{8}|\d{13})$/.test(isbnDigits(raw));

// A valid JAN (EAN-8 or EAN-13) for a typed or scanned one; mirrors the server's normalize_jan.
export function normalizeJan(raw: string): string | null {
  const s = isbnDigits(raw);
  if (!looksLikeJan(raw)) return null;
  let total = 0;
  for (let i = 0; i < s.length - 1; i++)
    total += Number(s[s.length - 2 - i]) * (i % 2 === 0 ? 3 : 1);
  return String((10 - (total % 10)) % 10) === s.at(-1) ? s : null;
}

export type ScannedCode =
  | { kind: "isbn"; code: string }
  | { kind: "jan"; code: string } // 45 or 49: a Japanese JAN
  | { kind: "other"; code: string }; // a valid EAN-13 of some other prefix

// What a scan found, best first: an ISBN (978/979), then a JAN (45/49), then any valid EAN-13.
export function classifyCodes(values: string[]): ScannedCode | null {
  const isbn = pickIsbn(values);
  if (isbn) return { kind: "isbn", code: isbn };
  const valid = values
    .map((v) => (/^\d{13}$/.test(v.trim()) ? normalizeJan(v) : null))
    .filter((v): v is string => v !== null);
  const jan = valid.find((v) => /^4[59]/.test(v));
  if (jan) return { kind: "jan", code: jan };
  return valid[0] ? { kind: "other", code: valid[0] } : null;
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

/** Splitting one copy off a row of several (docs/plugins/ani-colle.md, section 2): the row that
 * stays, and the new row of one copy. The price is divided in whole yen; the copy gets the
 * share, the row that stays the remainder, so the total stays exact. */
export function splitOff(item: LibraryItemOut, now: string) {
  const quantity = item.quantity ?? 1; // a row copied before the column existed
  const share =
    item.price_paid === null ? null : Math.floor(item.price_paid / quantity);
  return {
    rest: {
      quantity: quantity - 1,
      price_paid: share === null ? null : (item.price_paid ?? 0) - share,
    },
    copy: { ...toInput(item), quantity: 1, price_paid: share, created_at: now },
  };
}

export const orNull = (s: string): string | null =>
  s.trim() === "" ? null : s.trim();

// An item's own fields, as its PUT body takes them (never id or metadata).
export function toInput(
  item: LibraryItemOut,
): Omit<LibraryItemIn, "updated_at"> {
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
    franchise: item.franchise,
    jan: item.jan,
    quantity: item.quantity ?? 1, // a row copied before the column existed
    price_paid: item.price_paid,
    shop: item.shop,
    release: item.release,
    attrs: item.attrs,
    location: item.location,
    lent_to: item.lent_to,
    notes: item.notes,
    acquired_at: item.acquired_at,
    collection_ids: item.collection_ids,
    created_at: item.created_at,
    deleted_at: item.deleted_at,
  };
}
