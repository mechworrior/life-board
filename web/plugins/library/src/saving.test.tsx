import type { LibraryItemOut } from "@lifeboard/api-client";
import { onlineManager } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import CheckOwnedSheet from "./CheckOwnedSheet";
import MobilePage from "./MobilePage";
import Page from "./Page";
import {
  deferred,
  fakeLibrary,
  makeItem,
  mockApi,
  renderWithQuery,
} from "./test-utils";

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const serverError = () => Response.json({}, { status: 500 });
const COULD_NOT_SAVE = "Could not save. Try again.";

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const button = (name: string) => screen.getByRole("button", { name });

// ---- add form ----

async function openManualAdd() {
  click("No ISBN");
  await screen.findByLabelText("Title");
}

it("add: retrying after a lost response reuses the id; Add another gets a new one", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "One");
  server.onPut = serverError;
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(COULD_NOT_SAVE);
  server.onPut = undefined;
  click("Save");
  await screen.findByText("Saved: One");
  click("Add another");
  await openManualAdd();
  type("Title", "Two");
  click("Save");
  await screen.findByText("Saved: Two");
  const [first, retry, second] = server.puts().map((c) => c.path);
  expect(retry).toBe(first);
  expect(second).not.toBe(first);
});

it("add: the status and the acquired date are sent", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "One");
  type("Status", "wishlist");
  type("Acquired", "2026-12-01");
  click("Save");
  await screen.findByText("Saved: One");
  expect(server.puts()[0]?.body).toMatchObject({
    status: "wishlist",
    acquired_at: "2026-12-01",
  });
});

it("add: a title is required", async () => {
  const server = fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "  ");
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("Enter a title.");
  expect(server.puts()).toHaveLength(0);
});

it("add: Add another starts with an empty form", async () => {
  fakeLibrary();
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "One");
  type("Notes", "old note");
  type("Status", "wishlist");
  type("Acquired", "2026-12-01");
  click("Save");
  await screen.findByText("Saved: One");
  click("Add another");
  await openManualAdd();
  for (const label of ["Title", "Notes", "Acquired"])
    expect(screen.getByLabelText(label)).toHaveValue("");
  expect(screen.getByLabelText("Status")).toHaveValue("owned");
});

it("add: Save and Start over are disabled while the save is running", async () => {
  const server = fakeLibrary();
  const held = deferred();
  server.onPut = () => held.promise;
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "One");
  click("Save");
  await waitFor(() => expect(server.puts()).toHaveLength(1));
  expect(button("Save")).toBeDisabled();
  expect(button("Start over")).toBeDisabled();
  held.resolve();
  expect(await screen.findByText("Saved: One")).toBeInTheDocument();
});

it("add: a saved book appears in an open list", async () => {
  fakeLibrary();
  renderWithQuery(
    <>
      <MobilePage />
      <AddItemSheet />
    </>,
  );
  await screen.findByText("No items found.");
  await openManualAdd();
  type("Title", "One");
  click("Save");
  expect(
    await screen.findByRole("button", { name: /^One/ }),
  ).toBeInTheDocument();
});

// ---- lists ----

it.each([
  ["MobilePage", "Search", "q", MobilePage],
  ["Page", "Series", "series", Page],
])("%s sends what is typed in %s", async (_, label, param, Screen) => {
  const server = fakeLibrary([makeItem({ title: "Berserk" })]);
  renderWithQuery(<Screen />);
  await screen.findByText("Berserk");
  type(label, "bers");
  await waitFor(() =>
    expect(
      server.calls
        .filter((c) => c.path === "/api/library/items")
        .at(-1)
        ?.query.get(param),
    ).toBe("bers"),
  );
});

// ---- detail ----

// Two books on the desktop page, the first one open.
async function openDrawer(over: Partial<LibraryItemOut> = {}) {
  const server = fakeLibrary([
    makeItem({ id: A, title: "Alpha", ...over }),
    makeItem({ id: B, title: "Bravo" }),
  ]);
  const { client } = renderWithQuery(<Page />);
  fireEvent.click(await screen.findByRole("cell", { name: "Alpha" }));
  await screen.findByRole("dialog", { name: "Item details" });
  return { server, client };
}
const drawer = () => within(screen.getByRole("dialog"));
const heading = () => drawer().getByRole("heading");
const bravoRow = () => screen.getByRole("cell", { name: "Bravo" });

it("detail: status, lent to, notes and collections are sent and shown in the list", async () => {
  const { server } = await openDrawer({ collection_ids: ["c1"] });
  const status = drawer().getByLabelText("Status");
  fireEvent.change(status, { target: { value: "lent" } });
  type("Lent to", "Ann");
  type("Notes", "signed");
  fireEvent.click(await screen.findByLabelText("Novels"));
  fireEvent.click(screen.getByLabelText("Manga"));
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(server.puts()[0]?.body).toMatchObject({
    status: "lent",
    lent_to: "Ann",
    notes: "signed",
    collection_ids: ["c2"],
  });
  // the list was refetched
  expect(await screen.findByRole("cell", { name: "Lent" })).toBeInTheDocument();
});

it("detail: text typed while a save is running is kept, not called saved", async () => {
  const { server } = await openDrawer();
  const held = deferred();
  server.onPut = () => held.promise;
  type("Location", "Shelf 1");
  type("Notes", "first");
  click("Save");
  await waitFor(() => expect(server.puts()).toHaveLength(1));
  expect(button("Save")).toBeDisabled();
  expect(button("Delete")).toBeDisabled();
  type("Notes", "first and more");
  held.resolve();
  await waitFor(() => expect(button("Save")).toBeEnabled());
  expect(screen.getByLabelText("Notes")).toHaveValue("first and more");
  expect(screen.getByLabelText("Location")).toHaveValue("Shelf 1");
  expect(screen.queryByRole("status")).not.toBeInTheDocument();

  server.onPut = undefined;
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(server.db.get(A)).toMatchObject({
    location: "Shelf 1",
    notes: "first and more",
  });
});

it("detail: a value put back while its save is running still counts as an edit", async () => {
  const { server } = await openDrawer();
  const held = deferred();
  server.onPut = () => held.promise;
  type("Notes", "oops");
  click("Save");
  await waitFor(() => expect(server.puts()).toHaveLength(1));
  type("Notes", "");
  held.resolve();
  await waitFor(() => expect(button("Save")).toBeEnabled());
  expect(screen.getByLabelText("Notes")).toHaveValue("");
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("detail: saving keeps what another device changed meanwhile", async () => {
  const { server } = await openDrawer();
  type("Location", "Desk");
  server.edit(A, { status: "lent", lent_to: "Bob", notes: "from the phone" });
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(server.db.get(A)).toMatchObject({
    location: "Desk",
    status: "lent",
    lent_to: "Bob",
    notes: "from the phone",
  });
  expect(screen.getByLabelText("Notes")).toHaveValue("from the phone");
});

it("detail: saving an item deleted elsewhere says so and leaves it deleted", async () => {
  const { server } = await openDrawer();
  type("Location", "Desk");
  server.edit(A, { deleted_at: "2026-02-01T00:00:00Z" });
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /has been deleted/,
  );
  expect(server.db.get(A)?.deleted_at).not.toBeNull();
  expect(server.puts()).toHaveLength(0);
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Location")).toHaveValue("Desk");
  expect(button("Save")).toBeDisabled();
});

it("detail: deleting keeps another device's edit and closes, also when already deleted", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { server } = await openDrawer();
  server.edit(A, { notes: "from the phone" });
  click("Delete");
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
  expect(server.db.get(A)?.notes).toBe("from the phone");
  expect(server.db.get(A)?.deleted_at).toEqual(expect.any(String));

  fireEvent.click(bravoRow());
  server.edit(B, { deleted_at: "2026-02-01T00:00:00Z" });
  click("Delete");
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
  expect(server.puts()).toHaveLength(1);
});

it("detail: refetched data shows up, except in fields being edited", async () => {
  const { server, client } = await openDrawer();
  type("Location", "Desk");
  server.edit(A, { title: "Alpha 2", location: "Hall", status: "lent" });
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(heading()).toHaveTextContent("Alpha 2"));
  expect(screen.getByLabelText("Title")).toHaveValue("Alpha 2");
  expect(drawer().getByLabelText("Status")).toHaveValue("lent");
  expect(screen.getByLabelText("Location")).toHaveValue("Desk");
});

it("detail: an edit typed back to the stored value is no edit", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  const { server, client } = await openDrawer({ location: "Hall" });
  type("Location", "Desk");
  type("Location", "Hall");
  server.edit(A, { location: "Attic" });
  await act(() => client.invalidateQueries());
  await waitFor(() =>
    expect(screen.getByLabelText("Location")).toHaveValue("Attic"),
  );
  click("Back");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(confirm).not.toHaveBeenCalled();
});

it("detail: leaving with unsaved edits asks first, by row and by Back", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  await openDrawer();
  type("Notes", "draft");
  fireEvent.click(bravoRow());
  expect(confirm).toHaveBeenCalledTimes(1);
  click("Back");
  expect(confirm).toHaveBeenCalledTimes(2);
  expect(heading()).toHaveTextContent("Alpha");
  expect(screen.getByLabelText("Notes")).toHaveValue("draft");

  confirm.mockReturnValue(true);
  fireEvent.click(bravoRow());
  expect(heading()).toHaveTextContent("Bravo");
  expect(screen.getByLabelText("Notes")).toHaveValue("");
  click("Back"); // nothing edited here
  expect(confirm).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("detail: it stays open while a save is running, and a failure is reported", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const { server } = await openDrawer();
  const held = deferred<Response>();
  server.onPut = () => held.promise;
  type("Notes", "draft");
  click("Save");
  expect(await screen.findByText("Saving...")).toBeInTheDocument();
  click("Back");
  fireEvent.click(bravoRow());
  expect(heading()).toHaveTextContent("Alpha");
  expect(confirm).not.toHaveBeenCalled();
  held.resolve(serverError());
  expect(await screen.findByRole("alert")).toHaveTextContent(COULD_NOT_SAVE);
  expect(screen.getByLabelText("Notes")).toHaveValue("draft");
});

it("detail: a save that gets no answer fails instead of running forever", async () => {
  const timer = new AbortController();
  const timeout = vi
    .spyOn(AbortSignal, "timeout")
    .mockReturnValue(timer.signal);
  const { server } = await openDrawer();
  server.onPut = (c) =>
    new Promise((_, reject) => {
      c.signal.addEventListener("abort", () => reject(c.signal.reason));
    });
  click("Save");
  await waitFor(() => expect(server.puts()).toHaveLength(1));
  expect(timeout).toHaveBeenCalled();
  timer.abort();
  expect(await screen.findByRole("alert")).toHaveTextContent(COULD_NOT_SAVE);
});

it("detail: saving while offline fails instead of waiting for a connection", async () => {
  await openDrawer();
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  act(() => onlineManager.setOnline(false));
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(COULD_NOT_SAVE);
});

it("detail: a date the server refuses by year names the field and the years", async () => {
  const { server } = await openDrawer();
  server.onPut = () =>
    Response.json(
      { detail: "acquired_at: year must be 1900 to 2999" },
      { status: 422 },
    );
  type("Notes", "draft");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Acquired: the year must be between 1900 and 2999.",
  );
});

it("phone: after a save the detail and the list show the saved title", async () => {
  fakeLibrary([makeItem({ title: "Alpha" })]);
  renderWithQuery(<MobilePage />);
  fireEvent.click(await screen.findByRole("button", { name: /Alpha/ }));
  type("Title", "Omega");
  click("Save");
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(screen.getByRole("heading")).toHaveTextContent("Omega");
  click("Back");
  expect(
    await screen.findByRole("button", { name: /Omega/ }),
  ).toBeInTheDocument();
});

it("add: saving while offline fails instead of waiting for a connection", async () => {
  renderWithQuery(<AddItemSheet />);
  await openManualAdd();
  type("Title", "Alpha");
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  act(() => onlineManager.setOnline(false));
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent(COULD_NOT_SAVE);
});

it("check owned: pressing Check again asks again, also after a failure", async () => {
  const answers = [
    () => Response.json({}, { status: 500 }),
    () => ({ verdict: "not_found", items: [] }),
    () => ({ verdict: "owned", items: [] }),
  ];
  const calls = mockApi(() => answers.shift()?.());
  renderWithQuery(<CheckOwnedSheet />);
  type("ISBN or title", "Alpha");
  click("Check");
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  click("Check");
  expect(await screen.findByText("Not in your library")).toBeInTheDocument();
  click("Check");
  expect(await screen.findByText("Already owned")).toBeInTheDocument();
  expect(calls).toHaveLength(3);
});

it("check owned: checking while offline fails instead of showing nothing", async () => {
  mockApi(() => {
    throw new TypeError("Failed to fetch");
  });
  renderWithQuery(<CheckOwnedSheet />);
  act(() => onlineManager.setOnline(false));
  type("ISBN or title", "Alpha");
  click("Check");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not check your library.",
  );
});

it.each([true, false])(
  "check owned: says when the ISBN could not be looked up (%s)",
  async (lookup_unavailable) => {
    mockApi(() => ({ verdict: "not_found", items: [], lookup_unavailable }));
    renderWithQuery(<CheckOwnedSheet />);
    type("ISBN or title", "9784088820002");
    click("Check");
    expect(await screen.findByText("Not in your library")).toBeInTheDocument();
    expect(screen.queryAllByText(/another edition/)).toHaveLength(
      lookup_unavailable ? 1 : 0,
    );
  },
);
