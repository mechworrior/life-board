// The shared day rules of @lifeboard/api-client; the server's half is api/tests/test_days.py.
import {
  addDays,
  dayAt,
  deviceOffset,
  offsetText,
} from "@lifeboard/api-client";
import { expect, it } from "vitest";

it.each([
  [new Date(2026, 11, 20, 4, 0), "2026-12-20"],
  [new Date(2026, 11, 20, 23, 59), "2026-12-20"],
  [new Date(2026, 11, 21, 0, 30), "2026-12-20"],
  [new Date(2026, 11, 21, 3, 59, 59), "2026-12-20"],
  [new Date(2026, 11, 21, 4, 0), "2026-12-21"],
  [new Date(2026, 0, 1, 3, 0), "2025-12-31"],
])("a day runs from 04:00 to 04:00 by this device's clock: %s", (at, day) => {
  expect(dayAt(at)).toBe(day);
});

it("counts days over months, years and summer time", () => {
  expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  expect(addDays("2028-03-01", -1)).toBe("2028-02-29");
  expect(addDays("2026-03-28", 2)).toBe("2026-03-30");
});

it.each([
  [540, "UTC+9"],
  [0, "UTC+0"],
  [-210, "UTC-3:30"],
  [345, "UTC+5:45"],
])("writes an offset of %i minutes as %s", (minutes, text) => {
  expect(offsetText(minutes)).toBe(text);
});

it.each([
  [-540, 540], // Japan: getTimezoneOffset counts the other way
  [300, -300],
  [0, 0], // toBe tells 0 from -0
])("getTimezoneOffset %i is an offset of %i minutes", (browser, offset) => {
  const at = new Date();
  at.getTimezoneOffset = () => browser;
  expect(deviceOffset(at)).toBe(offset);
});
