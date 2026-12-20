import type { GithubItemOut, GithubOverview } from "@lifeboard/api-client";
import {
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleX,
  type LucideIcon,
} from "lucide-react";
import type { ReactNode } from "react";
import { Ago } from "./Ago";
import { useOverview } from "./api";
import { ERRORS } from "./lib";

type Ci = NonNullable<GithubItemOut["ci"]>;

const CI: Record<Ci, [LucideIcon, text: string, color: string] | null> = {
  failing: [CircleX, "CI failing", "text-destructive"],
  passing: [CircleCheck, "CI passing", "text-green-700"],
  pending: [CircleDashed, "CI running", "text-amber-700"],
  unknown: [CircleHelp, "CI unknown", "text-foreground/60"],
  none: null,
};

function CiState({ ci }: { ci: GithubItemOut["ci"] }) {
  const state = ci && CI[ci];
  if (!state) return null;
  const [Icon, text, color] = state;
  return (
    <span className={`inline-flex items-center gap-1 font-medium ${color}`}>
      <Icon className="size-3.5" aria-hidden="true" />
      {text}
    </span>
  );
}

function Title({ item }: { item: GithubItemOut }) {
  const cls = "text-sm font-medium break-words";
  if (!item.url.startsWith("https://github.com/"))
    return <span className={cls}>{item.title}</span>;
  return (
    <a
      href={item.url}
      target="_blank"
      rel="noreferrer"
      // Stretched over the row, so the whole row is the link.
      className={`${cls} after:absolute after:inset-0`}
    >
      {item.title}
    </a>
  );
}

function Row({ item, author }: { item: GithubItemOut; author: boolean }) {
  return (
    <li className="relative space-y-1 p-3 transition-colors hover:bg-accent">
      <div className="flex flex-wrap items-center gap-2">
        <Title item={item} />
        {item.draft && (
          <span className="rounded-full border px-2 py-0.5 text-xs">Draft</span>
        )}
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-foreground/60">
        <CiState ci={item.ci} />
        <span className="break-all">
          {item.repo} #{item.number}
        </span>
        {author && <span>by {item.author}</span>}
        <span>
          updated <Ago iso={item.updated_at} />
        </span>
      </p>
    </li>
  );
}

function Section({
  title,
  items,
  partial,
  author = false,
}: {
  title: string;
  items: GithubItemOut[];
  partial: boolean; // there may be more than what is here
  author?: boolean;
}) {
  return (
    <section aria-label={title} className="space-y-2">
      <h3 className="font-semibold">
        {title}{" "}
        <span className="font-normal text-foreground/60">{items.length}</span>
      </h3>
      {items.length === 0 ? (
        <p className="text-sm text-foreground/60">
          {partial ? "None found." : "None."}
        </p>
      ) : (
        <ul className="divide-y overflow-hidden rounded-lg border">
          {items.map((i) => (
            <Row key={`${i.repo}#${i.number}`} item={i} author={author} />
          ))}
        </ul>
      )}
    </section>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <div
      role="status"
      className="rounded-lg border border-amber-500 p-3 text-sm"
    >
      {children}
    </div>
  );
}

function Problem({ data }: { data: GithubOverview }) {
  const known = data.error && ERRORS[data.error];
  if (!known) return null;
  const [problem, advice] = known;
  return (
    <Notice>
      <strong className="font-medium">{problem}</strong> {advice}
    </Notice>
  );
}

function Content({ data }: { data: GithubOverview }) {
  if (data.status === "not_configured")
    return (
      <p className="text-sm">
        GitHub is not set up. Set <code>GITHUB_TOKEN</code> on the server and
        restart it. docs/OPERATIONS.md says how to make the token.
      </p>
    );
  if (data.status === "waiting")
    return (
      <p className="text-sm">
        Waiting for the first answer from GitHub. This can take a minute.
      </p>
    );
  const partial = data.incomplete || data.unreadable_owners.length > 0;
  return (
    <>
      <Problem data={data} />
      {data.unreadable_owners.length > 0 && (
        <p className="text-sm">
          The token cannot read the repos of{" "}
          {data.unreadable_owners.join(" and ")}. Items there may be missing or
          out of date.
        </p>
      )}
      {data.refreshed_at && (
        <>
          <p className="text-xs text-foreground/60">
            Updated <Ago iso={data.refreshed_at} />.
          </p>
          {data.incomplete && (
            <p className="text-sm">
              GitHub did not send everything. These lists may be incomplete, or
              still show something that is closed.
            </p>
          )}
          <Section
            title="Review requests"
            items={data.review_requests}
            partial={partial}
            author
          />
          <Section
            title="My open pull requests"
            items={data.pull_requests}
            partial={partial}
          />
          <Section
            title="Assigned issues"
            items={data.assigned_issues}
            partial={partial}
            author
          />
        </>
      )}
    </>
  );
}

export default function Page() {
  const { data, isPending, refetch } = useOverview();
  return (
    <div className="max-w-4xl space-y-6">
      <h2 className="text-xl font-semibold">GitHub</h2>
      {data ? (
        <Content data={data} />
      ) : isPending ? (
        <p className="text-sm">Loading...</p>
      ) : (
        <div className="space-y-2 text-sm">
          <p>Could not load this page from the server.</p>
          <button
            type="button"
            className="rounded-md border px-4 py-2"
            onClick={() => void refetch()}
          >
            Retry
          </button>
        </div>
      )}
    </div>
  );
}
