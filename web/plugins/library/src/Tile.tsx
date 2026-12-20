import type { Summary } from "@lifeboard/api-client";

function recentLabel(r: unknown): string | null {
  const { title, series_index } = (r ?? {}) as Record<string, unknown>;
  if (typeof title !== "string" || title === "") return null;
  return typeof series_index === "string" && series_index
    ? `${title} ${series_index}`
    : title;
}

export function Tile({ summary }: { summary: Summary }) {
  const { owned, wishlist, lent, recent } = summary.metrics;
  const titles = (Array.isArray(recent) ? recent : [])
    .map(recentLabel)
    .filter((t): t is string => t !== null)
    .slice(0, 3);
  return (
    <div className="space-y-2 text-sm">
      <dl className="flex gap-6">
        <div>
          <dt className="text-xs text-neutral-500">Owned</dt>
          <dd className="text-xl font-semibold">{String(owned ?? 0)}</dd>
        </div>
        <div>
          <dt className="text-xs text-neutral-500">Wishlist</dt>
          <dd className="text-xl font-semibold">{String(wishlist ?? 0)}</dd>
        </div>
        <div>
          <dt className="text-xs text-neutral-500">Lent</dt>
          <dd className="text-xl font-semibold">{String(lent ?? 0)}</dd>
        </div>
      </dl>
      {titles.length > 0 && (
        <ul className="text-xs text-neutral-600">
          {titles.map((t, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: titles may repeat
            <li key={i}>{t}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
