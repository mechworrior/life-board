import { dayAt, type Summary } from "@lifeboard/api-client";
import { useUnsentMeals } from "./api";
import { kcalText, ofGoal, totalOf } from "./lib";
import { useNow } from "./ui";

// Metrics are untyped JSON: read only what has the expected shape.
function dayIn(summary: Summary, today: string) {
  const { days } = summary.metrics;
  const day = (Array.isArray(days) ? days : []).find((d) => d?.day === today);
  if (typeof day?.kcal !== "number") return undefined;
  const goal = typeof day.goal_kcal === "number" ? day.goal_kcal : null;
  return { kcal: day.kcal as number, goal };
}

/** Today by this device's clock, so an old summary never passes another day off as today. */
export function Tile({ summary }: { summary: Summary }) {
  const today = dayAt(useNow());
  const known = dayIn(summary, today);
  const waiting = useUnsentMeals().filter(
    (m) => m.unsent === "waiting" && m.day === today,
  );
  const reminder =
    summary.attention?.some((a) => a.id === `food-dinner-${today}`) &&
    !waiting.some((m) => m.slot === "dinner");
  const kcal = totalOf(waiting);
  return (
    <div className="space-y-1 text-sm">
      {known ? (
        <p className="text-xl font-semibold">
          {ofGoal(known.kcal, known.goal)}
        </p>
      ) : (
        <p>No data for today.</p>
      )}
      {/* Not added to the total: if only the server's answer was lost, it is in there already. */}
      {waiting.length > 0 && (
        <p>
          {kcal > 0 ? `+${kcalText(kcal)}` : "A meal"} waiting on this phone
        </p>
      )}
      {reminder && <p className="font-medium text-amber-700">Log dinner</p>}
    </div>
  );
}
