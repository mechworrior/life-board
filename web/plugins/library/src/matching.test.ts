// The offline matcher answers like the server's: api/tests/library/test_library_matching.py
// runs the same file.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { type Asked, checkOwned, parseVolume } from "./matching";
import { makeItem } from "./test-utils";

interface Group {
  name: string;
  items: Record<string, unknown>[];
  asks: ({ verdict: string; matches: string[] } & Asked)[];
}

const FIXTURE = "../../../../api/tests/library/fixtures/check_owned.json";
const groups: Group[] = JSON.parse(
  readFileSync(join(import.meta.dirname, FIXTURE), "utf8"),
);

describe.each(groups)("$name", ({ items, asks }) => {
  const rows = items.map(({ deleted, ...fields }) =>
    makeItem({
      isbn13: null,
      deleted_at: deleted ? "2026-01-01T00:00:00Z" : null,
      ...fields,
    }),
  );
  it.each(asks)(
    "$isbn$jan$title: $verdict",
    ({ verdict, matches, ...asked }) => {
      const found = checkOwned(rows, asked);
      expect([found.verdict, found.items.map((i) => i.id)]).toEqual([
        verdict,
        matches,
      ]);
    },
  );
});

it.each([
  ["24", 24],
  ["第24巻", 24],
  ["( 24 )", 24],
  ["０３", 3],
  ["1000", null],
  ["上", null],
  ["24a", null],
  ["", null],
])("parseVolume(%j) is %j", (text, volume) => {
  expect(parseVolume(text)).toBe(volume);
});
