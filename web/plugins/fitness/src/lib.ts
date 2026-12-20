// What a week, a goal and a form field mean, without React or the network.
import {
  addDays,
  type Day,
  dayText,
  type FitnessGoalOut,
  type FitnessWorkoutOut,
  goalFor,
} from "@lifeboard/api-client";

/** The Monday of a day's week, which names the week. week_of in models.py does the same. */
export function weekOf(day: Day): Day {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay(); // Sunday is 0
  return addDays(day, -((weekday + 6) % 7));
}

export const addWeeks = (monday: Day, n: number) => addDays(monday, 7 * n);

/** A week's last day. The goal valid then is the week's goal, so a change counts for the week it
 * is made in. */
export const sundayOf = (monday: Day) => addDays(monday, 6);

export const weekGoal = (goals: FitnessGoalOut[], monday: Day) =>
  goalFor(goals, sundayOf(monday))?.per_week ?? null;

/** "14 Dec to 20 Dec" */
export const weekText = (monday: Day) =>
  [monday, sundayOf(monday)]
    .map((day) => dayText(day, { day: "numeric", month: "short" }))
    .join(" to ");

export const countText = (n: number) =>
  `${n} ${n === 1 ? "workout" : "workouts"}`;

/** "2 of 3 workouts", or only the first number without a goal. */
export const ofGoal = (done: number, goal: number | null) =>
  goal === null ? countText(done) : `${done} of ${countText(goal)}`;

type Workout = Pick<FitnessWorkoutOut, "kind" | "minutes">;

export const titleOf = (workout: Pick<Workout, "kind">) =>
  workout.kind ?? "Workout";

/** "Run, 30 min" */
export const workoutText = (workout: Workout) =>
  titleOf(workout) + (workout.minutes ? `, ${workout.minutes} min` : "");

const MAX_KINDS = 8;

/** The kinds to offer, the last one used first, each spelled as it was last time. */
export function recentKinds(
  workouts: Pick<FitnessWorkoutOut, "kind" | "created_at">[],
): string[] {
  const kinds = new Map<string, string>();
  for (const { kind } of [...workouts].sort(
    (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
  ))
    if (kind && !kinds.has(kind.toLowerCase()))
      kinds.set(kind.toLowerCase(), kind);
  return [...kinds.values()].slice(0, MAX_KINDS);
}

// ---- what is typed ----

// A whole number from 1, also from a Japanese keyboard; null when empty, undefined when wrong.
function parseCount(text: string, max: number): number | null | undefined {
  const digits = text.normalize("NFKC").trim();
  if (!digits) return null;
  const n = /^\d{1,6}$/.test(digits) ? Number(digits) : 0;
  return n >= 1 && n <= max ? n : undefined;
}

export const parseMinutes = (text: string) => parseCount(text, 1440);
export const BAD_MINUTES =
  "Enter the minutes as a whole number from 1 to 1440, or leave them empty.";

export const parsePerWeek = (text: string) => parseCount(text, 14);
export const BAD_PER_WEEK =
  "Enter a whole number from 1 to 14, or nothing for no goal.";
