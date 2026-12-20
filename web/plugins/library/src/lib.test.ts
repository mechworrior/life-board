import { expect, it } from "vitest";
import { withCheck } from "./ean13";
import {
  display,
  normalizeIsbn,
  parseCreators,
  pickIsbn,
  toInput,
} from "./lib";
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

it("toInput stamps an updated_at after the item's own", () => {
  const item = makeItem({ updated_at: "2999-01-01T00:00:00.000Z" });
  expect(toInput(item).updated_at).toBe("2999-01-01T00:00:00.001Z");
});

it.each(["978408882000", "979123456789"])(
  "pickIsbn takes an ISBN starting %s",
  (first12) => {
    const isbn = withCheck(first12);
    expect(pickIsbn([withCheck("192012345678"), isbn])).toBe(isbn);
  },
);
