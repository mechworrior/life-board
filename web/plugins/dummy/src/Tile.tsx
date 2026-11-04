import type { Summary } from "@lifeboard/api-client";

export function Tile({ summary }: { summary: Summary }) {
  const { pings, streak_days } = summary.metrics;
  return (
    <dl className="flex gap-6 text-sm">
      <div>
        <dt className="text-xs text-neutral-500">Pings</dt>
        <dd className="text-xl font-semibold">{String(pings ?? 0)}</dd>
      </div>
      <div>
        <dt className="text-xs text-neutral-500">Streak days</dt>
        <dd className="text-xl font-semibold">{String(streak_days ?? 0)}</dd>
      </div>
    </dl>
  );
}
