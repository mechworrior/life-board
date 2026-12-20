// The Library without a connection: what is queued, and what the offline copy answers.
import "fake-indexeddb/auto";
import {
  clearOfflineData,
  editQueued,
  isNewer,
  type LibraryItemOut,
  listQueue,
  readCopy,
  sendOrQueue,
  sendQueue,
  updateCopy,
} from "@lifeboard/api-client";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import CheckOwnedSheet from "./CheckOwnedSheet";
import { toInput } from "./lib";
import MobilePage from "./MobilePage";
import { checkOwnedOffline, pullItems, queueKey } from "./offline";
import Page from "./Page";
import {
  type Call,
  deferred,
  echoPut,
  fakeLibrary,
  makeItem,
  mockApi,
  renderWithQuery,
} from "./test-utils";

beforeEach(() => clearOfflineData());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const ISBN = "9784065411100";
const HOURS = 60 * 60 * 1000;

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const goOffline = () =>
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });

// A complete copy, last brought up to date `hours` ago.
const saveCopy = (items: ReturnType<typeof makeItem>[], hours = 3) =>
  updateCopy("library/items", {
    put: items,
    remove: [],
    cursor: undefined,
    syncedAt: new Date(Date.now() - hours * HOURS).toISOString(),
  });

async function addBook(title: string) {
  renderWithQuery(<AddItemSheet />);
  click("No ISBN");
  await screen.findByLabelText("Title");
  type("Title", title);
  click("Save");
  await screen.findByText(new RegExp(title));
}

async function check(text: string) {
  renderWithQuery(<CheckOwnedSheet />);
  type("ISBN or title", text);
  click("Check");
}

// ---- saving ----

it.each([
  ["offline", goOffline],
  [
    "behind a proxy whose server is down",
    () => mockApi(() => new Response("bad gateway", { status: 502 })),
  ],
])(
  "add: %s the book is kept on the device and sent later as it was",
  async (_, down) => {
    down();
    await addBook("Alpha");
    expect(screen.getByRole("status")).toHaveTextContent(
      "Saved on this device: Alpha",
    );
    const [entry] = await listQueue();
    expect(entry).toMatchObject({
      plugin: "library",
      kind: "items",
      label: "Alpha",
      body: { title: "Alpha", status: "owned" },
    });
    expect(entry.id).toMatch(/^[0-9a-f-]{36}$/);
  },
);

it("add: a book the server refuses is not queued", async () => {
  mockApi(() => Response.json({ detail: "invalid ISBN" }, { status: 422 }));
  renderWithQuery(<AddItemSheet />);
  click("No ISBN");
  await screen.findByLabelText("Title");
  type("Title", "Alpha");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not save.");
  expect(await listQueue()).toEqual([]);
});

it("a book that is still waiting can be corrected, and goes out once, corrected", async () => {
  goOffline();
  await addBook("Alhpa");
  cleanup();
  const [before] = await listQueue();
  renderWithQuery(<MobilePage />);
  fireEvent.click(await screen.findByRole("button", { name: /Alhpa/ }));
  type("Title", "Alpha");
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent(
    /Saved on this device/,
  );
  expect(screen.getByRole("heading")).toHaveTextContent("Alpha");
  const queue = await listQueue();
  expect(queue).toHaveLength(1);
  expect(queue[0]).toMatchObject({ id: before.id, label: "Alpha" });
  expect(isNewer(queue[0].body.updated_at, before.body.updated_at)).toBe(true);

  const calls = mockApi(() => ({ results: [{ status: "applied" }] }));
  expect(await sendQueue()).toBe("done");
  expect(calls).toHaveLength(1);
});

it("a waiting book that is deleted is sent as deleted, in case the server has it", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  goOffline();
  await addBook("Alpha");
  cleanup();
  renderWithQuery(<MobilePage />);
  fireEvent.click(await screen.findByRole("button", { name: /Alpha/ }));
  click("Delete");
  await waitFor(async () =>
    expect(await listQueue()).toMatchObject([
      { body: { deleted_at: expect.any(String) } },
    ]),
  );
  // The list no longer shows it.
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: /Alpha|Delete/ }),
    ).not.toBeInTheDocument(),
  );
});

// ---- a first save whose answer was lost, and another device that edited the book since ----

async function lostThenEditedElsewhere() {
  const server = fakeLibrary();
  // The server takes the book, but this device never hears of it.
  server.onPut = (c) => {
    const item = echoPut(c);
    server.db.set(item.id, item);
    throw new TypeError("Failed to fetch");
  };
  await addBook("Alpha");
  server.onPut = undefined;
  const [{ id }] = await listQueue();
  // A millisecond later, so before anything this device does next.
  const updated_at = new Date(
    Date.parse(server.db.get(id)?.updated_at as string) + 1,
  ).toISOString();
  server.edit(id, { title: "Alpha (desktop)", notes: "desk", updated_at });
  cleanup();
  return { server, id };
}
const openBook = async (name: RegExp) =>
  fireEvent.click(await screen.findByRole("button", { name }));

it.each(["waiting", "kept"])(
  "an edit here keeps the other device's edit, with the entry %s",
  async (state) => {
    const { server, id } = await lostThenEditedElsewhere();
    if (state === "kept") {
      await sendQueue();
      expect(await listQueue()).toMatchObject([{ kept: expect.any(String) }]);
    }
    renderWithQuery(<MobilePage />);
    // The list and the form show the server's newer version, and once.
    expect(
      await screen.findAllByRole("button", { name: /Alpha/ }),
    ).toHaveLength(1);
    await openBook(/Alpha \(desktop\)/);
    expect(screen.getByLabelText("Notes")).toHaveValue("desk");
    type("Lent to", "Bob");
    click("Save");
    expect(await screen.findByRole("status")).toHaveTextContent("Saved");
    expect(server.db.get(id)).toMatchObject({
      title: "Alpha (desktop)",
      notes: "desk",
      lent_to: "Bob",
    });
    expect(await listQueue()).toEqual([]);
  },
);

it.each(["edit", "delete"])(
  "an %s made with no connection at all loses to the other device's edit",
  async (what) => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { server, id } = await lostThenEditedElsewhere();
    const online = globalThis.fetch;
    goOffline();
    renderWithQuery(<MobilePage />);
    await openBook(/Alpha/);
    if (what === "edit") {
      type("Lent to", "Bob");
      click("Save");
      await screen.findByText(/Saved on this device/);
    } else {
      click("Delete");
      await screen.findByText("No items found.");
    }
    globalThis.fetch = online;
    await sendQueue();
    expect(server.db.get(id)).toMatchObject({
      title: "Alpha (desktop)",
      notes: "desk",
      lent_to: null,
      deleted_at: null,
    });
    expect(await listQueue()).toMatchObject([{ kept: expect.any(String) }]); // and the user is told
  },
);

// What happened offline may go only when it is on the server or named on the Sync screen.
it.each([
  ["edit", "waiting"],
  ["edit", "kept"],
  ["delete", "waiting"],
  ["delete", "kept"],
])(
  "an offline %s that lost (%s) is not dropped by a later edit online",
  async (what, state) => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { server, id } = await lostThenEditedElsewhere();
    const online = globalThis.fetch;
    goOffline();
    renderWithQuery(<MobilePage />);
    await openBook(/Alpha/);
    if (what === "edit") {
      type("Location", "Shop note");
      click("Save");
      await screen.findByText(/Saved on this device/);
    } else {
      click("Delete");
      await screen.findByText("No items found.");
    }
    cleanup();
    globalThis.fetch = online;
    if (state === "kept") await sendQueue();

    renderWithQuery(<MobilePage />);
    await openBook(/Alpha \(desktop\)/);
    type("Lent to", "Bob");
    click("Save");
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(server.db.get(id)).toMatchObject({ notes: "desk", lent_to: "Bob" });
    const [entry] = await listQueue();
    expect(entry).toMatchObject({
      label: "Alpha",
      kept: expect.any(String),
      error: expect.stringMatching(/not saved/),
      body:
        what === "edit"
          ? { location: "Shop note" }
          : { deleted_at: expect.any(String) },
    });
  },
);

it("an offline edit the server has, unknown to this device, raises no false alarm", async () => {
  const server = fakeLibrary();
  const online = globalThis.fetch;
  goOffline();
  await addBook("Alpha");
  cleanup();
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  type("Location", "Shelf 1");
  click("Save");
  await screen.findByText(/Saved on this device/);
  cleanup();
  // The sync's answer is lost, not the sync.
  const [{ id, body }] = await listQueue();
  server.db.set(id, makeItem({ ...body, id }));
  globalThis.fetch = online;
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  type("Notes", "mine");
  click("Save");
  expect(await screen.findByText("Saved")).toBeInTheDocument();
  expect(server.db.get(id)).toMatchObject({
    location: "Shelf 1",
    notes: "mine",
  });
  expect(await listQueue()).toEqual([]);
});

it.each(["waiting", "refused"])(
  "a %s book the server does not have is edited in the queue, also online",
  async (state) => {
    goOffline();
    await addBook("Alhpa");
    cleanup();
    if (state === "refused") {
      mockApi(() => ({ results: [{ status: "refused", detail: "no" }] }));
      await sendQueue();
      expect(await listQueue()).toMatchObject([{ error: "no" }]);
    }
    const server = fakeLibrary();
    renderWithQuery(<MobilePage />);
    await openBook(/Alhpa/);
    type("Title", "Alpha");
    click("Save");
    await screen.findByText(/Saved on this device/);
    expect(server.puts()).toEqual([]);
    expect(await sendQueue()).toBe("done");
    expect([...server.db.values()]).toMatchObject([{ title: "Alpha" }]);
    expect(await listQueue()).toEqual([]);
  },
);

it.each([401, 500])(
  "a %i while looking for the server's row is an error, not 'no row'",
  async (status) => {
    goOffline();
    await addBook("Alpha");
    cleanup();
    const before = await listQueue();
    mockApi((c) =>
      c.path === "/api/library/items"
        ? { items: [] }
        : Response.json({}, { status }),
    );
    renderWithQuery(<MobilePage />);
    await openBook(/Alpha/);
    type("Notes", "mine");
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not save",
    );
    expect(await listQueue()).toEqual(before);
  },
);

it("an edit that lost leaves the waiting entry alone", async () => {
  const { server, id } = await lostThenEditedElsewhere();
  const before = await listQueue();
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  server.onPut = () =>
    server.edit(id, { updated_at: "2999-01-01T00:00:00.000Z" });
  type("Lent to", "Bob");
  click("Save");
  expect(await screen.findByText(/your edit was not saved/)).toBeVisible();
  expect(await listQueue()).toEqual(before);
});

it("a waiting book deleted in another tab stays deleted when this one saves", async () => {
  goOffline();
  await addBook("Alpha");
  cleanup();
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  type("Notes", "mine");
  const [{ id }] = await listQueue();
  await editQueued(queueKey(id), (entry, updated_at) => ({
    ...entry,
    body: { ...entry.body, updated_at, deleted_at: updated_at },
  }));
  const before = await listQueue();
  click("Save");
  expect(await screen.findByText(/has been deleted/)).toBeInTheDocument();
  expect(await listQueue()).toEqual(before);
});

// ---- how long a request waits ----

it("the list and a save wait less for a server that just timed out; a hold outlasts the wait", async () => {
  // Long after any failure of an earlier test.
  const now = Date.now() + HOURS;
  vi.spyOn(Date, "now").mockReturnValue(now);
  const timeout = vi.spyOn(AbortSignal, "timeout");
  const waits = () => timeout.mock.calls.splice(0).map(([ms]) => ms);
  const server = fakeLibrary();
  let held = 0;
  server.onPut = async () => {
    held = ((await listQueue())[0].heldUntil ?? 0) - now;
  };
  await addBook("Alpha");
  await saveCopy([]);
  const [wait] = waits();
  expect(wait).toBe(8_000);
  expect(held).toBeGreaterThan(wait);
  cleanup();

  mockApi(() => {
    throw new DOMException("", "TimeoutError");
  });
  renderWithQuery(<MobilePage />);
  await screen.findByText(/Offline answer/);
  expect(waits()).toEqual([8_000]);
  cleanup();
  await addBook("Beta");
  expect(waits()).toEqual([2_000]);
  cleanup();
  renderWithQuery(<MobilePage />);
  await screen.findByText(/Offline answer/);
  expect(waits()).toEqual([2_000]);
});

// ---- back online ----

it("an offline answer is asked again when the connection is back", async () => {
  await saveCopy([makeItem({ title: "Alpha" })]);
  goOffline();
  renderWithQuery(
    <>
      <MobilePage />
      <CheckOwnedSheet />
    </>,
  );
  type("ISBN or title", "Alpha");
  click("Check");
  await waitFor(() =>
    expect(screen.getAllByText(/Offline answer/)).toHaveLength(2),
  );
  mockApi((c) =>
    c.path === "/api/library/check-owned"
      ? { verdict: "not_found", items: [], lookup_unavailable: false }
      : { items: [], collections: [] },
  );
  window.dispatchEvent(new Event("offline"));
  window.dispatchEvent(new Event("online"));
  await waitFor(() =>
    expect(screen.queryByText(/Offline answer/)).not.toBeInTheDocument(),
  );
});

it("check owned: an answer stays while it is asked again in the background, a new question hides it", async () => {
  await saveCopy([makeItem({ title: "Alpha" })]);
  goOffline();
  await check("Alpha");
  const status = await screen.findByRole("status");
  await waitFor(() =>
    expect(screen.queryByText("Checking...")).not.toBeInTheDocument(),
  );
  // From here on the server takes its time.
  const calls = mockApi(() => new Promise(() => {}));
  const asked = (n: number) =>
    waitFor(() => expect(calls.length).toBeGreaterThanOrEqual(n));
  window.dispatchEvent(new Event("offline"));
  window.dispatchEvent(new Event("online"));
  await asked(1);
  await act(async () => {}); // what the fetch changed is on screen
  // The same element with the same text: nothing to announce again.
  expect(screen.getByRole("status")).toBe(status);
  expect(status).toHaveTextContent("Already owned");
  expect(screen.getByText(/Offline answer/)).toBeInTheDocument();
  expect(screen.getByText("Alpha")).toBeInTheDocument();
  expect(screen.queryByText("Checking...")).not.toBeInTheDocument();

  // Another question, then the first one again, whose old answer is still cached.
  for (const question of ["Beta", "Alpha"]) {
    await new Promise((resolve) => setTimeout(resolve, 2));
    type("ISBN or title", question);
    click("Check");
    await asked(2); // the second Alpha joins the request under way
    expect(screen.getByText("Checking...")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByText("Alpha")).not.toBeInTheDocument();
  }
});

it("only an offline answer is asked again every 20 s", async () => {
  const set = vi.spyOn(globalThis, "setInterval");
  const polls = () => set.mock.calls.filter(([, ms]) => ms === 20_000).length;
  mockApi((c) =>
    c.path === "/api/library/check-owned"
      ? { verdict: "not_found", items: [], lookup_unavailable: false }
      : { items: [], collections: [] },
  );
  const show = async () => {
    renderWithQuery(<MobilePage />);
    await screen.findByText("No items found.");
    await check("Alpha");
    await screen.findByRole("status");
  };
  await show();
  expect(polls()).toBe(0);
  cleanup();
  await saveCopy([]);
  goOffline();
  await show();
  expect(polls()).toBeGreaterThanOrEqual(2);
});

it("the age of an offline answer goes on while the page is open", async () => {
  await saveCopy([makeItem({ title: "Alpha" })], 3);
  goOffline();
  const tick = vi.spyOn(globalThis, "setInterval");
  renderWithQuery(<MobilePage />);
  await screen.findByText(/3 hours ago/);
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now + 2 * HOURS);
  const run = tick.mock.calls.find(([, ms]) => ms === 30_000)?.[0];
  act(() => (run as () => void)());
  expect(screen.getByText(/5 hours ago/)).toBeInTheDocument();
});

it("a book that another tab is saving is listed without a chip", async () => {
  const server = fakeLibrary();
  const answer = deferred();
  server.onPut = () => answer.promise;
  const saving = sendOrQueue(
    {
      ...queueKey(A),
      label: "Alpha",
      body: {
        ...toInput(makeItem({ id: A, title: "Alpha" })),
        updated_at: new Date().toISOString(),
      },
    },
    () => answer.promise,
  );
  renderWithQuery(<MobilePage />);
  expect(await screen.findByText("Alpha")).toBeInTheDocument();
  expect(screen.queryByText(/Waiting to send|Not saved/)).toBeNull();
  type("Search", "zzz");
  await waitFor(() =>
    expect(screen.queryByText("Alpha")).not.toBeInTheDocument(),
  );
  answer.resolve();
  await saving;
});

it("offline, an entry that lost still counts as owned, but can't be edited", async () => {
  const { id } = await lostThenEditedElsewhere();
  await sendQueue();
  const before = await listQueue();
  expect(before).toMatchObject([{ id, kept: expect.any(String) }]);
  // The copy is complete, but older than the other device's edit.
  await saveCopy([]);
  goOffline();
  expect(await checkOwnedOffline({ title: "Alpha" })).toMatchObject({
    items: [{ id }],
  });
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  type("Lent to", "Bob");
  click("Save");
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(await listQueue()).toEqual(before);
  // A copy made after it lost knows better: the book was deleted elsewhere.
  await saveCopy([], -1);
  expect(await checkOwnedOffline({ title: "Alpha" })).toMatchObject({
    items: [],
  });
});

it("an edit made offline is not undone by the next one made online", async () => {
  // The server has the first version, the queue a corrected one.
  const server = fakeLibrary();
  server.onPut = (c) => {
    const item = echoPut(c);
    server.db.set(item.id, item);
    throw new TypeError("Failed to fetch");
  };
  await addBook("Alhpa");
  server.onPut = undefined;
  const online = globalThis.fetch;
  goOffline();
  cleanup();
  renderWithQuery(<MobilePage />);
  await openBook(/Alhpa/);
  type("Title", "Alpha");
  click("Save");
  await screen.findByText(/Saved on this device/);
  cleanup();
  globalThis.fetch = online;
  renderWithQuery(<MobilePage />);
  await openBook(/Alpha/);
  type("Notes", "mine");
  click("Save");
  await screen.findByText(/Saved on this device/);
  expect(screen.getByLabelText("Title")).toHaveValue("Alpha");
  await sendQueue();
  expect([...server.db.values()]).toMatchObject([
    { title: "Alpha", notes: "mine" },
  ]);
  expect(await listQueue()).toEqual([]);
});

it("a book added and then edited with a connection is in the copy for offline", async () => {
  fakeLibrary();
  const titles = async () =>
    (await readCopy<LibraryItemOut>("library/items")).rows.map((r) => r.title);
  await addBook("Alhpa");
  await waitFor(async () => expect(await titles()).toEqual(["Alhpa"]));
  cleanup();
  renderWithQuery(<MobilePage />);
  await openBook(/Alhpa/);
  type("Title", "Alpha");
  click("Save");
  await waitFor(async () => expect(await titles()).toEqual(["Alpha"]));
});

it("add: signed out meanwhile, the book is kept for after the sign-in", async () => {
  mockApi(() => Response.json({}, { status: 401 }));
  await addBook("Alpha");
  expect(await listQueue()).toMatchObject([{ label: "Alpha" }]);
});

it("editing a book the server has says it needs a connection, and queues nothing", async () => {
  await saveCopy([makeItem({ title: "Alpha" })]);
  goOffline();
  renderWithQuery(<MobilePage />);
  fireEvent.click(await screen.findByRole("button", { name: /Alpha/ }));
  type("Title", "Beta");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /Could not save.*needs a connection/,
  );
  expect(await listQueue()).toEqual([]);
});

// ---- the copy ----

const changes = (pages: { items: unknown[]; more: boolean }[]) =>
  mockApi((c: Call) =>
    c.path === "/api/library/changes" ? pages.shift() : {},
  );
const at = (n: number) => `2026-01-01T00:00:0${n}.123456Z`;

it("pulls page by page from where it stopped, and drops deleted books", async () => {
  const calls = changes([
    {
      items: [
        makeItem({ id: A, received_at: at(1) }),
        makeItem({ id: B, received_at: at(2) }),
      ],
      more: true,
    },
    {
      items: [makeItem({ id: A, deleted_at: at(3), received_at: at(3) })],
      more: false,
    },
    { items: [], more: false },
  ]);
  await pullItems();
  await pullItems();
  expect(
    calls.map((c) => [c.query.get("after"), c.query.get("after_id")]),
  ).toEqual([
    [null, null],
    [at(2), B],
    [at(3), A],
  ]);
  const copy = await readCopy<{ id: string }>("library/items");
  expect(copy.rows.map((r) => r.id)).toEqual([B]);
  expect(copy.syncedAt).toBeDefined();
});

it("a pull that breaks off leaves an unfinished copy, which never says 'not found'", async () => {
  const pages = [
    {
      items: [makeItem({ id: A, title: "Alpha", received_at: at(1) })],
      more: true,
    },
  ];
  mockApi(() => {
    const page = pages.shift();
    if (!page) throw new TypeError("Failed to fetch");
    return page;
  });
  await expect(pullItems()).rejects.toThrow();
  goOffline();
  await check("Beta");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /Could not check your library.*no complete copy/,
  );
  cleanup();
  await check("Alpha");
  expect(await screen.findByText("Already owned")).toBeInTheDocument();
});

// ---- check owned ----

it("check owned offline: answers from the copy, says so, and how old it is", async () => {
  await saveCopy([makeItem({ title: "Alpha", status: "lent" })]);
  goOffline();
  await check("alpha");
  expect(await screen.findByRole("status")).toHaveTextContent("Lent out");
  expect(
    screen.getByText(/Offline answer.*copy.*3 hours ago/),
  ).toBeInTheDocument();
  expect(screen.getByText("Alpha")).toBeInTheDocument();
});

it("check owned offline: no match is not called 'not in your library'", async () => {
  await saveCopy([makeItem({ title: "Alpha" })], 50);
  goOffline();
  await check("Beta");
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Not in the copy on this device",
  );
  expect(screen.getByText(/2 days ago/)).toBeInTheDocument();
  expect(screen.queryByText("Not in your library")).not.toBeInTheDocument();
  expect(screen.queryByText(/another edition/)).not.toBeInTheDocument();
});

it("check owned offline: an unknown ISBN warns about other editions", async () => {
  await saveCopy([makeItem({ title: "Alpha" })]);
  goOffline();
  await check(ISBN);
  expect(await screen.findByText(/another edition/)).toBeInTheDocument();
});

it("check owned offline: a book still waiting to be sent counts as owned", async () => {
  await saveCopy([]);
  goOffline();
  await addBook("Alpha");
  cleanup();
  await check("Alpha");
  expect(await screen.findByRole("status")).toHaveTextContent("Already owned");
});

it("check owned: an error from the server is not answered from the copy", async () => {
  await saveCopy([makeItem({ title: "Alpha" })]);
  mockApi(() => Response.json({}, { status: 500 }));
  await check("Alpha");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not check your library.",
  );
});

it("add: the duplicate warning works offline", async () => {
  await saveCopy([makeItem({ title: "Alpha", isbn13: ISBN })]);
  goOffline();
  renderWithQuery(<AddItemSheet />);
  type("ISBN", ISBN);
  click("Look up");
  expect(
    await screen.findByText("You already own this book."),
  ).toBeInTheDocument();
  expect(screen.getByText(/copy on this device.*3 hours/)).toBeInTheDocument();
});

// ---- lists ----

it.each([
  ["phone", MobilePage],
  ["desktop", Page],
])(
  "%s list offline: the copy and waiting books, searchable",
  async (_, Screen) => {
    await saveCopy([
      makeItem({
        id: A,
        title: "Berserk 2",
        series: "Berserk",
        series_index: "2",
      }),
      makeItem({ id: B, title: "Dune" }),
    ]);
    goOffline();
    await addBook("Berserk 41");
    cleanup();
    renderWithQuery(<Screen />);
    expect(await screen.findByText("Dune")).toBeInTheDocument();
    expect(screen.getByText(/copy.*3 hours ago/)).toBeInTheDocument();
    expect(screen.getByText("Waiting to send")).toBeInTheDocument();
    type("Search", "BERSERK");
    await waitFor(() =>
      expect(screen.queryByText("Dune")).not.toBeInTheDocument(),
    );
    expect(await screen.findByText("Berserk 41")).toBeInTheDocument();
    expect(screen.queryByText("Dune")).not.toBeInTheDocument();
    expect(screen.getByText("Berserk 2")).toBeInTheDocument();
  },
);

it("the list online also shows what is still waiting, once", async () => {
  goOffline();
  await addBook("Alpha");
  cleanup();
  const [{ id }] = await listQueue();
  // The server has it already; only its answer was lost.
  mockApi((c) =>
    c.path === "/api/library/items"
      ? { items: [makeItem({ id, title: "Alpha" }), makeItem({ title: "B" })] }
      : {},
  );
  renderWithQuery(<MobilePage />);
  expect(await screen.findByText("B")).toBeInTheDocument();
  expect(screen.getAllByText("Alpha")).toHaveLength(1);
  expect(screen.getByText("Waiting to send")).toBeInTheDocument();
  expect(screen.queryByText(/copy/)).not.toBeInTheDocument();
});
