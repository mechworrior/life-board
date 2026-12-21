// matching.py and matching.ts must answer alike on random libraries. scripts/library_differential.py
// makes the cases and the server's answers, then runs this file with DIFF_CASES set; `make test`
// skips it.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { type Asked, checkOwned } from "./matching";
import { makeItem } from "./test-utils";

interface Case {
  items: Record<string, unknown>[];
  asks: ({ verdict: string; matches: string[] } & Asked)[];
}

const path = process.env.DIFF_CASES;

it.skipIf(!path)("answers like the server on random questions", () => {
  const cases: Case[] = JSON.parse(readFileSync(path as string, "utf8"));
  let questions = 0;
  const wrong: string[] = [];
  for (const [n, { items, asks }] of cases.entries()) {
    const rows = items.map(({ deleted, ...fields }) =>
      makeItem({
        isbn13: null,
        attrs: {} as never,
        deleted_at: deleted ? "2026-01-01T00:00:00Z" : null,
        ...fields,
      }),
    );
    for (const { verdict, matches, ...asked } of asks) {
      questions++;
      const found = checkOwned(rows, asked);
      const got = [found.verdict, found.items.map((i) => i.id)];
      if (JSON.stringify(got) !== JSON.stringify([verdict, matches]))
        wrong.push(
          `case ${n} ${JSON.stringify(asked)}: ts ${JSON.stringify(got)}, py ${JSON.stringify([verdict, matches])}`,
        );
    }
  }
  console.log(`${questions - wrong.length} of ${questions} questions agree`);
  expect(wrong.slice(0, 5)).toEqual([]);
  expect(questions).toBeGreaterThan(0);
});
