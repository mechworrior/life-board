// The shared goal rules of @lifeboard/api-client; the server's half is in api/tests/test_days.py.
import { goalFor, goalStart } from "@lifeboard/api-client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const NOW = "2026-12-16T03:00:00.000Z";
const goal = (id: string, from_day: string, updated_at = NOW) => ({
  id,
  from_day,
  updated_at,
});

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(NOW) });
});
afterEach(() => {
  vi.useRealTimers();
});

it("a day has the latest goal that had started, and the newer of two", () => {
  const goals = [
    goal("second try", "2026-12-10", "2026-12-12T00:00:00Z"),
    goal("old", "2026-12-01", "2026-12-20T00:00:00Z"),
    goal("first try", "2026-12-10", "2026-12-11T00:00:00Z"),
  ];
  expect(
    ["2026-11-30", "2026-12-09", "2026-12-10", "2026-12-31"].map(
      (day) => goalFor(goals, day)?.id,
    ),
  ).toEqual([undefined, "old", "second try", "second try"]);
});

it("a goal set today counts from today, also after one with a later clock", () => {
  const today = "2026-12-16";
  expect(goalStart([], today)).toEqual({ from_day: today, updated_at: NOW });
  const ahead = goal("a", today, "2026-12-16T05:00:00.000Z");
  expect(goalStart([ahead], today)).toEqual({
    from_day: today,
    updated_at: "2026-12-16T05:00:00.001Z",
  });
});

it("a goal for a later day replaces one that starts between today and then", () => {
  const goals = [
    goal("a", "2026-12-01"),
    goal("tomorrow", "2026-12-17", "2026-12-16T01:00:00.000Z"),
  ];
  const start = goalStart(goals, "2026-12-16", "2026-12-20");
  expect(start).toEqual({ from_day: "2026-12-17", updated_at: NOW });
  const all = [...goals, goal("new", start.from_day, start.updated_at)];
  expect(goalFor(all, "2026-12-20")?.id).toBe("new");
  // Food asks for today only, so tomorrow's stays.
  expect(goalStart(goals, "2026-12-16").from_day).toBe("2026-12-16");
});
