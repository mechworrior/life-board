// Which calendar day something belongs to, by this device's clock
// (docs/plugins/food-and-fitness.md, section 1). api/lifeboard/core/days.py is the server's half.

/** A day as "YYYY-MM-DD", which sorts by time. */
export type Day = string;

const DAY_STARTS_AT = 4; // a day runs from 04:00 to 04:00

const pad = (n: number, length = 2) => String(n).padStart(length, "0");

/** The day that a moment belongs to: at 00:30 still the day before. */
export function dayAt(at = new Date()): Day {
  const early = at.getHours() < DAY_STARTS_AT ? 1 : 0;
  const day = new Date(at.getFullYear(), at.getMonth(), at.getDate() - early);
  return `${pad(day.getFullYear(), 4)}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

/** The day `n` days later. */
export function addDays(day: Day, n: number): Day {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + n);
  return date.toISOString().slice(0, 10);
}

/** This device's offset from UTC in minutes: 540 in Japan. */
export const deviceOffset = (at = new Date()) => 0 - at.getTimezoneOffset(); // in UTC 0, not -0

/** "UTC+9", "UTC-3:30". */
export function offsetText(minutes: number): string {
  const size = Math.abs(minutes);
  const rest = size % 60 ? `:${pad(size % 60)}` : "";
  return `UTC${minutes < 0 ? "-" : "+"}${Math.floor(size / 60)}${rest}`;
}

/** "Sunday 20 December", or another form of the day. */
export const dayText = (
  day: Day,
  form: Intl.DateTimeFormatOptions = {
    weekday: "long",
    day: "numeric",
    month: "long",
  },
) =>
  new Intl.DateTimeFormat("en-GB", { ...form, timeZone: "UTC" }).format(
    new Date(`${day}T00:00:00Z`),
  );

/** "Sun 20 Dec" */
export const shortDay = (day: Day) =>
  dayText(day, { weekday: "short", day: "numeric", month: "short" });

// ---- the day an entry gets ----

export const FIRST_DAY = "2000-01-01"; // the server's limit (core/days.py)

/** The latest day an entry can have: tomorrow, so one logged in another time zone still fits. */
export const lastDay = (today: Day) => addDays(today, 1);

export const isDay = (day: string, today: Day) =>
  /^\d{4}-\d\d-\d\d$/.test(day) && day >= FIRST_DAY && day <= lastDay(today);

export const BAD_DAY = "Choose a day up to tomorrow.";
