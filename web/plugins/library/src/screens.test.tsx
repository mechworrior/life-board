// Figures and goods on the screens (docs/plugins/ani-colle.md, step 3): the kind filter, the add
// flow per kind, scanning, splitting a row, and "Do I own this?" by JAN, also offline.
import "fake-indexeddb/auto";
import {
  clearOfflineData,
  type LibraryItemOut,
  listQueue,
  updateCopy,
} from "@lifeboard/api-client";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import CheckOwnedSheet from "./CheckOwnedSheet";
import { loadDecoder } from "./decoder";
import { splitOff } from "./lib";
import MobilePage from "./MobilePage";
import Page from "./Page";
import { fakeLibrary, makeItem, mockApi, renderWithQuery } from "./test-utils";

vi.mock("./decoder", async (original) => ({
  ...(await original<typeof import("./decoder")>()),
  loadDecoder: vi.fn(),
}));

beforeEach(() => clearOfflineData());
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const JAN = "4900000000023";
const JAN2 = "4900000000030";
const ISBN = "9784088820002";

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const kindButton = (name: string) =>
  within(screen.getByRole("group", { name: "Kind" })).getByRole("button", {
    name,
  });

// attrs as the server sends them: every collectible's has its characters
const withAttrs = (attrs: Record<string, unknown>) =>
  ({ characters: [], ...attrs }) as LibraryItemOut["attrs"];

const figure = (over: Partial<LibraryItemOut> = {}) =>
  makeItem({
    id: "f0000000-0000-4000-8000-000000000001",
    kind: "figure",
    isbn13: null,
    title: "フリーレン 1/7",
    franchise: "葬送のフリーレン",
    jan: JAN,
    attrs: withAttrs({ maker: "Good Smile", line: "POP UP PARADE" }),
    ...over,
  });
const goods = (over: Partial<LibraryItemOut> = {}) =>
  makeItem({
    id: "90000000-0000-4000-8000-000000000001",
    kind: "goods",
    isbn13: null,
    title: "缶バッジ",
    franchise: "ぼっち・ざ・ろっく！",
    attrs: withAttrs({ type: "can badge" }),
    ...over,
  });
const book = (over: Partial<LibraryItemOut> = {}) =>
  makeItem({
    id: "b0000000-0000-4000-8000-000000000001",
    title: "ONE PIECE 1",
    ...over,
  });

// ---- the list ----

it("the page asks for the kind and Books leave out figures and goods", async () => {
  const server = fakeLibrary([book(), figure(), goods()]);
  renderWithQuery(<Page />);
  expect(await screen.findByText("ONE PIECE 1")).toBeInTheDocument();
  expect(screen.getByText("フリーレン 1/7")).toBeInTheDocument();
  expect(screen.getByText("缶バッジ")).toBeInTheDocument();

  fireEvent.click(kindButton("Books"));
  expect(await screen.findByText("ONE PIECE 1")).toBeInTheDocument();
  expect(screen.queryByText("フリーレン 1/7")).not.toBeInTheDocument();
  expect(screen.queryByText("缶バッジ")).not.toBeInTheDocument();
  const kinds = server.calls
    .filter((c) => c.path === "/api/library/items" && c.method === "GET")
    .map((c) => c.query.get("kind"));
  expect(kinds).toContain("book");
});

it("figures are grouped by franchise or by line", async () => {
  fakeLibrary([
    figure(),
    figure({
      id: "f0000000-0000-4000-8000-000000000002",
      title: "フェルン 1/7",
      attrs: withAttrs({ line: "Nendoroid" }),
    }),
    figure({
      id: "f0000000-0000-4000-8000-000000000003",
      title: "名無し",
      franchise: null,
      attrs: withAttrs({}),
    }),
  ]);
  renderWithQuery(<Page />);
  fireEvent.click(kindButton("Figures"));
  const heading = await screen.findByRole("heading", {
    name: "葬送のフリーレン",
  });
  expect(heading).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "No franchise" })).toBeVisible();
  fireEvent.change(screen.getByLabelText("Group by"), {
    target: { value: "line" },
  });
  expect(screen.getByRole("heading", { name: "Nendoroid" })).toBeVisible();
  expect(screen.getByRole("heading", { name: "POP UP PARADE" })).toBeVisible();
  expect(screen.getByRole("heading", { name: "No line" })).toBeVisible();
});

it("goods are grouped by type when grouped by line", async () => {
  fakeLibrary([goods()]);
  renderWithQuery(<Page />);
  fireEvent.click(kindButton("Goods"));
  await screen.findByRole("heading", { name: "ぼっち・ざ・ろっく！" });
  fireEvent.change(screen.getByLabelText("Group by"), {
    target: { value: "line" },
  });
  expect(screen.getByRole("heading", { name: "can badge" })).toBeVisible();
});

it("the phone list has the same filter, and Books are listed as before", async () => {
  fakeLibrary([book(), figure()]);
  renderWithQuery(<MobilePage />);
  await screen.findByText("フリーレン 1/7");
  fireEvent.click(kindButton("Books"));
  expect(await screen.findByText("ONE PIECE 1")).toBeInTheDocument();
  expect(screen.queryByText("フリーレン 1/7")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading")).not.toBeInTheDocument();
});

it("offline, Books leave out figures and goods from the copy too", async () => {
  await updateCopy("library/items", {
    put: [book(), figure(), goods()],
    remove: [],
    cursor: undefined,
    syncedAt: new Date().toISOString(),
  });
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  renderWithQuery(<Page />);
  await screen.findByText("フリーレン 1/7");
  fireEvent.click(kindButton("Books"));
  expect(await screen.findByText("ONE PIECE 1")).toBeInTheDocument();
  expect(screen.queryByText("フリーレン 1/7")).not.toBeInTheDocument();
  fireEvent.click(kindButton("Goods"));
  await screen.findByText("缶バッジ");
  expect(screen.queryByText("ONE PIECE 1")).not.toBeInTheDocument();
});

// ---- adding ----

it("adding a figure: the kind first, then the JAN, then its fields", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  type("JAN", JAN);
  click("Continue");
  await screen.findByLabelText("Title");
  expect(screen.getByText(/JAN 4900000000023/)).toBeInTheDocument();
  type("Title", "フリーレン 1/7");
  type("Franchise", "葬送のフリーレン");
  type("Maker", "Good Smile");
  type("Line", "POP UP PARADE");
  type("Scale", "1/7");
  type("Characters", "フリーレン\nフェルン");
  type("Price paid (yen)", "14300");
  type("Quantity", "2");
  type("Release", "2027-03");
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Saved: フリーレン 1/7",
  );
  const [put] = server.puts();
  expect(put.body).toMatchObject({
    kind: "figure",
    status: "owned",
    title: "フリーレン 1/7",
    franchise: "葬送のフリーレン",
    jan: JAN,
    quantity: 2,
    price_paid: 14300,
    release: "2027-03",
    attrs: {
      maker: "Good Smile",
      line: "POP UP PARADE",
      scale: "1/7",
      characters: ["フリーレン", "フェルン"],
    },
  });
  // The book fields are not in a figure's form
  expect(screen.queryByLabelText("Volume")).not.toBeInTheDocument();
});

it("adding goods: its type, a blind box, and the preorder fields only for a preorder", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Goods");
  click("No JAN");
  await screen.findByLabelText("Title");
  expect(screen.getByText(/no JAN/)).toBeInTheDocument();
  expect(screen.queryByLabelText("Payment due")).not.toBeInTheDocument();
  type("Title", "缶バッジ");
  type("Type", "can badge");
  fireEvent.click(screen.getByLabelText(/Blind box/));
  type("Pieces in the set", "6");
  type("Status", "preordered");
  type("Payment due", "2027-02-20");
  type("Deposit (yen)", "1000");
  click("Save");
  await screen.findByRole("status");
  const [put] = server.puts();
  expect(put.body).toMatchObject({
    kind: "goods",
    status: "preordered",
    jan: null,
    attrs: {
      type: "can badge",
      blind: true,
      set_of: 6,
      payment_due: "2027-02-20",
      deposit: 1000,
    },
  });
});

it("a figure form refuses a bad number, release and title before sending", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  click("No JAN");
  await screen.findByLabelText("Title");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter a title.");
  type("Title", "x");
  type("Price paid (yen)", "12.5");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(/whole number/);
  type("Price paid (yen)", "");
  type("Release", "2027 spring");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(/Release:/);
  expect(server.puts()).toHaveLength(0);
});

it("a JAN needs 8 or 13 digits and a valid check digit", async () => {
  fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Goods");
  type("JAN", "4900000000024");
  click("Continue");
  expect(await screen.findByRole("alert")).toHaveTextContent(/check digit/);
  type("JAN", "12345");
  click("Continue");
  expect(await screen.findByRole("alert")).toHaveTextContent(/8 or 13 digit/);
  type("JAN", "49123456"); // typed: eight digits are never scanned
  click("Continue");
  await screen.findByLabelText("Title");
  expect(screen.getByText(/JAN 49123456/)).toBeInTheDocument();
});

it("a JAN already in the library warns, with the edition and release of the row", async () => {
  fakeLibrary();
  mockApi((c) =>
    c.path === "/api/library/check-owned"
      ? {
          verdict: "owned",
          items: [figure({ edition: "初回版", release: "2024-03" })],
        }
      : makeItem(),
  );
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  type("JAN", JAN);
  click("Continue");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("You already own this.");
  expect(alert).toHaveTextContent("初回版 · 2024-03");
});

it("an item added offline is queued like a book", async () => {
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  renderWithQuery(<AddItemSheet />);
  click("Goods");
  click("No JAN");
  await screen.findByLabelText("Title");
  type("Title", "缶バッジ");
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Saved on this device: 缶バッジ",
  );
  const [entry] = await listQueue();
  expect(entry.body).toMatchObject({ kind: "goods", title: "缶バッジ" });
});

// ---- scanning ----

const decodes = (...values: string[]) =>
  vi.mocked(loadDecoder).mockResolvedValue(async () => values);

async function scan(...values: string[]) {
  decodes(...values);
  globalThis.createImageBitmap = vi.fn(async () => ({
    close() {},
  })) as unknown as typeof createImageBitmap;
  fireEvent.click(screen.getByRole("button", { name: "Scan" }));
  await screen.findByText("Take photo");
  fireEvent.change(screen.getByLabelText("From library"), {
    target: { files: [new File(["x"], "b.jpg", { type: "image/jpeg" })] },
  });
}

it("a scanned 49 code is a JAN and asks figure or goods", async () => {
  fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  await scan(JAN);
  await screen.findByText(/A JAN: is it a figure or goods\?/);
  expect(
    screen.queryByRole("button", { name: "Book" }),
  ).not.toBeInTheDocument();
  click("Goods");
  await screen.findByLabelText("Title");
  expect(screen.getByText(/Goods · JAN 4900000000023/)).toBeInTheDocument();
});

it("a scanned 45 code in the figure flow fills the JAN", async () => {
  fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  const jan45 = "4500000000018";
  await scan(jan45);
  await screen.findByLabelText("Title");
  expect(screen.getByText(/Figure · JAN 4500000000018/)).toBeInTheDocument();
});

it("a scanned 978 code in the figure flow goes to the book flow", async () => {
  fakeLibrary();
  mockApi((c) =>
    c.path === "/api/library/lookup"
      ? { status: "not_found", isbn13: ISBN, source: "ndl", fields: null }
      : c.path === "/api/library/check-owned"
        ? { verdict: "not_found", items: [] }
        : makeItem(),
  );
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  await scan(ISBN);
  await screen.findByText(`ISBN ${ISBN}`);
  expect(screen.getByLabelText("Volume")).toBeInTheDocument();
});

it("any other scanned code asks which kind", async () => {
  fakeLibrary();
  const other = "2000000000008"; // a valid EAN-13 that is neither an ISBN nor a Japanese JAN
  renderWithQuery(<AddItemSheet />);
  await scan(other);
  await screen.findByText(/What is it\?/);
  expect(screen.getByRole("button", { name: "Book" })).toBeVisible();
  click("Figure");
  await screen.findByLabelText("Title");
  expect(screen.getByText(/JAN 2000000000008/)).toBeInTheDocument();
});

// ---- the detail form ----

it("a figure opens in its own form, and an edit keeps the other attrs", async () => {
  const server = fakeLibrary([
    figure({
      quantity: 1,
      attrs: withAttrs({
        maker: "Good Smile",
        characters: ["フリーレン"],
        blind: true,
      }),
    }),
  ]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /フリーレン 1\/7/ }),
  );
  expect(await screen.findByLabelText("Maker")).toHaveValue("Good Smile");
  expect(screen.queryByLabelText("Volume")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Creators")).not.toBeInTheDocument();
  expect(screen.getByLabelText(/Blind box/)).toBeChecked();
  type("Scale", "1/7");
  click("Save");
  await screen.findByRole("status");
  const put = server.puts().at(-1);
  expect(put?.body).toMatchObject({
    kind: "figure",
    attrs: {
      maker: "Good Smile",
      characters: ["フリーレン"],
      blind: true,
      scale: "1/7",
    },
  });
});

it("emptying an attr drops it", async () => {
  const server = fakeLibrary([
    figure({ attrs: withAttrs({ maker: "Good Smile" }) }),
  ]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /フリーレン 1\/7/ }),
  );
  type("Maker", "");
  type("Line", "Nendoroid");
  click("Save");
  await screen.findByRole("status");
  const attrs = server.puts().at(-1)?.body?.attrs as Record<string, unknown>;
  expect(attrs).toEqual({ characters: [], line: "Nendoroid" });
});

// ---- splitting a row ----

it("splitOff divides the price in whole yen, the remainder staying on the first row", () => {
  const row = figure({ quantity: 3, price_paid: 1000 });
  const { rest, copy } = splitOff(row, "2026-12-21T00:00:00Z");
  expect(rest).toEqual({ quantity: 2, price_paid: 667 });
  expect(copy).toMatchObject({
    kind: "figure",
    quantity: 1,
    price_paid: 333,
    jan: JAN,
    title: "フリーレン 1/7",
    created_at: "2026-12-21T00:00:00Z",
  });
  expect((rest.price_paid ?? 0) + (copy.price_paid ?? 0)).toBe(1000);
  // Again: 667 over two copies
  const again = splitOff(
    { ...row, quantity: 2, price_paid: rest.price_paid },
    "x",
  );
  expect([again.rest.price_paid, again.copy.price_paid]).toEqual([334, 333]);
  // No price stays no price
  expect(splitOff(figure({ quantity: 2 }), "x").copy.price_paid).toBeNull();
  // A row copied before the quantity existed is one copy
  expect(
    splitOff({ ...row, quantity: undefined } as unknown as LibraryItemOut, "x")
      .rest.quantity,
  ).toBe(0);
});

it("splitting one copy off gives it its own row with every field copied", async () => {
  const server = fakeLibrary([
    figure({
      quantity: 3,
      price_paid: 1000,
      status: "owned",
      location: "棚A",
      shop: "あみあみ",
      attrs: { maker: "Good Smile", characters: ["フリーレン"] },
    }),
  ]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /フリーレン 1\/7/ }),
  );
  click("Split one copy off");
  await screen.findByText("One copy now has its own row.");
  const puts = server.puts();
  expect(puts).toHaveLength(2);
  expect(puts[0].body).toMatchObject({ quantity: 2, price_paid: 667 });
  expect(puts[1].body).toMatchObject({
    kind: "figure",
    quantity: 1,
    price_paid: 333,
    location: "棚A",
    shop: "あみあみ",
    jan: JAN,
    attrs: { maker: "Good Smile", characters: ["フリーレン"] },
  });
  expect(puts[1].path).not.toBe(puts[0].path);
  expect(server.db.size).toBe(2);
});

it("a row of one copy cannot be split, and offline a stored row cannot", async () => {
  fakeLibrary([figure({ quantity: 1 })]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /フリーレン 1\/7/ }),
  );
  await screen.findByLabelText("Maker");
  expect(screen.queryByText("Split one copy off")).not.toBeInTheDocument();
  cleanup();

  // Another title: a pull still running from the test before may add its rows to the copy.
  const items = [figure({ quantity: 2, title: "Offline figure" })];
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  await updateCopy("library/items", {
    put: items,
    remove: [],
    cursor: undefined,
    syncedAt: new Date().toISOString(),
  });
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Offline figure/ }),
  );
  click("Split one copy off");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /needs a connection/,
  );
  expect(await listQueue()).toEqual([]);
});

// ---- "Do I own this?" ----

it("asks the server by JAN and kind", async () => {
  const calls = mockApi((c) =>
    c.path === "/api/library/check-owned"
      ? {
          verdict: "owned",
          items: [figure({ edition: "再販", release: "2026-01" })],
        }
      : {},
  );
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  await screen.findByText("Already owned");
  expect(calls[0].query.get("jan")).toBe(JAN);
  expect(calls[0].query.get("kind")).toBe("figure");
  expect(calls[0].query.get("isbn")).toBeNull();
  expect(screen.getByText(/再販 · 2026-01/)).toBeVisible();
});

it("a title question for goods carries the maker and characters", async () => {
  const calls = mockApi(() => ({ verdict: "not_found", items: [] }));
  renderWithQuery(<CheckOwnedSheet />);
  click("Goods");
  type("JAN or title", "アクスタ");
  type("Maker (for a title)", "Movic");
  type("Characters (for a title, one per line)", "ぼっち, 虹夏");
  click("Check");
  await screen.findByText("Not in your library");
  expect(calls[0].query.get("title")).toBe("アクスタ");
  expect(calls[0].query.get("kind")).toBe("goods");
  expect(calls[0].query.get("maker")).toBe("Movic");
  expect(calls[0].query.getAll("characters")).toEqual(["ぼっち", "虹夏"]);
});

it("a bad JAN is told before anything is asked", async () => {
  const calls = mockApi(() => ({}));
  renderWithQuery(<CheckOwnedSheet />);
  click("Goods");
  type("JAN or title", "4900000000024");
  click("Check");
  expect(await screen.findByRole("alert")).toHaveTextContent(/JAN/);
  expect(calls).toHaveLength(0);
});

it("a scanned JAN while Book is chosen asks as a figure", async () => {
  const calls = mockApi(() => ({ verdict: "not_found", items: [] }));
  renderWithQuery(<CheckOwnedSheet />);
  await scan(JAN);
  await screen.findByText("Not in your library");
  expect(calls[0].query.get("jan")).toBe(JAN);
  expect(calls[0].query.get("kind")).toBe("figure");
});

it("any other scanned code asks which kind and does not guess", async () => {
  const calls = mockApi(() => ({}));
  renderWithQuery(<CheckOwnedSheet />);
  await scan("2000000000008");
  await screen.findByText(/is it a book, a figure or goods\?/);
  expect(calls).toHaveLength(0);
});

const HOURS = 3_600_000;
async function offlineCopy(items: LibraryItemOut[]) {
  await updateCopy("library/items", {
    put: items,
    remove: [],
    cursor: undefined,
    syncedAt: new Date(Date.now() - HOURS).toISOString(),
  });
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
}

it("offline, a JAN in the copy is owned and a blind box is maybe", async () => {
  await offlineCopy([
    figure({ edition: "初回版", release: "2024-03" }),
    goods({
      jan: JAN2,
      attrs: withAttrs({
        type: "can badge",
        blind: true,
        characters: ["ぼっち"],
      }),
    }),
  ]);
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  expect(await screen.findByText("Already owned")).toBeVisible();
  expect(screen.getByText(/Offline answer from the copy/)).toBeVisible();
  expect(screen.getByText(/初回版 · 2024-03/)).toBeVisible();

  click("Goods");
  type("JAN or title", JAN2);
  click("Check");
  expect(await screen.findByText("Same box")).toBeVisible();
  expect(screen.getByText("You have: ぼっち.")).toBeVisible();
  expect(screen.getByText(/another character/)).toBeVisible();
  expect(screen.getByText("缶バッジ")).toBeVisible();
});

it("offline, an unknown JAN is not in the copy and a preorder is on order", async () => {
  await offlineCopy([figure({ status: "preordered" })]);
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  expect(await screen.findByRole("status")).toHaveTextContent("On order");
  type("JAN or title", JAN2);
  click("Check");
  expect(
    await screen.findByText("Not in the copy on this device"),
  ).toBeVisible();
});

const pair = () => [
  figure({
    id: "f0000000-0000-4000-8000-0000000000a1",
    attrs: withAttrs({ characters: ["フリーレン"], maker: "Good Smile" }),
  }),
  figure({
    id: "f0000000-0000-4000-8000-0000000000a2",
    status: "wishlist",
    attrs: withAttrs({ characters: ["フェルン"] }),
  }),
];

it("a JAN shared by different characters says Same box, and what you have", async () => {
  await offlineCopy(pair());
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  expect(await screen.findByRole("status")).toHaveTextContent("Same box");
  // Only the held row says what you have; the wish still shows in the list with its characters.
  expect(screen.getByText("You have: フリーレン.")).toBeVisible();
  expect(screen.getByText(/フェルン/)).toBeVisible();
  expect(screen.getByText(/Good Smile/)).toBeVisible();
});

it("on a maybe answer each row's status says it is that row's", async () => {
  await offlineCopy(pair());
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  await screen.findByText("Same box");
  expect(screen.getAllByText("This one:")).toHaveLength(2);
});

it("an owned answer shows the row's status without a prefix", async () => {
  await offlineCopy([figure()]);
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", JAN);
  click("Check");
  await screen.findByText("Already owned");
  expect(screen.queryByText("This one:")).not.toBeInTheDocument();
});

it("a title that hits a blind box or a set is maybe and says why", async () => {
  await offlineCopy([
    figure({
      title: "ぼっち トレーディング",
      jan: null,
      attrs: withAttrs({ blind: true }),
    }),
    figure({
      id: "f0000000-0000-4000-8000-0000000000b1",
      title: "結束バンド セット",
      jan: null,
      attrs: withAttrs({ set_of: 4 }),
    }),
  ]);
  renderWithQuery(<CheckOwnedSheet />);
  click("Figure");
  type("JAN or title", "ぼっち トレーディング");
  click("Check");
  expect(await screen.findByText(/random package/)).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("Maybe");
  type("JAN or title", "結束バンド セット");
  click("Check");
  expect(await screen.findByText(/One of these is a set/)).toBeVisible();
});

it("figure and goods forms ask the common fields first and keep the rest under More details", async () => {
  fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  click("Figure");
  click("No JAN");
  await screen.findByLabelText("Title");
  const labels = [...document.querySelectorAll("label")]
    .filter((l) => !l.closest("details"))
    .map((l) => l.querySelector("span")?.textContent);
  expect(labels).toEqual([
    "Title",
    "Franchise",
    "Characters",
    "Status",
    "Quantity",
    "Price paid (yen)",
    "Shop",
    "JAN",
  ]);
  const more = document.querySelector("details") as HTMLDetailsElement;
  expect(more.open).toBe(false);
  expect(more.textContent).toContain("Scale");
  expect(more.textContent).toContain("Sculptor");
  expect(more.textContent).not.toContain("Shop");
  // on order, the preorder fields are out in the open
  type("Status", "preordered");
  expect(screen.getByLabelText("Payment due").closest("details")).toBeNull();
});

it("editing a row with a rarely used field opens More details; a plain row leaves it shut", async () => {
  fakeLibrary([
    figure({ attrs: withAttrs({ scale: "1/7" }) }),
    goods({ attrs: withAttrs({}) }),
  ]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /フリーレン 1\/7/ }),
  );
  await screen.findByLabelText("Scale");
  expect((document.querySelector("details") as HTMLDetailsElement).open).toBe(
    true,
  );
  click("Back");
  fireEvent.click(await screen.findByRole("button", { name: /缶バッジ/ }));
  await screen.findByLabelText("Franchise");
  expect((document.querySelector("details") as HTMLDetailsElement).open).toBe(
    false,
  );
});

it("the list tells split copies of one title apart by characters and edition", async () => {
  fakeLibrary([
    figure({
      title: "ぼっち ガチャ",
      attrs: withAttrs({ characters: ["ぼっち"] }),
      edition: "初回",
    }),
    figure({
      id: "f0000000-0000-4000-8000-0000000000c1",
      title: "ぼっち ガチャ",
      attrs: withAttrs({ characters: ["虹夏"] }),
    }),
  ]);
  renderWithQuery(<Page />);
  fireEvent.click(kindButton("Figures"));
  expect(await screen.findByText(/ぼっち · 初回/)).toBeVisible();
  expect(screen.getByText(/虹夏/)).toBeVisible();
});
