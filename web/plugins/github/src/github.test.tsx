import type {
  GithubItemOut,
  GithubOverview,
  Summary,
} from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Page from "./Page";
import { Tile } from "./Tile";

const NOW = new Date("2026-01-10T12:00:00Z");

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
  return () => vi.useRealTimers();
});

function pr(number: number, over: Partial<GithubItemOut> = {}): GithubItemOut {
  return {
    repo: "octo-tony/garden",
    number,
    title: `Change ${number}`,
    url: `https://github.com/octo-tony/garden/pull/${number}`,
    author: "octo-tony",
    draft: false,
    ci: null,
    created_at: "2026-01-08T12:00:00Z",
    updated_at: "2026-01-10T09:00:00Z",
    ...over,
  };
}

const ok: GithubOverview = {
  status: "ok",
  error: null,
  login: "octo-tony",
  refreshed_at: "2026-01-10T11:55:00Z",
  incomplete: false,
  unreadable_owners: [],
  pull_requests: [],
  review_requests: [],
  assigned_issues: [],
};

function open(answer: Partial<GithubOverview> | Response) {
  globalThis.fetch = vi.fn(async () =>
    answer instanceof Response ? answer : Response.json({ ...ok, ...answer }),
  ) as unknown as typeof fetch;
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <Page />
    </QueryClientProvider>,
  );
}

const section = (name: RegExp) => screen.findByRole("region", { name });

describe("Page", () => {
  it("lists review requests, own PRs with CI, and issues, linking to GitHub", async () => {
    open({
      pull_requests: [
        pr(1, { ci: "failing" }),
        pr(2, { ci: "passing", draft: true }),
        pr(3, { ci: "none" }),
      ],
      review_requests: [pr(4, { author: "friend", title: "<b>Look</b>" })],
      assigned_issues: [
        pr(5, { url: "https://github.com/octo-tony/garden/issues/5" }),
      ],
    });
    const prs = within(await section(/^My open pull requests/));
    const rows = prs.getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("CI failing");
    expect(rows[1]).toHaveTextContent("CI passing");
    expect(rows[1]).toHaveTextContent("Draft");
    expect(rows[2]).not.toHaveTextContent("CI");
    const link = prs.getByRole("link", { name: "Change 1" });
    expect(link).toHaveAttribute(
      "href",
      "https://github.com/octo-tony/garden/pull/1",
    );
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noreferrer");
    const reviews = within(await section(/^Review requests/));
    expect(reviews.getByRole("link", { name: "<b>Look</b>" })).toBeVisible();
    expect(reviews.getByRole("listitem")).toHaveTextContent("friend");
    expect(
      within(await section(/^Assigned issues/)).getByRole("link"),
    ).toHaveAttribute("href", "https://github.com/octo-tony/garden/issues/5");
    expect(screen.getByText("Updated 5 minutes ago.")).toBeVisible();
  });

  it("never links anywhere but github.com", async () => {
    open({
      assigned_issues: [
        pr(1, { url: "javascript:alert(1)" }),
        pr(2, { url: "https://github.com.evil.example/x" }),
      ],
    });
    expect(await screen.findByText("Change 1")).toBeVisible();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("says when a list is empty", async () => {
    open({});
    expect(await section(/^Review requests/)).toHaveTextContent("None.");
  });

  it("explains that it is not set up", async () => {
    open({ status: "not_configured", refreshed_at: null });
    expect(await screen.findByText(/GitHub is not set up/)).toBeVisible();
    expect(screen.getByText("GITHUB_TOKEN")).toBeVisible();
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("waits for the first refresh without claiming that there is nothing", async () => {
    open({ status: "waiting", refreshed_at: null });
    expect(await screen.findByText(/first answer from GitHub/)).toBeVisible();
    expect(screen.queryByText("None.")).toBeNull();
  });

  it.each([
    ["token_rejected", /GitHub refused the token/],
    ["forbidden", /lacks a permission/],
    ["rate_limited", /asked us to wait/],
    ["unreachable", /could not be reached/],
    ["unexpected", /answer this app does not understand/],
  ] as const)(
    "keeps old data on %s and says how old it is",
    async (error, text) => {
      open({
        status: "error",
        error,
        refreshed_at: "2026-01-08T12:00:00Z",
        pull_requests: [pr(1)],
      });
      expect(await screen.findByRole("status")).toHaveTextContent(text);
      expect(screen.getByRole("link", { name: "Change 1" })).toBeVisible();
      expect(screen.getByText("Updated 2 days ago.")).toBeVisible();
    },
  );

  it("shows no lists when no refresh ever worked", async () => {
    open({ status: "error", error: "token_rejected", refreshed_at: null });
    expect(await screen.findByRole("status")).toHaveTextContent(/refused/);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("says what it could not read", async () => {
    open({ incomplete: true, unreadable_owners: ["mechworrior"] });
    expect(
      await screen.findByText(/cannot read the repos of mechworrior/),
    ).toBeVisible();
    expect(screen.getByText(/lists may be incomplete/)).toBeVisible();
  });

  it("does not call a list empty that it could not read", async () => {
    open({ incomplete: true });
    const reviews = await section(/^Review requests/);
    expect(reviews).toHaveTextContent("None found.");
    expect(reviews).not.toHaveTextContent("None.");
  });

  it("names the owners it cannot read even when nothing was ever read", async () => {
    open({
      status: "error",
      error: "forbidden",
      refreshed_at: null,
      unreadable_owners: ["mechworrior", "octo-tony"],
    });
    expect(
      await screen.findByText(/repos of mechworrior and octo-tony/),
    ).toBeVisible();
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("keeps every age right while the data stays the same", async () => {
    vi.useFakeTimers({
      now: NOW,
      toFake: ["Date", "setInterval", "clearInterval"],
    });
    open({ pull_requests: [pr(1)] });
    expect(await screen.findByText("Updated 5 minutes ago.")).toBeVisible();
    expect(screen.getByText("updated 3 hours ago")).toBeVisible();
    act(() => vi.advanceTimersByTime(5 * 3_600_000));
    expect(screen.getByText("Updated 5 hours ago.")).toBeVisible();
    expect(screen.getByText("updated 8 hours ago")).toBeVisible();
  });

  it("offers a retry when the server does not answer", async () => {
    open(Response.json({}, { status: 500 }));
    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
  });
});

describe("Tile", () => {
  const tile = (metrics: Summary["metrics"]) =>
    render(<Tile summary={{ metrics, attention: [] }} />);
  const counts = {
    status: "ok",
    error: null,
    refreshed_at: "2026-01-10T11:55:00+00:00",
    open_prs: 3,
    failing_prs: 1,
    review_requests: 2,
    assigned_issues: 4,
  };

  it("shows the counts and their age", () => {
    const { container } = tile(counts);
    expect(container).toHaveTextContent("Open PRs3");
    expect(container).toHaveTextContent("Reviews2");
    expect(container).toHaveTextContent("Issues4");
    expect(container).toHaveTextContent("1 PR with failing CI");
    expect(container).toHaveTextContent("Updated 5 minutes ago.");
  });

  it("keeps its age right while the summary stays the same", () => {
    vi.useFakeTimers({
      now: NOW,
      toFake: ["Date", "setInterval", "clearInterval"],
    });
    const { container, unmount } = tile(counts);
    act(() => vi.advanceTimersByTime(60_000));
    expect(container).toHaveTextContent("Updated 6 minutes ago.");
    act(() => vi.advanceTimersByTime(5 * 3_600_000));
    expect(container).toHaveTextContent("Updated 5 hours ago.");
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("warns that the counts may be incomplete", () => {
    const { container } = tile({ ...counts, incomplete: true });
    expect(container).toHaveTextContent("Open PRs3");
    expect(container).toHaveTextContent("GitHub did not send everything.");
  });

  it("names the owners it cannot read", () => {
    const { container } = tile({
      ...counts,
      incomplete: true,
      unreadable_owners: ["mechworrior"],
    });
    expect(container).toHaveTextContent(
      "The token cannot read the repos of mechworrior.",
    );
  });

  it("shows no counts when they are unknown, not zeros", () => {
    const { container } = tile({
      ...counts,
      status: "error",
      error: "forbidden",
      unreadable_owners: ["mechworrior", "octo-tony"],
      open_prs: null,
      failing_prs: null,
      review_requests: null,
      assigned_issues: null,
    });
    expect(container).not.toHaveTextContent("Open PRs");
    expect(container).not.toHaveTextContent("0");
    expect(container).toHaveTextContent("mechworrior and octo-tony");
    expect(container).toHaveTextContent("Updated 5 minutes ago.");
  });

  it("says when it is not set up, with no counts", () => {
    const { container } = tile({ status: "not_configured", open_prs: null });
    expect(container).toHaveTextContent(/^Not set up\./);
  });

  it("flags a failed refresh next to the old counts", () => {
    const { container } = tile({
      ...counts,
      status: "error",
      error: "token_rejected",
    });
    expect(container).toHaveTextContent("Open PRs3");
    expect(container).toHaveTextContent("GitHub refused the token.");
  });

  it("survives metrics it does not know", () => {
    const { container } = tile({
      status: 5,
      refreshed_at: {},
      error: "new",
      unreadable_owners: [1, {}],
      incomplete: "x",
    });
    expect(container).toHaveTextContent(/^No data yet\.$/);
  });
});
