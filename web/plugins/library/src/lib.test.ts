import { expect, it } from "vitest";
import { withCheck } from "./ean13";
import {
  classifyCodes,
  display,
  normalizeIsbn,
  normalizeJan,
  parseCreators,
  pickIsbn,
  toInput,
} from "./lib";
import { matches } from "./offline";
import { makeItem } from "./test-utils";

it("display prefers my value over the looked-up one", () => {
  const item = makeItem({
    title: "Mine",
    metadata: { title: "Looked up", subtitle: "Sub" },
  });
  expect(display(item, "title")).toEqual({ value: "Mine", fromLookup: false });
  expect(display(item, "subtitle")).toEqual({ value: "Sub", fromLookup: true });
  expect(display(item, "edition")).toEqual({ value: "", fromLookup: false });
});

it("display falls back to looked-up creators only when mine is empty", () => {
  const metadata = { creators: [{ name: "A" }, { name: "B" }] };
  expect(display(makeItem({ metadata }), "creators")).toEqual({
    value: "A, B",
    fromLookup: true,
  });
  const mine = makeItem({ metadata, creators: [{ name: "C" }] });
  expect(display(mine, "creators")).toEqual({ value: "C", fromLookup: false });
});

it("normalizeIsbn checks digits and converts ISBN-10 to 13", () => {
  expect(normalizeIsbn("978-4-08-882000-2")).toBe("9784088820002");
  expect(normalizeIsbn("4-08-882000-2")).toBe("9784088820002");
  expect(normalizeIsbn("978-4-08-882000-3")).toBeNull();
  expect(normalizeIsbn("4-08-882000-4")).toBeNull();
  expect(normalizeIsbn("0-8044-2957-x")).toBe("9780804429573");
  expect(normalizeIsbn("One Piece")).toBeNull();
  expect(normalizeIsbn("12345")).toBeNull();
});

it("toInput carries my fields only, never id or metadata", () => {
  const body = toInput(makeItem({ metadata: { title: "x" } }));
  expect(body).not.toHaveProperty("id");
  expect(body).not.toHaveProperty("metadata");
  expect(body.title).toBeNull();
});

it("parseCreators splits lines and keeps readings of known names", () => {
  const known = [{ name: "Last, First", yomi: "ラスト", role: "著" }];
  expect(parseCreators("Last, First\r\n\n New ", known)).toEqual([
    known[0],
    { name: "New" },
  ]);
});

it.each(["978408882000", "979123456789"])(
  "pickIsbn takes an ISBN starting %s",
  (first12) => {
    const isbn = withCheck(first12);
    expect(pickIsbn([withCheck("192012345678"), isbn])).toBe(isbn);
  },
);

it("toInput carries the collectible columns and reads a missing quantity as 1", () => {
  const figure = makeItem({
    kind: "figure",
    franchise: "葬送のフリーレン",
    jan: "4901234567894",
    quantity: 2,
    price_paid: 28600,
    shop: "あみあみ",
    release: "2027-03",
    attrs: { maker: "GSC", characters: ["フェルン"] },
  });
  expect(toInput(figure)).toMatchObject({
    kind: "figure",
    franchise: "葬送のフリーレン",
    jan: "4901234567894",
    quantity: 2,
    price_paid: 28600,
    shop: "あみあみ",
    release: "2027-03",
    attrs: { maker: "GSC", characters: ["フェルン"] },
  });
  // A row copied before the column existed.
  const old = { ...makeItem(), quantity: undefined } as unknown as ReturnType<
    typeof makeItem
  >;
  expect(toInput(old).quantity).toBe(1);
});

it("the offline search finds a franchise and a character", () => {
  const figure = makeItem({
    kind: "figure",
    title: "フリーレン",
    franchise: "葬送のフリーレン",
    attrs: { characters: ["フェルン"] },
  });
  expect(matches(figure, { q: "葬送" })).toBe(true);
  expect(matches(figure, { q: "フェルン" })).toBe(true);
  expect(matches(figure, { q: "シュタルク" })).toBe(false);
});

it.each([
  ["4900000000023", "4900000000023"],
  [" 490-0000000023 ", "4900000000023"],
  ["49123456", "49123456"],
  ["4900000000024", null],
  ["490000000002", null],
  ["4900000000023x", null],
  ["", null],
])("normalizeJan(%j) is %j", (raw, jan) => {
  expect(normalizeJan(raw)).toBe(jan);
});

it("a scan is an ISBN before a JAN, and a JAN before any other code", () => {
  const isbn = "9784065411100";
  expect(classifyCodes(["4900000000023", isbn])).toEqual({
    kind: "isbn",
    code: isbn,
  });
  // A book's second, 192 code passes the checksum but is no JAN
  expect(classifyCodes([withCheck("192000000000")])).toEqual({
    kind: "other",
    code: withCheck("192000000000"),
  });
  expect(classifyCodes([withCheck("200000000000"), "4900000000023"])).toEqual({
    kind: "jan",
    code: "4900000000023",
  });
  expect(classifyCodes([withCheck("450000000000")])?.kind).toBe("jan");
  expect(classifyCodes(["4900000000024", "123"])).toBeNull();
  expect(classifyCodes([])).toBeNull();
});
