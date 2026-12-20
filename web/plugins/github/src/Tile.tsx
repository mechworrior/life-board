import type { Summary } from "@lifeboard/api-client";
import { Ago } from "./Ago";
import { ERRORS } from "./lib";

function Count({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <dt className="text-xs text-neutral-500">{label}</dt>
      <dd className="text-xl font-semibold">{value}</dd>
    </div>
  );
}

// Metrics are untyped JSON: read only what has the expected shape.
export function Tile({ summary }: { summary: Summary }) {
  const m = summary.metrics;
  if (m.status === "not_configured")
    return (
      <p className="text-sm">Not set up. The server has no GITHUB_TOKEN.</p>
    );
  const problem = Object.entries(ERRORS).find(([kind]) => kind === m.error);
  const failing = typeof m.failing_prs === "number" ? m.failing_prs : 0;
  const updated = typeof m.refreshed_at === "string" ? m.refreshed_at : null;
  const owners = Array.isArray(m.unreadable_owners)
    ? m.unreadable_owners.filter((o) => typeof o === "string")
    : [];
  return (
    <div className="space-y-2 text-sm">
      {updated &&
        typeof m.open_prs === "number" &&
        typeof m.review_requests === "number" &&
        typeof m.assigned_issues === "number" && (
          <dl className="flex gap-6">
            <Count label="Open PRs" value={m.open_prs} />
            <Count label="Reviews" value={m.review_requests} />
            <Count label="Issues" value={m.assigned_issues} />
          </dl>
        )}
      {!updated && <p>No data yet.</p>}
      {failing > 0 && (
        <p className="text-xs text-destructive">
          {failing} {failing === 1 ? "PR" : "PRs"} with failing CI
        </p>
      )}
      {problem && <p className="text-xs">{problem[1][0]}</p>}
      {owners.length > 0 ? (
        <p className="text-xs">
          The token cannot read the repos of {owners.join(" and ")}.
        </p>
      ) : (
        m.incomplete === true && (
          <p className="text-xs">GitHub did not send everything.</p>
        )
      )}
      {updated && (
        <p className="text-xs text-neutral-600">
          Updated <Ago iso={updated} />.
        </p>
      )}
    </div>
  );
}
