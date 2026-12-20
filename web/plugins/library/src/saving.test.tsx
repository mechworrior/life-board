import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import MobilePage from "./MobilePage";
import { deferred, fakeLibrary, renderWithQuery } from "./test-utils";

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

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
