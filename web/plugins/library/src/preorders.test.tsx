// Preorders (docs/plugins/ani-colle.md, step 4): the tile's lines, and the one-tap answers
// "Arrived", "Still waiting" and "Paid" on an item, online and offline.
import "fake-indexeddb/auto";
import {
  clearOfflineData,
  type LibraryItemOut,
  listQueue,
  type Summary,
} from "@lifeboard/api-client";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import {
  addDays,
  changesOf,
  localToday,
  oneTapChanges,
  oneTapsFor,
} from "./collectible";
import MobilePage from "./MobilePage";
import { Tile } from "./Tile";
import { fakeLibrary, makeItem, mockApi, renderWithQuery } from "./test-utils";

beforeEach(() => clearOfflineData());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));

const preorder = (over: Partial<LibraryItemOut> = {}) =>
  makeItem({
    id: "f0000000-0000-4000-8000-0000000000aa",
    kind: "figure",
    status: "preordered",
    isbn13: null,
    title: "Preorder figure",
    release: "2027-03",
    attrs: { characters: [], maker: "Good Smile" } as LibraryItemOut["attrs"],
    ...over,
  });
const attrs = (a: Record<string, unknown>) =>
  ({ characters: [], ...a }) as LibraryItemOut["attrs"];

// ---- the tile ----

const summary = (metrics: Record<string, unknown>): Summary => ({
  metrics,
  attention: [],
});

it("the tile shows the counts per kind and what needs a look", () => {
  render(
    <Tile
      summary={summary({
        by_kind: {
          book: { owned: 12, wishlist: 3, lent: 1, preordered: 0 },
          figure: { owned: 5, wishlist: 0, lent: 0, preordered: 2 },
          goods: { owned: 40, wishlist: 0, lent: 0, preordered: 0 },
        },
        preorders_to_check: 2,
        payments_due: 1,
        recent: [],
      })}
    />,
  );
  const kind = (label: string) => screen.getByText(label).parentElement;
  expect(kind("Books")).toHaveTextContent("12");
  expect(kind("Books")).toHaveTextContent("3 wishlist, 1 lent");
  expect(kind("Figures")).toHaveTextContent("5");
  expect(kind("Figures")).toHaveTextContent("2 on order");
  expect(kind("Goods")).toHaveTextContent("40");
  expect(screen.getByText("2 preorders to check")).toBeInTheDocument();
  expect(screen.getByText("1 payment due")).toBeInTheDocument();
});

it("the tile says 1 preorder and 2 payments, and hides a line that is zero", () => {
  const { rerender } = render(
    <Tile summary={summary({ preorders_to_check: 1, payments_due: 0 })} />,
  );
  expect(screen.getByText("1 preorder to check")).toBeInTheDocument();
  expect(screen.queryByText(/payment/)).not.toBeInTheDocument();
  rerender(
    <Tile summary={summary({ preorders_to_check: 0, payments_due: 2 })} />,
  );
  expect(screen.getByText("2 payments due")).toBeInTheDocument();
  expect(screen.queryByText(/preorder/)).not.toBeInTheDocument();
});

it("the tile tolerates missing and odd metrics", () => {
  render(
    <Tile
      summary={summary({ by_kind: { book: "x" }, payments_due: "many" })}
    />,
  );
  expect(screen.getAllByText("0")).toHaveLength(3);
  expect(screen.queryByText(/due/)).not.toBeInTheDocument();
});

// ---- the changes ----

it("addDays and localToday work in whole days", () => {
  expect(addDays("2026-12-21", 14)).toBe("2027-01-04");
  expect(addDays("2028-02-20", 10)).toBe("2028-03-01");
  expect(localToday(new Date(2026, 11, 5, 23, 59))).toBe("2026-12-05");
});

it("the one-tap answers change only what they say", () => {
  const item = preorder({
    attrs: attrs({
      maker: "GSC",
      payment_due: "2027-02-01",
      release_first: "2027-01",
    }),
  });
  expect(oneTapChanges("arrived", item, "2027-03-20")).toEqual({
    status: "owned",
    acquired_at: "2027-03-20",
  });
  expect(oneTapChanges("waiting", item, "2027-03-20")).toEqual({
    attrs: { ...item.attrs, remind_after: "2027-04-03" },
  });
  expect(oneTapChanges("paid", item, "2027-03-20")).toEqual({
    attrs: { ...item.attrs, paid_at: "2027-03-20" },
  });
});

it("which taps an item offers", () => {
  const a = (
    x: Record<string, unknown>,
    status = "preordered",
    kind = "figure",
  ) => oneTapsFor(preorder({ status, kind, attrs: attrs(x) }));
  expect(a({})).toEqual(["arrived", "waiting"]);
  expect(a({ payment_due: "2027-01-01" })).toEqual([
    "arrived",
    "waiting",
    "paid",
  ]);
  expect(a({ payment_due: "2027-01-01", paid_at: "2027-01-02" })).toEqual([
    "arrived",
    "waiting",
  ]);
  // Arrived but never marked paid: only Paid is left.
  expect(a({ payment_due: "2027-01-01" }, "owned")).toEqual(["paid"]);
  expect(a({}, "owned")).toEqual([]);
  expect(a({ payment_due: "2027-01-01" }, "cancelled")).toEqual([]);
  expect(a({ payment_due: "2027-01-01" }, "gone")).toEqual([]);
  // A book keeps no preorder fields.
  expect(a({}, "preordered", "book")).toEqual([]);
});

const edit = (
  edits: Record<string, string>,
  over: Partial<LibraryItemOut> = {},
) =>
  changesOf(
    "figure",
    edits,
    preorder({
      release: "2027-03-15",
      attrs: attrs({ remind_after: "2027-04-01", maker: "GSC" }),
      ...over,
    }),
  ) as { attrs?: Record<string, unknown>; release?: string | null };

it("a slipped release keeps the first date and restarts the reminder", () => {
  const changed = edit({ release: "2027-06-10" });
  expect(changed.release).toBe("2027-06-10");
  expect(changed.attrs).toEqual({
    characters: [],
    maker: "GSC",
    release_first: "2027-03-15",
  });
});

it("the first date given is kept through later slips", () => {
  const changed = edit(
    { release: "2027-09" },
    { attrs: attrs({ release_first: "2027-01", remind_after: "2027-04-01" }) },
  );
  expect(changed.attrs?.release_first).toBe("2027-01");
  expect(changed.attrs).not.toHaveProperty("remind_after");
});

it("clearing the release (delayed, TBD) keeps the first date too", () => {
  const changed = edit({ release: "" });
  expect(changed.release).toBeNull();
  expect(changed.attrs?.release_first).toBe("2027-03-15");
});

it("a release that does not move, or only gains its day, is not a slip", () => {
  expect(edit({ release: "2027-03-15" })).not.toHaveProperty("attrs");
  const refined = edit({ release: "2027-03-20" });
  // same month, different day is a slip; only month to day is not
  expect(refined.attrs?.release_first).toBe("2027-03-15");
  const filled = edit({ release: "2027-03-15" }, { release: "2027-03" });
  expect(filled.attrs ?? {}).not.toHaveProperty("release_first");
  expect(filled.attrs?.remind_after ?? "2027-04-01").toBe("2027-04-01");
  const outside = edit({ release: "2027-04" }, { release: "2027-03" });
  expect(outside.attrs?.release_first).toBe("2027-03");
});

it("an edit of the snooze itself, with the release, is respected", () => {
  const changed = edit({ release: "2027-06-10", remind_after: "2027-07-01" });
  expect(changed.attrs?.remind_after).toBe("2027-07-01");
});

it("a release moved on an item that is not on order is no slip", () => {
  const changed = edit({ release: "2027-06-10" }, { status: "owned" });
  expect(changed.attrs ?? {}).not.toHaveProperty("release_first");
});

// ---- the buttons ----

async function open(item: LibraryItemOut) {
  const server = fakeLibrary([item]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: new RegExp(item.title ?? "") }),
  );
  await screen.findByLabelText("Maker");
  return server;
}

it("Arrived makes it owned today and keeps the rest", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2027, 2, 20, 12) });
  const server = await open(
    preorder({
      price_paid: 9000,
      attrs: attrs({ maker: "GSC", payment_due: "2027-02-01" }),
    }),
  );
  click("Arrived");
  await screen.findByRole("status");
  const body = server.puts().at(-1)?.body;
  expect(body).toMatchObject({
    kind: "figure",
    status: "owned",
    acquired_at: "2027-03-20",
    price_paid: 9000,
    attrs: { maker: "GSC", payment_due: "2027-02-01" },
  });
  expect(
    screen.queryByRole("button", { name: "Arrived" }),
  ).not.toBeInTheDocument();
  // Arriving is not paying.
  expect(screen.getByRole("button", { name: "Paid" })).toBeInTheDocument();
});

it("Still waiting sets the snooze 14 days on", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2027, 2, 20, 12) });
  const server = await open(preorder());
  click("Still waiting");
  await screen.findByRole("status");
  const put = server.puts().at(-1)?.body;
  expect(put).toMatchObject({
    status: "preordered",
    attrs: { maker: "Good Smile", remind_after: "2027-04-03" },
  });
});

it("Paid sets the day, and the button goes", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2027, 2, 20, 12) });
  const server = await open(
    preorder({ attrs: attrs({ maker: "GSC", payment_due: "2027-03-25" }) }),
  );
  click("Paid");
  await screen.findByRole("status");
  expect(server.puts().at(-1)?.body?.attrs).toMatchObject({
    payment_due: "2027-03-25",
    paid_at: "2027-03-20",
  });
  expect(
    screen.queryByRole("button", { name: "Paid" }),
  ).not.toBeInTheDocument();
});

it("an item that is owned and settled, or a book, has no such buttons", async () => {
  await open(preorder({ status: "owned", title: "Settled" }));
  for (const name of ["Arrived", "Still waiting", "Paid"])
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
});

it("the buttons wait while the form has unsaved changes", async () => {
  await open(preorder());
  type("Maker", "Kotobukiya");
  expect(screen.getByRole("button", { name: "Arrived" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Still waiting" })).toBeDisabled();
  expect(screen.getByText(/Save your changes first/)).toBeInTheDocument();
});

it("the phone list can show only what is on order", async () => {
  const server = fakeLibrary([preorder()]);
  renderWithQuery(<MobilePage />);
  await screen.findByRole("button", { name: /Preorder figure/ });
  click("On order");
  expect(screen.getByRole("button", { name: "On order" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await vi.waitFor(() =>
    expect(
      server.calls.some((c) => c.query.get("status") === "preordered"),
    ).toBe(true),
  );
});

// ---- offline ----

const down = () =>
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });

it("offline, a preorder the server has needs a connection, and queues nothing", async () => {
  const server = fakeLibrary([preorder()]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Preorder figure/ }),
  );
  await screen.findByLabelText("Maker");
  expect(server.db.size).toBe(1);
  down();
  click("Arrived");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /needs a connection/,
  );
  expect(await listQueue()).toEqual([]);
});

it("offline, a preorder that is still waiting is changed in the queue", async () => {
  down();
  renderWithQuery(<AddItemSheet />);
  click("Goods");
  click("No JAN");
  await screen.findByLabelText("Title");
  type("Title", "Waiting badge");
  type("Status", "preordered");
  type("Release", "2027-03");
  click("Save");
  await screen.findByRole("status");
  const [before] = await listQueue();
  expect(before.body).toMatchObject({ status: "preordered" });
  cleanup();

  renderWithQuery(<MobilePage />);
  fireEvent.click(await screen.findByRole("button", { name: /Waiting badge/ }));
  click("Arrived");
  expect(await screen.findByRole("status")).toHaveTextContent(
    /Saved on this device/,
  );
  const queue = await listQueue();
  expect(queue).toHaveLength(1); // the same entry, not a second write
  expect(queue[0].id).toBe(before.id);
  expect(queue[0].body).toMatchObject({
    kind: "goods",
    status: "owned",
    acquired_at: localToday(),
  });
});
