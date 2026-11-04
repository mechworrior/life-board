import { expect, it } from "vitest";
import { display, normalizeIsbn, toInput } from "./lib";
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

it("normalizeIsbn accepts 10 and 13 digits and rejects the rest", () => {
  expect(normalizeIsbn("978-4-08-882000-2")).toBe("9784088820002");
  expect(normalizeIsbn("4-08-882000-4")).toBe("4088820004");
  expect(normalizeIsbn("One Piece")).toBeNull();
  expect(normalizeIsbn("12345")).toBeNull();
});

it("toInput carries my fields only, never id or metadata", () => {
  const body = toInput(makeItem({ metadata: { title: "x" } }));
  expect(body).not.toHaveProperty("id");
  expect(body).not.toHaveProperty("metadata");
  expect(body.title).toBeNull();
});
