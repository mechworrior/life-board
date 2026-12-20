import { dayAt, type Summary, useNow } from "@lifeboard/api-client";
import { useUnsentWorkouts } from "./api";
import { countText, ofGoal, weekOf } from "./lib";

// Metrics are untyped JSON: read only what has the expected shape.
function weekIn(summary: Summary, monday: string) {
  const { weeks } = summary.metrics;
  const week = (Array.isArray(weeks) ? weeks : []).find(
    (w) => w?.start === monday,
  );
  if (typeof week?.done !== "number") return undefined;
  const goal = typeof week.goal === "number" ? week.goal : null;
  return { done: week.done as number, goal };
}

/** This week by this device's clock, so an old summary never passes another week off as it. */
export function Tile({ summary }: { summary: Summary }) {
  const monday = weekOf(dayAt(useNow()));
  const known = weekIn(summary, monday);
  const waiting = useUnsentWorkouts().filter(
    (w) => w.unsent === "waiting" && weekOf(w.day) === monday,
  ).length;
  const reached = known?.goal != null && known.done + waiting >= known.goal;
  const reminder = summary.attention?.find(
    (a) => a.id === `fitness-week-${monday}`,
  );
  return (
    <div className="space-y-1 text-sm">
      {known ? (
        <p className="text-xl font-semibold">
          {ofGoal(known.done, known.goal)} this week
        </p>
      ) : (
        <p>No data for this week.</p>
      )}
      {/* Not added to the count: if only the server's answer was lost, it is in there already. */}
      {waiting > 0 && <p>+{countText(waiting)} waiting on this phone</p>}
      {reminder && !reached && (
        <p className="font-medium text-amber-700">{reminder.title}</p>
      )}
    </div>
  );
}
