// Goals that change: a goal counts from a day on, and earlier days keep the one they had
// (docs/plugins/food-and-fitness.md, section 1).
import type { Day } from "./days";
import { isNewer } from "./offline";
import { nextUpdatedAt } from "./rows";

export interface Goal {
  from_day: Day;
  updated_at: string;
}

/** The goal for a day: the latest one that had started by then, and of two from the same day the
 * newer one. goal_for in api/lifeboard/core/days.py does the same. */
export function goalFor<G extends Goal>(goals: G[], day: Day): G | undefined {
  let found: G | undefined;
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
  return found;
}

/** When a goal set today starts, so that it is the one for `day`, whatever is stored already: a
 * device with a clock ahead of this one may have set a goal that starts later. */
export function goalStart(goals: Goal[], today: Day, day = today): Goal {
  const old = goalFor(goals, day);
  const from_day = old && old.from_day > today ? old.from_day : today;
  const updated_at =
    old?.from_day === from_day
      ? nextUpdatedAt(old.updated_at)
      : new Date().toISOString();
  return { from_day, updated_at };
}
