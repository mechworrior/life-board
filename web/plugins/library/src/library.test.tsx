import type { Summary } from "@lifeboard/api-client";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import CheckOwnedSheet from "./CheckOwnedSheet";
import MobilePage from "./MobilePage";
import Page from "./Page";
import { Tile } from "./Tile";
import { type Call, makeItem, mockApi, renderWithQuery } from "./test-utils";

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const puts = (calls: Call[]) => calls.filter((c) => c.method === "PUT");
const lastPut = (calls: Call[]) => puts(calls).at(-1) as Call;

it("Tile shows the counts and up to three recent titles", () => {
  const summary: Summary = {
    metrics: {
      owned: 12,
      wishlist: 3,
      lent: 1,
      recent: [
        { id: "a", title: "One", series_index: "2" },
        { id: "b", title: "Two", series_index: null },
        { id: "c", title: "Three", series_index: null },
        { id: "d", title: "Four", series_index: null },
      ],
    },
    attention: [],
  };
  render(<Tile summary={summary} />);
  expect(screen.getByText("12")).toBeInTheDocument();
  expect(screen.getByText("3")).toBeInTheDocument();
  expect(screen.getByText("One 2")).toBeInTheDocument();
  expect(screen.getByText("Three")).toBeInTheDocument();
  expect(screen.queryByText("Four")).not.toBeInTheDocument();
});

it("Tile tolerates missing metrics", () => {
  render(<Tile summary={{ metrics: {}, attention: [] }} />);
  expect(screen.getAllByText("0")).toHaveLength(3);
});

function listHandler(items = [makeItem({ title: "Berserk" })]) {
  return (c: Call) => {
    if (c.path === "/api/library/collections")
      return { collections: [{ id: "c1", name: "Manga" }] };
    if (c.path === "/api/library/items" && c.method === "GET") return { items };
    return makeItem({ title: "Berserk" });
  };
}

it("Page search and filters are sent as query params", async () => {
  const calls = mockApi(listHandler());
  renderWithQuery(<Page />);
  await screen.findByText("Berserk");
  fireEvent.change(screen.getByLabelText("Search"), {
    target: { value: "bers" },
  });
  fireEvent.change(screen.getByLabelText("Status"), {
    target: { value: "lent" },
  });
  await screen.findByRole("option", { name: "Manga" });
  fireEvent.change(screen.getByLabelText("Collection"), {
    target: { value: "c1" },
  });
  await waitFor(() => {
    const last = calls.filter((c) => c.path === "/api/library/items").at(-1);
    expect(last?.query.get("q")).toBe("bers");
    expect(last?.query.get("status")).toBe("lent");
    expect(last?.query.get("collection_id")).toBe("c1");
  });
});

it("Page remembers the grid view and falls back to a title card", async () => {
  mockApi(listHandler());
  renderWithQuery(<Page />);
  await screen.findByText("Berserk");
  fireEvent.click(screen.getByLabelText("Cover grid view"));
  expect(localStorage.getItem("library.view")).toBe("grid");
  const img = await screen.findByRole("img", { name: "Berserk" });
  expect(img).toHaveAttribute("loading", "lazy");
  expect(img).toHaveAttribute(
    "src",
    "https://ndlsearch.ndl.go.jp/thumbnail/9784088820002.jpg",
  );
  fireEvent.error(img);
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
  expect(screen.getByText("Berserk")).toBeInTheDocument();
});

it("Page shows an error state", async () => {
  globalThis.fetch = vi.fn(async () =>
    Response.json({}, { status: 500 }),
  ) as unknown as typeof fetch;
  renderWithQuery(<Page />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
});

it("detail shows looked-up values muted with a hint, my values win", async () => {
  const item = makeItem({
    title: "My title",
    metadata: { title: "NDL title", subtitle: "NDL sub" },
    metadata_pending: false,
  });
  mockApi(listHandler([item]));
  renderWithQuery(<Page />);
  fireEvent.click(await screen.findByText("My title"));
  const dialog = await screen.findByRole("dialog", { name: "Item details" });
  expect(dialog).toHaveTextContent("from NDL");
  const subtitle = screen.getByLabelText(/Subtitle/);
  expect(subtitle).toHaveValue("");
  expect(subtitle).toHaveAttribute("placeholder", "NDL sub");
  expect(subtitle.className).toContain("placeholder:text-neutral-500");
  expect(screen.getByLabelText("Title")).toHaveValue("My title");
});

it("detail notes pending metadata", async () => {
  mockApi(listHandler([makeItem({ title: "X", metadata_pending: true })]));
  renderWithQuery(<Page />);
  fireEvent.click(await screen.findByText("X"));
  expect(
    await screen.findByText(/details pending \(NDL has no record yet\)/i),
  ).toBeInTheDocument();
});

it("detail save PUTs my fields with updated_at and no metadata", async () => {
  const item = makeItem({ title: "Berserk", metadata: { subtitle: "NDL" } });
  const calls = mockApi(listHandler([item]));
  renderWithQuery(<Page />);
  fireEvent.click(await screen.findByText("Berserk"));
  fireEvent.change(await screen.findByLabelText("Location"), {
    target: { value: "Shelf 2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(puts(calls)).toHaveLength(1));
  const put = lastPut(calls);
  expect(put.path).toBe(`/api/library/items/${item.id}`);
  expect(put.body?.location).toBe("Shelf 2");
  expect(put.body?.title).toBe("Berserk");
  expect(put.body?.subtitle).toBeNull(); // looked-up value not copied
  expect(put.body).not.toHaveProperty("metadata");
  expect(put.body).not.toHaveProperty("id");
  expect(put.body?.updated_at).toEqual(expect.any(String));
  expect(put.body?.updated_at).not.toBe(item.updated_at);
  expect(put.body?.deleted_at).toBeNull();
});

it("detail delete PUTs deleted_at after a confirm", async () => {
  const calls = mockApi(listHandler());
  renderWithQuery(<Page />);
  fireEvent.click(await screen.findByText("Berserk"));
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
  expect(puts(calls)).toHaveLength(0);
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(puts(calls)).toHaveLength(1));
  expect(lastPut(calls).body?.deleted_at).toEqual(expect.any(String));
});

it("MobilePage focuses search and opens the detail panel", async () => {
  mockApi(listHandler([makeItem({ title: "Berserk", series: "Berserk" })]));
  renderWithQuery(<MobilePage />);
  expect(screen.getByLabelText("Search")).toHaveFocus();
  fireEvent.click(await screen.findByText("Owned"));
  expect(await screen.findByRole("button", { name: "Save" })).toBeVisible();
});

const found = {
  status: "found",
  isbn13: "9784088820002",
  source: "ndl",
  fields: {
    title: "NDL Title",
    series: "NDL Series",
    creators: [{ name: "Author A" }],
    attrs: {},
  },
};

function addHandler(lookup: unknown, verdict = "not_found") {
  return (c: Call) => {
    if (c.path === "/api/library/lookup") return lookup;
    if (c.path === "/api/library/check-owned") return { verdict, items: [] };
    return makeItem();
  };
}

async function enterIsbn(value = "978-4-08-882000-2") {
  fireEvent.change(screen.getByLabelText("ISBN"), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Look up" }));
}

it("AddItemSheet shows lookups as placeholders and saves only edits", async () => {
  const calls = mockApi(addHandler(found));
  renderWithQuery(<AddItemSheet />);
  await enterIsbn();
  const title = await screen.findByLabelText("Title");
  expect(title).toHaveValue("");
  expect(title).toHaveAttribute("placeholder", "NDL Title");
  expect(screen.getByLabelText("Creators")).toHaveAttribute(
    "placeholder",
    "Author A",
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Location"), {
    target: { value: "Desk" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText(/Saved: NDL Title/);
  const put = lastPut(calls);
  expect(put.body).toMatchObject({
    title: null,
    series: null,
    creators: [],
    location: "Desk",
    status: "owned",
    isbn13: "9784088820002",
  });
  expect(put.body).not.toHaveProperty("metadata");
  expect(put.path).toMatch(/\/api\/library\/items\/[0-9a-f-]{36}$/);
  fireEvent.click(screen.getByRole("button", { name: "Add another" }));
  expect(screen.getByLabelText("ISBN")).toHaveValue("");
});

it("AddItemSheet warns about duplicates", async () => {
  mockApi(addHandler(found, "owned"));
  renderWithQuery(<AddItemSheet />);
  await enterIsbn();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "already own this book",
  );
});

it("AddItemSheet allows manual entry when NDL has no record", async () => {
  const calls = mockApi(
    addHandler({ status: "not_found", isbn13: "9784088820002", source: "ndl" }),
  );
  renderWithQuery(<AddItemSheet />);
  await enterIsbn();
  expect(await screen.findByText(/no record of this ISBN/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Title"), {
    target: { value: "Typed" },
  });
  fireEvent.change(screen.getByLabelText("Creators"), {
    target: { value: "A, B" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText(/Saved: Typed/);
  expect(lastPut(calls).body).toMatchObject({
    title: "Typed",
    creators: [{ name: "A" }, { name: "B" }],
  });
});

it("AddItemSheet works with no ISBN", async () => {
  const calls = mockApi(() => makeItem());
  renderWithQuery(<AddItemSheet />);
  fireEvent.click(screen.getByRole("button", { name: "No ISBN" }));
  fireEvent.change(screen.getByLabelText("Title"), {
    target: { value: "Handmade" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText(/Saved: Handmade/);
  expect(lastPut(calls).body?.isbn13).toBeNull();
  expect(calls.some((c) => c.path === "/api/library/lookup")).toBe(false);
});

it("AddItemSheet rejects an invalid ISBN without calling the API", async () => {
  const calls = mockApi(() => ({}));
  renderWithQuery(<AddItemSheet />);
  await enterIsbn("nope");
  expect(screen.getByRole("alert")).toHaveTextContent("10 or 13 digit");
  expect(calls).toHaveLength(0);
});

async function check(value: string, verdict = "owned") {
  const calls = mockApi(() => ({
    verdict,
    items: [
      makeItem({ title: "Berserk", series: "Berserk", series_index: "1" }),
    ],
  }));
  renderWithQuery(<CheckOwnedSheet />);
  fireEvent.change(screen.getByLabelText("ISBN or title"), {
    target: { value },
  });
  fireEvent.click(screen.getByRole("button", { name: "Check" }));
  await screen.findByRole("status");
  return calls;
}

it("CheckOwnedSheet sends isbn for an ISBN and shows the verdict", async () => {
  const calls = await check("978-4-08-882000-2");
  expect(calls[0]?.path).toBe("/api/library/check-owned");
  expect(calls[0]?.query.get("isbn")).toBe("9784088820002");
  expect(calls[0]?.query.get("title")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Already owned");
  expect(screen.getByText("Berserk")).toBeInTheDocument();
});

it("CheckOwnedSheet sends title otherwise", async () => {
  const calls = await check("Berserk", "different_edition");
  expect(calls[0]?.query.get("title")).toBe("Berserk");
  expect(calls[0]?.query.get("isbn")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent(
    "You own a different edition",
  );
});
