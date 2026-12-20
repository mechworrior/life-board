// What a meal, a goal and a form field mean, without React or the network.
import {
  addDays,
  type Day,
  type FoodGoalOut,
  type FoodMealOut,
  isNewer,
} from "@lifeboard/api-client";

export const SLOTS = ["breakfast", "lunch", "dinner", "snack"] as const;
export type Slot = (typeof SLOTS)[number];

export const SLOT_LABEL: Record<Slot, string> = {
  breakfast: "Breakfast",
  lunch: "Lunch",
  dinner: "Dinner",
  snack: "Snack",
};

/** The meal type to offer: a day starts at 04:00, so the night belongs to dinner. */
export function slotAt(at: Date): Slot {
  const hour = at.getHours();
  if (hour < 4 || hour >= 16) return "dinner";
  return hour < 11 ? "breakfast" : "lunch";
}

const number = (n: number) => n.toLocaleString("en");
export const kcalText = (kcal: number) => `${number(kcal)} kcal`;

/** "1,450 of 2,000 kcal", or only the first number without a goal. */
export const ofGoal = (kcal: number, goal: number | null) =>
  goal === null ? kcalText(kcal) : `${number(kcal)} of ${kcalText(goal)}`;

/** "Dinner: Ramen, 650 kcal" */
export const mealText = (meal: Pick<FoodMealOut, "slot" | "name" | "kcal">) =>
  [
    SLOT_LABEL[meal.slot] + (meal.name ? `: ${meal.name}` : ""),
    kcalText(meal.kcal),
  ].join(", ");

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

export const totalOf = (meals: { kcal: number }[]) =>
  meals.reduce((sum, m) => sum + m.kcal, 0);

/** The goal for a day: the latest one that had started by then, as goal_on does in models.py. */
export function goalOn(goals: FoodGoalOut[], day: Day): number | null {
  let found: FoodGoalOut | undefined;
  for (const goal of goals) {
    if (goal.from_day > day) continue;
    if (
      !found ||
      goal.from_day > found.from_day ||
      (goal.from_day === found.from_day &&
        !isNewer(found.updated_at, goal.updated_at))
    )
      found = goal;
  }
  return found?.kcal ?? null;
}

// ---- what is typed ----

const MAX_KCAL = 20_000;
const FIRST_DAY = "2000-01-01"; // the server's limits (core/days.py)

/** A whole number of kcal, also typed as "1,450" or with a Japanese keyboard's digits. */
export function parseKcal(text: string): number | undefined {
  const digits = text.normalize("NFKC").replace(/[,\s]/g, "");
  if (!/^\d{1,6}$/.test(digits) || Number(digits) > MAX_KCAL) return undefined;
  return Number(digits);
}

export const BAD_KCAL = "Enter the kcal as a whole number up to 20,000.";

export const BAD_DAY = "Choose a day up to tomorrow.";

/** The latest day a meal can have: tomorrow, so one logged in another time zone still fits. */
export const lastDay = (today: Day) => addDays(today, 1);

export const isDay = (day: string, today: Day) =>
  /^\d{4}-\d\d-\d\d$/.test(day) && day >= FIRST_DAY && day <= lastDay(today);
