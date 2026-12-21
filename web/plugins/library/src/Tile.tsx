import type { Summary } from "@lifeboard/api-client";

function recentLabel(r: unknown): string | null {
  const { title, series_index } = (r ?? {}) as Record<string, unknown>;
  if (typeof title !== "string" || title === "") return null;
  return typeof series_index === "string" && series_index
    ? `${title} ${series_index}`
    : title;
}

const KINDS = [
  { key: "book", label: "Books" },
  { key: "figure", label: "Figures" },
  { key: "goods", label: "Goods" },
] as const;

// Metrics are untyped JSON: a count is a finite whole number or 0.
const count = (v: unknown): number =>
  typeof v === "number" && Number.isFinite(v) && v > 0 ? Math.floor(v) : 0;

type Counts = Record<"owned" | "wishlist" | "lent" | "preordered", number>;

function countsOf(by: unknown, kind: string): Counts {
  const c = ((by ?? {}) as Record<string, unknown>)[kind] as
    | Record<string, unknown>
    | undefined;
  return {
    owned: count(c?.owned),
    wishlist: count(c?.wishlist),
    lent: count(c?.lent),
    preordered: count(c?.preordered),
  };
}

const plural = (n: number, one: string, many: string) =>
  `${n} ${n === 1 ? one : many}`;

export function Tile({ summary }: { summary: Summary }) {
  const { by_kind, recent, preorders_to_check, payments_due } = summary.metrics;
  const check = count(preorders_to_check);
  const pay = count(payments_due);
  const titles = (Array.isArray(recent) ? recent : [])
    .map(recentLabel)
    .filter((t): t is string => t !== null)
    .slice(0, 3);
  return (
    <div className="space-y-2 text-sm">
      <dl className="flex gap-6">
        {KINDS.map(({ key, label }) => {
          const c = countsOf(by_kind, key);
          // What is not owned, in small print; only the counts above zero.
          const others = [
            c.wishlist > 0 && `${c.wishlist} wishlist`,
            c.lent > 0 && `${c.lent} lent`,
            c.preordered > 0 && `${c.preordered} on order`,
          ].filter(Boolean);
          return (
            <div key={key}>
              <dt className="text-xs text-neutral-500">{label}</dt>
              <dd className="text-xl font-semibold">{c.owned}</dd>
              {others.length > 0 && (
                <dd className="text-xs text-neutral-500">
                  {others.join(", ")}
                </dd>
              )}
            </div>
          );
        })}
      </dl>
      {(check > 0 || pay > 0) && (
        <ul className="font-medium text-amber-700">
          {check > 0 && (
            <li>{plural(check, "preorder", "preorders")} to check</li>
          )}
          {pay > 0 && <li>{plural(pay, "payment", "payments")} due</li>}
        </ul>
      )}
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
