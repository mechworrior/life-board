// What a meal, a goal and a form field mean, without React or the network.
import {
  type Day,
  type FoodGoalOut,
  type FoodMealOut,
  goalFor,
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

export const totalOf = (meals: { kcal: number }[]) =>
  meals.reduce((sum, m) => sum + m.kcal, 0);

export const goalOn = (goals: FoodGoalOut[], day: Day) =>
  goalFor(goals, day)?.kcal ?? null;

// ---- what is typed ----

const MAX_KCAL = 20_000;

/** A whole number of kcal, also typed as "1,450" or with a Japanese keyboard's digits. */
export function parseKcal(text: string): number | undefined {
  const digits = text.normalize("NFKC").replace(/[,\s]/g, "");
  if (!/^\d{1,6}$/.test(digits) || Number(digits) > MAX_KCAL) return undefined;
  return Number(digits);
}

export const BAD_KCAL = "Enter the kcal as a whole number up to 20,000.";
