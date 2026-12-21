import type { CollectionStats } from "@lifeboard/api-client";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import MobilePage from "./MobilePage";
import Page from "./Page";
import { ExportLinks } from "./Spend";
import { type Call, makeItem, mockApi, renderWithQuery } from "./test-utils";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const group = (name: string, spent: number, owned = 0, preordered = 0) => ({
  name,
  spent,
  owned,
  preordered,
  wishlist: 0,
});

const STATS: CollectionStats = {
  total: group("all", 1234567, 9, 2),
  by_kind: [
    group("book", 500, 2),
    group("figure", 1233567, 6, 2),
    group("goods", 500, 1),
  ],
  by_franchise: [
    group("葬送のフリーレン", 1000000, 4, 1),
    group("(none)", 0, 1),
  ],
  by_year: [group("2025", 15000, 1), group("2026", 1219567, 8, 2)],
  franchises_not_shown: 3,
  unpriced: 4,
};

function serve(stats: CollectionStats | Response = STATS) {
  return mockApi((c: Call) => {
    if (c.path === "/api/library/stats") return stats;
    if (c.path === "/api/library/collections") return { collections: [] };
    if (c.path === "/api/library/items")
      return { items: [makeItem({ title: "Berserk" })] };
    return {};
  });
}

const rowsOf = (title: string) =>
  within(screen.getByRole("region", { name: title }))
    .getAllByRole("row")
    .slice(1)
    .map((r) =>
      within(r)
        .getAllByRole("cell")
        .map((c) => c.textContent),
    );

it.each([
  ["desktop", Page],
  ["phone", MobilePage],
])(
  "the %s page shows the spend by year, franchise and kind",
  async (_, Screen) => {
    const calls = serve();
    renderWithQuery(<Screen />);
    fireEvent.click(screen.getByRole("button", { name: "Spend" }));
    await screen.findByText("¥1,234,567");
    expect(calls.filter((c) => c.path === "/api/library/stats")).toHaveLength(
      1,
    );
    // Newest year first; the numbers are the server's.
    expect(rowsOf("By year")).toEqual([
      ["2026", "¥1,219,567", "8", "2"],
      ["2025", "¥15,000", "1", "0"],
    ]);
    expect(rowsOf("By franchise")[0]).toEqual([
      "葬送のフリーレン",
      "¥1,000,000",
      "4",
      "1",
    ]);
    expect(rowsOf("By kind").map((r) => r[0])).toEqual([
      "Books",
      "Figures",
      "Goods",
    ]);
    expect(
      screen.getByText("4 items have no price and are not counted."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("3 more franchises are not shown."),
    ).toBeInTheDocument();
    // Back to the list.
    fireEvent.click(screen.getByRole("button", { name: "Items" }));
    await screen.findByText("Berserk");
  },
);

it("one unpriced item is said in the singular, none not at all", async () => {
  serve({ ...STATS, unpriced: 1, franchises_not_shown: 0 });
  renderWithQuery(<Page />);
  fireEvent.click(screen.getByRole("button", { name: "Spend" }));
  await screen.findByText("1 item has no price and is not counted.");
  expect(screen.queryByText(/more franchises/)).not.toBeInTheDocument();
  cleanup();
  serve({ ...STATS, unpriced: 0 });
  renderWithQuery(<Page />);
  fireEvent.click(screen.getByRole("button", { name: "Spend" }));
  await screen.findByText("¥1,234,567");
  expect(screen.queryByText(/no price/)).not.toBeInTheDocument();
});

it("offline, the spend says it needs a connection", async () => {
  globalThis.fetch = vi.fn(async () => {
    throw new TypeError("Failed to fetch");
  }) as unknown as typeof fetch;
  renderWithQuery(<MobilePage />);
  fireEvent.click(screen.getByRole("button", { name: "Spend" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Spend needs a connection to the server.",
  );
});

it("a server error is not mistaken for being offline", async () => {
  serve(Response.json({ detail: "boom" }, { status: 500 }));
  renderWithQuery(<Page />);
  fireEvent.click(screen.getByRole("button", { name: "Spend" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not load the spend.",
  );
});

it.each([
  ["desktop", Page],
  ["phone", MobilePage],
])(
  "the %s page offers the CSV and JSON files, in the list and in Spend",
  async (_, Screen) => {
    serve();
    renderWithQuery(<Screen />);
    await screen.findByText("Berserk");
    const href = (name: string) =>
      screen.getByRole("link", { name }).getAttribute("href");
    expect(href("Download CSV")).toBe("/api/library/export?format=csv");
    expect(href("Download JSON")).toBe("/api/library/export?format=json");
    expect(screen.getByRole("link", { name: "Download CSV" })).toHaveAttribute(
      "download",
    );
    fireEvent.click(screen.getByRole("button", { name: "Spend" }));
    await screen.findByText("¥1,234,567");
    expect(href("Download CSV")).toBe("/api/library/export?format=csv");
  },
);

describe("the download links check the session first", () => {
  const assign = vi.fn();
  beforeEach(() => {
    assign.mockReset();
    vi.stubGlobal("location", {
      ...window.location,
      origin: window.location.origin,
      assign,
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("follows the link while the session is good", async () => {
    mockApi((c: Call) => (c.path === "/api/plugins" ? [] : {}));
    renderWithQuery(<ExportLinks />);
    fireEvent.click(screen.getByRole("link", { name: "Download CSV" }));
    await vi.waitFor(() =>
      expect(assign).toHaveBeenCalledWith("/api/library/export?format=csv"),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says so when the session has expired, and does not follow", async () => {
    mockApi((c: Call) =>
      c.path === "/api/plugins"
        ? Response.json({ detail: "no" }, { status: 401 })
        : {},
    );
    renderWithQuery(<ExportLinks />);
    fireEvent.click(screen.getByRole("link", { name: "Download JSON" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your session has expired. Sign in again, then download.",
    );
    expect(assign).not.toHaveBeenCalled();
  });

  it("says so when the server cannot be reached", async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }) as unknown as typeof fetch;
    renderWithQuery(<ExportLinks />);
    fireEvent.click(screen.getByRole("link", { name: "Download CSV" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "needs a connection",
    );
    expect(assign).not.toHaveBeenCalled();
  });
});
