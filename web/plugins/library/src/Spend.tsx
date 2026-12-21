import {
  type CollectionStats,
  isUnreachable,
  type StatsGroup,
  unwrap,
} from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";
import { type MouseEvent, useState } from "react";
import { api } from "./items";
import { secondaryBtn } from "./ui";

export const yen = (n: number) => `¥${n.toLocaleString("en-US")}`;

const FORMATS = [
  { format: "csv", label: "Download CSV" },
  { format: "json", label: "Download JSON" },
] as const;

/** Links, so the browser saves the file the server names, with the session cookie. A click first
 * asks the server for something cheap that needs a session: an expired one would make the browser
 * cancel the download without a word, so that case gets a message instead. */
export function ExportLinks() {
  const [problem, setProblem] = useState<string | null>(null);
  const follow = async (e: MouseEvent<HTMLAnchorElement>, href: string) => {
    e.preventDefault();
    setProblem(null);
    const check = await api()
      .GET("/api/plugins")
      .then(
        (r) => r.response.status,
        () => 0,
      );
    if (check === 401) {
      setProblem("Your session has expired. Sign in again, then download.");
    } else if (check === 0) {
      setProblem("The download needs a connection to the server.");
    } else {
      window.location.assign(href);
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      {FORMATS.map(({ format, label }) => {
        const href = `/api/library/export?format=${format}`;
        return (
          <a
            key={format}
            href={href}
            download
            onClick={(e) => follow(e, href)}
            className={secondaryBtn}
          >
            {label}
          </a>
        );
      })}
      <span className="text-xs text-neutral-500">
        Every item and collection; needs a connection.
      </span>
      {problem && (
        <p role="alert" className="w-full text-sm text-red-700">
          {problem}
        </p>
      )}
    </div>
  );
}

// The same numbers as the agent's library_collection_stats. Computed by the server, so not
// available offline.
export function useStats() {
  return useQuery({
    queryKey: ["library", "stats"],
    networkMode: "always", // offline: fail now and say so
    retry: false,
    queryFn: async (): Promise<CollectionStats> =>
      unwrap(await api().GET("/api/library/stats")),
  });
}

function Table({
  title,
  label,
  groups,
}: {
  title: string;
  label: string;
  groups: StatsGroup[];
}) {
  return (
    <section aria-label={title} className="space-y-1">
      <h3 className="font-semibold">{title}</h3>
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-neutral-500">
          <tr>
            <th className="py-1">{label}</th>
            <th className="text-right">Spent</th>
            <th className="text-right">Owned</th>
            <th className="text-right">On order</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((g) => (
            <tr key={g.name} className="border-t">
              <td className="py-1">{g.name}</td>
              <td className="text-right tabular-nums">{yen(g.spent)}</td>
              <td className="text-right tabular-nums">{g.owned}</td>
              <td className="text-right tabular-nums">{g.preordered}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const KIND_NAME: Record<string, string> = {
  book: "Books",
  figure: "Figures",
  goods: "Goods",
};

export type Section = "items" | "spend";

// Items or Spend; the page shows one at a time.
export function SectionSwitch({
  section,
  onSection,
}: {
  section: Section;
  onSection: (section: Section) => void;
}) {
  return (
    <fieldset aria-label="Show" className="flex gap-1">
      {(["items", "spend"] as const).map((value) => (
        <button
          key={value}
          type="button"
          aria-pressed={section === value}
          className={`${secondaryBtn} ${section === value ? "bg-neutral-100 font-semibold" : ""}`}
          onClick={() => onSection(value)}
        >
          {value === "items" ? "Items" : "Spend"}
        </button>
      ))}
    </fieldset>
  );
}

export function Spend() {
  const stats = useStats();
  if (stats.isPending) return <p>Loading...</p>;
  if (stats.isError)
    return (
      <p role="alert">
        {isUnreachable(stats.error)
          ? "Spend needs a connection to the server."
          : "Could not load the spend."}
      </p>
    );
  const s = stats.data;
  return (
    <div className="space-y-4">
      <p className="text-lg">
        Spent in total <strong>{yen(s.total.spent)}</strong>
      </p>
      {s.unpriced > 0 && (
        <p className="text-sm">
          {s.unpriced} {s.unpriced === 1 ? "item has" : "items have"} no price
          and {s.unpriced === 1 ? "is" : "are"} not counted.
        </p>
      )}
      <Table title="By year" label="Year" groups={[...s.by_year].reverse()} />
      <Table title="By franchise" label="Franchise" groups={s.by_franchise} />
      {s.franchises_not_shown > 0 && (
        <p className="text-sm">
          {s.franchises_not_shown} more franchises are not shown.
        </p>
      )}
      <Table
        title="By kind"
        label="Kind"
        groups={s.by_kind.map((g) => ({
          ...g,
          name: KIND_NAME[g.name] ?? g.name,
        }))}
      />
      <p className="text-xs text-neutral-500">
        Yen paid for what is owned, lent, on order, gone, or a cancelled order
        (a lost deposit); wishes are not counted. A year is when it was
        acquired, else ordered, else added.
      </p>
    </div>
  );
}
