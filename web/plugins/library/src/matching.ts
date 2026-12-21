// "Do I own this?" over the offline copy: the server's check_owned (matching.py) for the two
// questions the sheets ask, an ISBN or a title. It does what matching.py does, function by
// function; the reasons behind each rule are written there. Both are run against one fixture,
// api/tests/library/fixtures/check_owned.json: change the Python first, then this.
//
// Left out: an ISBN's own title, series and volume come from the server's NDL lookup, so an
// ISBN finds only copies with that ISBN, never "a different edition". Digits are 0-9 only.
import type { LibraryItemOut } from "@lifeboard/api-client";
import { display, metaText, normalizeIsbn } from "./lib";

// ---- normalize.py ----

// Python's casefold(), for the letters a title is likely to hold.
const fold = (s: string) =>
  s.normalize("NFKC").toLowerCase().replaceAll("ß", "ss").replaceAll("ς", "σ");

export const normalizeText = (s: string) => fold(s).replace(/[\s・·‧]/g, "");

const normalizeYomi = (s: string) =>
  normalizeText(s)
    .replace(/[,、/]/g, "")
    .replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0x60));

const MAX_VOLUME = 999;

export function parseVolume(s: string): number | null {
  const m =
    /^(?:\(\s*第?(\d{1,4})巻?\s*\)|第?(\d{1,4})巻?)$/.exec(
      s.normalize("NFKC").trim(),
    ) ?? [];
  const n = Number(m[1] ?? m[2] ?? Number.NaN);
  return n <= MAX_VOLUME ? n : null;
}

// ---- matching.py ----

const AFTER_VOLUME = String.raw`(?=$|[ (\[「『【]|:(?!\d))`;
const TITLE_VOLUME = new RegExp(
  String.raw`(?: ?\( ?第?(\d{1,4})巻? ?\)` +
    String.raw`| ?第 ?(\d{1,4}) ?巻?` +
    String.raw`| ?(?<!\d)(\d{1,4}) ?巻` +
    String.raw`| ?(?:(?<![a-z])vol(?:ume)?\.? ?|#)(\d{1,4}) ?巻?` +
    String.raw`| (\d{1,4})` +
    String.raw`|(?<glued>(?<![\da-z .])\d{1,4}))` +
    AFTER_VOLUME,
  "g",
);
const WORD_VOLUME = new RegExp(
  String.raw`(?: ?\( ?([上中下])巻? ?\)| ([上中下])巻?| ?([上中下])巻| ?(?<![a-z])(book ?\d{1,4}))` +
    AFTER_VOLUME,
  "g",
);
const EDITION_NOTE = new RegExp(
  String.raw` ?(?:[(\[【](?![上中下] )[^()\[\]【】\d巻]*` +
    String.raw`(?:コミックス?|comics|(?<!漫画)(?<!コミック)文庫|新書|ノベルス|ブックス)(?: ?digital)?[)\]】]` +
    String.raw`|[(\[【]?(?:(?:初回|数量|期間)?限定|特装|通常|特別)版[)\]】]?)$`,
);

// A volume: its number, or the normalized index when it isn't only a number ("上").
type Volume = number | string;

function toVolume(raw: string): Volume | null {
  const text = fold(raw).trim();
  const number = parseVolume(text.replace(/^(?:vol(?:ume)?\.?|#)\s*/, ""));
  if (number !== null) return number;
  return normalizeText(text.replace(/^\(?([上中下])巻?\)?$/, "$1")) || null;
}

const clean = (title: string) => fold(title).trim().replace(/\s+/g, " ");

interface TitleVolume {
  name: string;
  volume: Volume;
  glued: boolean;
}

// Every (name, volume) a title can be read as, or only those that end it.
function titleVolumes(title: string, atEnd = false): TitleVolume[] {
  const text = clean(title);
  const found: TitleVolume[] = [];
  for (const pattern of [TITLE_VOLUME, WORD_VOLUME]) {
    for (const m of text.matchAll(pattern)) {
      const volume = toVolume(m.slice(1).find((g) => g) ?? "");
      if (
        volume === null ||
        (typeof volume === "string") === (pattern === TITLE_VOLUME)
      )
        continue;
      if (!atEnd || m.index + m[0].length === text.length)
        found.push({
          name: text.slice(0, m.index),
          volume,
          glued: m.groups?.glued !== undefined,
        });
    }
  }
  return found;
}

// The title with its last one, two and three edition notes dropped.
function withoutEditionNotes(title: string): string[] {
  const shorter: string[] = [];
  let text = clean(title);
  while (shorter.length < 3) {
    const cut = text.replace(EDITION_NOTE, "");
    if (cut === text) break;
    shorter.push(cut);
    text = cut;
  }
  return shorter.filter((t) => key(t));
}

// Keeps digit runs apart, so "X2 3" is not "X23".
const keepGaps = (s: string) =>
  s.normalize("NFKC").replace(/(?<=\d)[\s・·‧]+(?=\d)/g, "\0");
const key = (s: string) => normalizeText(keepGaps(s));
const yomiKey = (s: string) => normalizeYomi(keepGaps(s));

const yomiOf = (item: LibraryItemOut) => display(item, "title_yomi").value;

// The title, and the ways to write it together with its subtitle.
const withSubtitle = (title: string, subtitle: string) =>
  subtitle ? [title, `${title} ${subtitle}`, `${title}: ${subtitle}`] : [title];

// What an item can be called, and which volume it is.
class Names {
  private readonly names: Set<string>;
  private readonly titleNames: Set<string>; // names without that of the series
  private readonly read: [name: string, volume: Volume][];
  readonly volume: Volume | null;
  private readonly titles: Set<string>; // those that name this book alone

  constructor(readonly item: LibraryItemOut) {
    this.volume = toVolume(display(item, "series_index").value);
    const titles = [item.title ?? "", metaText(item, "title")].filter(Boolean);
    const yomi = yomiOf(item);
    const sources: [string[], (s: string) => string][] = [
      [titles, key],
      [yomi ? [yomi] : [], yomiKey],
    ];
    this.read = sources.flatMap(([texts, toKey]) =>
      texts
        .flatMap((text) => titleVolumes(text))
        .filter(
          ({ volume }) =>
            typeof volume !== typeof this.volume || volume === this.volume,
        )
        .map((v): [string, Volume] => [toKey(v.name), v.volume]),
    );
    const subtitle = display(item, "subtitle").value;
    const full = titles.flatMap((title) => withSubtitle(title, subtitle));
    this.titleNames = new Set([
      ...full.map(key),
      ...this.read.map(([name]) => name),
      yomiKey(yomi),
    ]);
    this.names = new Set([
      ...this.titleNames,
      key(display(item, "series").value),
    ]);
    this.names.delete("");
    // Of a volume, a title that is the name of its series is what all volumes are called.
    const series = [display(item, "series").value, metaText(item, "series")]
      .filter(Boolean)
      .map(key);
    const own = titles
      .map((title) =>
        [title, ...withoutEditionNotes(title)]
          .flatMap((t) => withSubtitle(t, subtitle))
          .map(key),
      )
      .filter(
        (forms) =>
          this.volume === null ||
          (series.length > 0 && !forms.some((f) => series.includes(f))),
      );
    this.titles = new Set(own.flat());
    if (this.volume === null && this.read.length === 0)
      this.titles.add(yomiKey(yomi));
    this.titles.delete("");
  }

  isTitled(title: string) {
    return this.titles.has(key(title)) || this.titles.has(yomiKey(title));
  }

  isNamed(name: string) {
    return this.names.has(key(name)) || this.names.has(yomiKey(name));
  }

  volumes(name: string): Volume[] {
    const keys = [key(name), yomiKey(name)];
    const read = this.read.filter(([n]) => keys.includes(n)).map(([, v]) => v);
    return this.volume !== null && this.isNamed(name)
      ? [...read, this.volume]
      : read;
  }

  // volumes(), but none when only the series has that name.
  titleVolumes(name: string): Volume[] {
    const own =
      this.titleNames.has(key(name)) || this.titleNames.has(yomiKey(name));
    return own ? this.volumes(name) : [];
  }

  isVolume(name: string, volume: Volume) {
    return this.volumes(name).includes(volume);
  }
}

const isDigit = (c: string | undefined) => c !== undefined && /\d/.test(c);

// Substring match that never cuts a digit run; a title ending in a number must start the field.
function contains(field: string, wanted: string): boolean {
  if (!wanted) return false;
  if (isDigit(wanted.at(-1)))
    return field.startsWith(wanted) && !isDigit(field[wanted.length]);
  let at = field.indexOf(wanted);
  if (isDigit(wanted[0]))
    while (at > 0 && isDigit(field[at - 1])) at = field.indexOf(wanted, at + 1);
  return at >= 0;
}

function matchesTitle(item: LibraryItemOut, title: string): boolean {
  const fields = [
    item.title ?? "",
    item.subtitle ?? "",
    display(item, "series").value,
    metaText(item, "title"),
    metaText(item, "subtitle"),
  ];
  return (
    fields.some((f) => contains(key(f), key(title))) ||
    contains(yomiKey(yomiOf(item)), yomiKey(title))
  );
}

const isWish = (n: Names) => n.item.status === "wishlist";

interface Found {
  items: LibraryItemOut[];
  exact: boolean; // false: the title is only like theirs, or the name of their series
  unsure?: boolean; // exact, but the title also names other books that matter
}

function find(named: Names[], title: string): Found {
  const inTitle = titleVolumes(title, true).filter(
    (read) =>
      key(read.name) &&
      // 進撃の巨人3 is a volume only of a series we know.
      (!read.glued || named.some((n) => n.isNamed(read.name))),
  );
  const itemsOf = (list: Names[]) => list.map((n) => n.item);
  const byVolume = named.filter((n) =>
    inTitle.some((r) => n.isVolume(r.name, r.volume)),
  );
  // The whole title may itself be a name that ends in a number (エリア 88).
  const titled =
    byVolume.length > 0 ? [] : named.filter((n) => n.isTitled(title));
  const found = [...byVolume, ...titled];
  if (found.length > 0) {
    const names = [title, ...withoutEditionNotes(title)];
    const alike = named.filter(
      (n) => found.includes(n) || names.some((name) => n.isNamed(name)),
    );
    // A wish must not hide what I already have under that name,
    const hidden = found.every(isWish) && !alike.every(isWish);
    // and a title that several volumes share doesn't say which one is meant.
    const volumes = new Set(titled.map((n) => n.volume));
    volumes.delete(null);
    if (volumes.size > 0)
      for (const n of named)
        for (const v of names.flatMap((name) => n.titleVolumes(name)))
          volumes.add(v);
    if (hidden || volumes.size > 1)
      return { items: itemsOf(alike), exact: true, unsure: true };
    return { items: itemsOf(found), exact: true };
  }
  const similar = named.filter(
    (n) =>
      n.isNamed(title) || (inTitle.length === 0 && matchesTitle(n.item, title)),
  );
  return { items: itemsOf(similar), exact: false };
}

// A preordered book is "on order": counted like a lent one, before the wishlist. A cancelled
// preorder and a gone book are not held.
type Held = "owned" | "lent" | "preordered" | "wishlist";
const HELD: string[] = [
  "owned",
  "lent",
  "preordered",
  "wishlist",
] satisfies Held[];

// Figures and goods never take part in a book question; an older kind is still a book.
const isBook = (i: LibraryItemOut) => i.kind !== "figure" && i.kind !== "goods";

export interface OfflineMatch {
  verdict: Held | "maybe" | "not_found";
  items: LibraryItemOut[];
}

export function checkOwned(
  items: LibraryItemOut[],
  { isbn, title }: { isbn?: string; title?: string },
): OfflineMatch {
  const rank = (i: LibraryItemOut) => HELD.indexOf(i.status);
  const live = items.filter((i) => !i.deleted_at && isBook(i) && rank(i) >= 0);
  let found: LibraryItemOut[] = [];
  let similar: LibraryItemOut[] = [];
  const isbn13 = isbn ? normalizeIsbn(isbn) : null;
  if (isbn13)
    found = live.filter((i) => i.isbn13 && normalizeIsbn(i.isbn13) === isbn13);
  if (found.length === 0 && title && normalizeText(title)) {
    const named = live.map((i) => new Names(i));
    for (const asked of [title, ...withoutEditionNotes(title)]) {
      const { items, exact, unsure } = find(named, asked);
      if (unsure) {
        similar = items;
        break;
      }
      if (exact) {
        found = items;
        break;
      }
      if (similar.length === 0) similar = items;
    }
  }
  const byRank = (a: LibraryItemOut, b: LibraryItemOut) => rank(a) - rank(b);
  if (found.length > 0) {
    const ordered = [...found].sort(byRank);
    return { verdict: ordered[0].status as Held, items: ordered };
  }
  if (similar.length === 0) return { verdict: "not_found", items: [] };
  return { verdict: "maybe", items: [...similar].sort(byRank) };
}
