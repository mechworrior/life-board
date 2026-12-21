// The fields of a figure or goods item (docs/plugins/ani-colle.md, section 2): one list that the
// add form, the detail form and the checks read, so a field is named in one place.
import type { LibraryItemIn, LibraryItemOut } from "@lifeboard/api-client";
import { normalizeJan } from "./lib";

export type Collectible = "figure" | "goods";
export type Values = Record<string, string>;

type Base = {
  key: string;
  label: string;
  attr?: boolean; // in `attrs` rather than a column
  hint?: string;
};
export type FieldSpec =
  | (Base & { type: "text" | "textarea" | "date" | "lines" | "bool" })
  | (Base & { type: "int"; min: number; max: number })
  | (Base & { type: "select"; options: readonly string[] });

const text = (
  key: string,
  label: string,
  over: Partial<Base> = {},
): FieldSpec => ({ key, label, type: "text", ...over });
const attr = { attr: true };
const whole = (
  key: string,
  label: string,
  over: Partial<Base> & { min?: number; max?: number } = {},
): FieldSpec => ({
  type: "int",
  min: 0,
  max: 1_000_000_000,
  key,
  label,
  ...over,
});
const date = (key: string, label: string): FieldSpec => ({
  key,
  label,
  type: "date",
  attr: true,
});

export const CONDITIONS = ["new", "opened", "displayed", "damaged"] as const;
export const GOODS_TYPES = [
  "acrylic stand",
  "can badge",
  "keychain",
  "plush",
  "shikishi",
  "clear file",
  "tapestry",
  "blu-ray/dvd",
  "art book",
  "other",
] as const;

const F: Record<string, FieldSpec> = {
  title: text("title", "Title"),
  franchise: text("franchise", "Franchise", { hint: "葬送のフリーレン" }),
  edition: text("edition", "Edition", { hint: "限定版, shop bonus..." }),
  jan: text("jan", "JAN"),
  status: { key: "status", label: "Status", type: "select", options: [] },
  quantity: whole("quantity", "Quantity", { min: 1, max: 9999 }),
  price_paid: whole("price_paid", "Price paid (yen)", {
    hint: "the total for this row, tax included",
  }),
  shop: text("shop", "Shop"),
  release: text("release", "Release", { hint: "2027-03 or 2027-03-15" }),
  acquired_at: { key: "acquired_at", label: "Acquired", type: "date" },
  location: text("location", "Location"),
  lent_to: text("lent_to", "Lent to"),
  notes: { key: "notes", label: "Notes", type: "textarea" },
  maker: text("maker", "Maker", { ...attr }),
  characters: {
    key: "characters",
    label: "Characters",
    type: "lines",
    attr: true,
    hint: "one per line; empty for a box still sealed",
  },
  blind: {
    key: "blind",
    label: "Blind box (a random item)",
    type: "bool",
    attr: true,
  },
  set_of: whole("set_of", "Pieces in the set", {
    ...attr,
    min: 1,
    max: 9999,
    hint: "when the JAN is for the whole set",
  }),
  condition: {
    key: "condition",
    label: "Condition",
    type: "select",
    options: CONDITIONS,
    attr: true,
  },
  event: text("event", "Event", { ...attr, hint: "Comiket, cafe collab" }),
  prize: text("prize", "Prize", { ...attr, hint: "一番くじ A賞" }),
  list_price: whole("list_price", "List price (yen)", { ...attr }),
  line: text("line", "Line", { ...attr, hint: "Nendoroid, POP UP PARADE" }),
  line_number: text("line_number", "Line number", { ...attr }),
  scale: text("scale", "Scale", { ...attr, hint: "1/7" }),
  sculptor: text("sculptor", "Sculptor", { ...attr }),
  size_mm: whole("size_mm", "Height (mm)", { ...attr, max: 1_000_000 }),
  type: {
    key: "type",
    label: "Type",
    type: "select",
    options: GOODS_TYPES,
    attr: true,
  },
  ordered_at: date("ordered_at", "Ordered on"),
  deposit: whole("deposit", "Deposit (yen)", { ...attr }),
  deposit_paid_at: date("deposit_paid_at", "Deposit paid on"),
  payment_due: date("payment_due", "Payment due"),
  paid_at: date("paid_at", "Paid on"),
  release_first: text("release_first", "First release date given", {
    ...attr,
    hint: "2026-12",
  }),
  remind_after: date("remind_after", "Remind me after"),
};

const PREORDER = [
  "ordered_at",
  "deposit",
  "deposit_paid_at",
  "payment_due",
  "paid_at",
  "release_first",
  "remind_after",
];

// What is asked first, in this order; the rarely used fields follow under "More details".
const MAIN = [
  "title",
  "franchise",
  "characters",
  "status",
  "quantity",
  "price_paid",
  "shop",
  "jan",
  "PREORDER",
];
const MORE: Record<Collectible, string[]> = {
  figure: [
    "maker",
    "line",
    "line_number",
    "scale",
    "sculptor",
    "size_mm",
    "edition",
    "blind",
    "set_of",
    "condition",
    "event",
    "prize",
    "list_price",
    "release",
    "acquired_at",
    "location",
    "lent_to",
    "notes",
  ],
  goods: [
    "type",
    "maker",
    "edition",
    "blind",
    "set_of",
    "condition",
    "event",
    "prize",
    "list_price",
    "release",
    "acquired_at",
    "location",
    "lent_to",
    "notes",
  ],
};

/** The fields to show for a kind: the preorder ones only while the status is "preordered".
 * `main` is asked up front, `more` sits under "More details". */
export function fieldGroups(
  kind: Collectible,
  status: string,
  statuses: readonly string[],
  skip: readonly string[] = [],
): { main: FieldSpec[]; more: FieldSpec[] } {
  const build = (keys: string[]) =>
    keys
      .flatMap((k) =>
        k === "PREORDER" ? (status === "preordered" ? PREORDER : []) : [k],
      )
      .filter((k) => !skip.includes(k))
      .map((k) =>
        k === "status" ? { ...F.status, options: statuses } : F[k],
      ) as FieldSpec[];
  return { main: build(MAIN), more: build(MORE[kind]) };
}

/** Every field to show for a kind, main then more. */
export function fieldsFor(
  kind: Collectible,
  status: string,
  statuses: readonly string[],
  skip: readonly string[] = [],
): FieldSpec[] {
  const { main, more } = fieldGroups(kind, status, statuses, skip);
  return [...main, ...more];
}

// Every field a kind can hold, shown or not.
const allFields = (kind: Collectible) =>
  fieldsFor(kind, "preordered", ["owned"]);

const attrsOf = (item: LibraryItemOut) => item.attrs as Record<string, unknown>;

/** What a form shows for an item, as text. */
export function valuesOf(item: LibraryItemOut): Values {
  const out: Values = {};
  for (const f of allFields(item.kind as Collectible)) {
    const raw = f.attr
      ? attrsOf(item)[f.key]
      : (item as unknown as Record<string, unknown>)[f.key];
    out[f.key] = Array.isArray(raw)
      ? raw.join("\n")
      : raw === true
        ? "true"
        : raw === null || raw === undefined || raw === false
          ? ""
          : String(raw);
  }
  return out;
}

export type Parsed = { value: unknown } | { error: string };

/** One field's text as the API takes it; empty is null. */
export function parseField(f: FieldSpec, raw: string): Parsed {
  const trimmed = raw.normalize("NFKC").trim();
  switch (f.type) {
    case "int": {
      if (trimmed === "") return { value: null };
      if (!/^\d+$/.test(trimmed))
        return { error: `${f.label}: a whole number, please.` };
      const n = Number(trimmed);
      return n >= f.min && n <= f.max
        ? { value: n }
        : { error: `${f.label}: between ${f.min} and ${f.max}.` };
    }
    case "lines":
      return {
        value: raw
          .split(/\r?\n/)
          .map((s) => s.trim())
          .filter(Boolean),
      };
    case "bool":
      return { value: raw === "true" ? true : null };
    case "date":
    case "select":
      return { value: trimmed || null };
    default: {
      const own = raw.trim();
      if (
        f.key === "release" &&
        own !== "" &&
        !/^\d{4}-\d{2}(-\d{2})?$/.test(own)
      )
        return { error: "Release: 2027-03 or 2027-03-15, or leave it empty." };
      if (f.key === "jan" && own !== "") {
        const jan = normalizeJan(own);
        return jan
          ? { value: jan }
          : { error: "JAN: 8 or 13 digits with a valid check digit." };
      }
      return { value: own || null };
    }
  }
}

const isEmpty = (v: unknown) =>
  v === null || v === undefined || (Array.isArray(v) && v.length === 0);

type Split =
  | { columns: Record<string, unknown>; attrs: Record<string, unknown> }
  | { error: string };

// The fields at `keys` as columns and attrs. An emptied attr is undefined, to be dropped.
function split(kind: Collectible, values: Values, keys: string[]): Split {
  const columns: Record<string, unknown> = {};
  const attrs: Record<string, unknown> = {};
  for (const f of allFields(kind).filter((x) => keys.includes(x.key))) {
    if (f.key === "status") {
      columns.status = values.status;
      continue;
    }
    const parsed = parseField(f, values[f.key] ?? "");
    if ("error" in parsed) return parsed;
    if (f.attr) attrs[f.key] = isEmpty(parsed.value) ? undefined : parsed.value;
    else columns[f.key] = parsed.value;
  }
  if (columns.quantity === null) columns.quantity = 1;
  return { columns, attrs };
}

/** A new item's body from the form. Preorder keys count only while the status is preordered. */
export function newBody(
  kind: Collectible,
  values: Values,
  now: string,
): { body: LibraryItemIn } | { error: string } {
  if (!values.title?.trim()) return { error: "Enter a title." };
  const keys = fieldsFor(kind, values.status, ["owned"]).map((f) => f.key);
  const parsed = split(kind, values, keys);
  if ("error" in parsed) return parsed;
  const attrs = Object.fromEntries(
    Object.entries(parsed.attrs).filter(([, v]) => v !== undefined),
  );
  return {
    body: {
      creators: [],
      collection_ids: [],
      ...parsed.columns,
      kind,
      status: values.status,
      quantity: (parsed.columns.quantity as number | undefined) ?? 1,
      attrs,
      created_at: now,
      updated_at: now,
    } as unknown as LibraryItemIn,
  };
}

/** The edited fields as the API takes them, with the stored attrs kept for everything else. */
export function changesOf(
  kind: Collectible,
  edits: Values,
  fresh: LibraryItemOut,
): Partial<LibraryItemIn> | { error: string } {
  const parsed = split(kind, edits, Object.keys(edits));
  if ("error" in parsed) return parsed;
  const changes: Record<string, unknown> = { ...parsed.columns };
  const slip = slippedFrom(edits, parsed.columns, fresh);
  if (Object.keys(parsed.attrs).length > 0 || slip) {
    const attrs = { ...attrsOf(fresh) };
    // A slipped release restarts "Did it arrive?": the first date is kept, the snooze is dropped.
    if (slip) {
      if (!attrs.release_first && !("release_first" in edits))
        attrs.release_first = slip;
      if (!("remind_after" in edits)) delete attrs.remind_after;
    }
    for (const [k, v] of Object.entries(parsed.attrs)) {
      if (v === undefined) delete attrs[k];
      else attrs[k] = v;
    }
    changes.attrs = attrs;
  }
  return changes as Partial<LibraryItemIn>;
}

// The release a preorder had, when this edit moves or clears it. Filling in the day of a month
// that was given ("2027-03" to "2027-03-15") is not a slip.
function slippedFrom(
  edits: Values,
  columns: Record<string, unknown>,
  fresh: LibraryItemOut,
): string | null {
  if (!("release" in edits)) return null;
  const was = fresh.release ?? "";
  const now = typeof columns.release === "string" ? columns.release : "";
  if (!was || was === now) return null;
  if (was.length === 7 && now.startsWith(was)) return null;
  return (edits.status ?? fresh.status) === "preordered" ? was : null;
}

/** Days from `day` (YYYY-MM-DD), as YYYY-MM-DD. */
export function addDays(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** Today on this device's clock, as YYYY-MM-DD. */
export function localToday(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

// How long "Still waiting" holds the reminder back (the server only reads the date).
export const SNOOZE_DAYS = 14;

/** The one-tap answers on an item that is on order, or paid for late. */
export type OneTap = "arrived" | "waiting" | "paid";

/** Which one-tap answers apply to a figure or goods item. */
export function oneTapsFor(item: LibraryItemOut): OneTap[] {
  if (item.kind !== "figure" && item.kind !== "goods") return [];
  const a = attrsOf(item);
  const taps: OneTap[] = [];
  if (item.status === "preordered") taps.push("arrived", "waiting");
  const paying = ["preordered", "owned", "lent"].includes(item.status);
  if (paying && a.payment_due && !a.paid_at) taps.push("paid");
  return taps;
}

/** The change one tap makes, from the row as it is now. */
export function oneTapChanges(
  tap: OneTap,
  fresh: LibraryItemOut,
  today: string,
): Partial<LibraryItemIn> {
  const attrs = { ...attrsOf(fresh) };
  switch (tap) {
    case "arrived":
      return { status: "owned", acquired_at: today };
    case "waiting":
      attrs.remind_after = addDays(today, SNOOZE_DAYS);
      return { attrs } as Partial<LibraryItemIn>;
    case "paid":
      attrs.paid_at = today;
      return { attrs } as Partial<LibraryItemIn>;
  }
}

/** The group a figure or goods row sits in: its franchise, or its line (figure) or type (goods). */
export function groupOf(
  item: LibraryItemOut,
  by: "franchise" | "line",
): string {
  if (by === "franchise") return item.franchise?.trim() ?? "";
  const a = attrsOf(item);
  const v = item.kind === "goods" ? a.type : a.line;
  return typeof v === "string" ? v.trim() : "";
}

/** The items in named groups, in the order of the groups' names; the unnamed one last. */
export function groupItems<T extends LibraryItemOut>(
  items: T[],
  by: "franchise" | "line",
): { name: string; items: T[] }[] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const name = groupOf(item, by);
    groups.set(name, [...(groups.get(name) ?? []), item]);
  }
  return [...groups]
    .map(([name, list]) => ({ name, items: list }))
    .sort((a, b) =>
      a.name === b.name
        ? 0
        : a.name === ""
          ? 1
          : b.name === ""
            ? -1
            : a.name.localeCompare(b.name, "ja"),
    );
}
