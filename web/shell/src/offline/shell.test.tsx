// The shell without a connection: what opens, what is sent when, what sign-out forgets.
import "fake-indexeddb/auto";
import {
  clearOfflineData,
  discardQueued,
  enqueue,
  listAllFiles,
  listFiles,
  listQueue,
  type QueuedWrite,
  queueFile,
  readCopy,
  refuseFile,
  sendOrQueue,
  updateCopy,
  withSyncLock,
} from "@lifeboard/api-client";
import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { Smile } from "lucide-react";
import { lazy } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App, setupApp } from "@/app-setup";
import type { PasskeyClient } from "@/auth/passkey";
import type { WebPlugin } from "@/plugin";

const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

type Op = { id: string };
// The server: `up` false is no connection; `refuse` is a reason for every synced write.
const server = {
  up: true,
  session: true,
  expiresAt: "2099-01-01T00:00:00Z",
  me: 200,
  meDelay: 0,
  logout: 204,
  refuse: undefined as string | undefined,
  keep: false, // a newer row for every synced write
  synced: [] as string[],
  paths: [] as string[],
};

const plugin: WebPlugin = {
  id: "dummy",
  icon: Smile,
  surface: "both",
  Tile: ({ summary }) => <p>pings: {String(summary.metrics.pings)}</p>,
  Page: lazy(async () => ({ default: () => <p>dummy page</p> })),
  quickActions: ["works", "needs"].map((id) => ({
    id,
    label: id,
    icon: Smile,
    Sheet: lazy(async () => ({ default: () => <p>sheet</p> })),
    worksOffline: id === "works",
  })),
};

const write = (n = 1): QueuedWrite => ({
  plugin: "dummy",
  kind: "rows",
  id: `${n}`,
  body: { updated_at: "2026-01-01T00:00:00Z" },
  label: `Book ${n}`,
});

beforeEach(async () => {
  Object.assign(server, {
    up: true,
    session: true,
    expiresAt: "2099-01-01T00:00:00Z",
    me: 200,
    meDelay: 0,
    logout: 204,
    refuse: undefined,
    keep: false,
    synced: [],
    paths: [],
  });
  await clearOfflineData();
  fetchMock.mockImplementation(async (request: Request) => {
    const { pathname } = new URL(request.url);
    server.paths.push(pathname);
    if (!server.up) throw new TypeError("Failed to fetch");
    const me = { expiresAt: server.expiresAt };
    if (pathname.endsWith("/begin"))
      return Response.json({ flowId: "f", options: {} });
    if (pathname.endsWith("/finish")) {
      server.session = true;
      return Response.json(me);
    }
    // Like the real one, open to a session that is over.
    if (pathname === "/api/auth/logout") {
      if (server.logout === 204) server.session = false;
      return new Response(null, { status: server.logout });
    }
    if (!server.session) return new Response("", { status: 401 });
    if (pathname === "/api/auth/me") {
      if (server.meDelay)
        await new Promise((resolve, reject) => {
          setTimeout(resolve, server.meDelay);
          request.signal.addEventListener("abort", () =>
            reject(request.signal.reason),
          );
        });
      return server.me === 200
        ? Response.json(me)
        : new Response("", { status: server.me });
    }
    if (pathname === "/api/plugins")
      return Response.json([{ id: "dummy", name: "Dummy", description: "d" }]);
    if (pathname === "/api/summaries")
      return Response.json({
        range: { start: "", end: "" },
        results: {
          dummy: {
            status: "ok",
            summary: { metrics: { pings: 3 }, attention: [] },
          },
        },
      });
    if (pathname === "/api/sync") {
      const { operations } = (await request.json()) as { operations: Op[] };
      if (server.keep)
        return Response.json({
          results: operations.map(() => ({ status: "kept" })),
        });
      if (!server.refuse) server.synced.push(...operations.map((o) => o.id));
      return Response.json({
        results: operations.map(() =>
          server.refuse
            ? { status: "refused", detail: server.refuse }
            : { status: "applied" },
        ),
      });
    }
    return new Response("", { status: 404 });
  });
});

let stop = () => {};

function open(path = "/", plugins = [plugin]) {
  const app = setupApp({
    queryClient: new QueryClient({
      defaultOptions: { queries: { retryDelay: 0 } },
    }),
    history: createMemoryHistory({ initialEntries: [path] }),
    plugins,
  });
  stop = app.cleanup;
  const passkey: PasskeyClient = {
    isSupported: () => true,
    register: async () => ({}) as never,
    authenticate: async () => ({}) as never,
  };
  render(<App app={app} plugins={plugins} passkey={passkey} />);
}

// Like closing the app and opening it again.
function reopen(path?: string) {
  close();
  open(path);
}

function close() {
  stop();
  cleanup();
}

afterEach(() => {
  close();
  vi.restoreAllMocks();
});

const online = () => window.dispatchEvent(new Event("online"));
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const syncTab = () =>
  within(screen.getByRole("navigation", { name: "Primary" })).getByRole(
    "link",
    { name: /Sync/ },
  );
const banner = /Offline/;

// ---- opening ----

it("opens offline with the last known session, apps and summaries", async () => {
  open();
  await screen.findByText("pings: 3");
  server.up = false;
  reopen();
  expect(await screen.findByText("pings: 3")).toBeInTheDocument();
  expect(screen.getByText(banner)).toBeInTheDocument();
  expect(screen.getAllByRole("status")).toHaveLength(1); // one notice, not three
  expect(screen.queryByText(/can't reach the server/)).not.toBeInTheDocument();

  server.up = true;
  online();
  await waitFor(() =>
    expect(screen.queryByText(banner)).not.toBeInTheDocument(),
  );
});

it("a server that is slower than the app waits when opening still gets the queue", async () => {
  open();
  await screen.findByText("pings: 3");
  close();
  server.up = false;
  await enqueue(write());
  // Fifty times as fast: 5 s is 100 ms, 20 s is 400 ms, and the server takes 10 s.
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  const waits = vi
    .spyOn(AbortSignal, "timeout")
    .mockImplementation((ms) => timeout(ms / 50));
  open();
  await screen.findByText(banner);
  expect(waits.mock.calls[0]).toEqual([5_000]); // opening does not wait longer
  // The round that the opening started has failed too.
  await withSyncLock(async () => {});
  server.up = true;
  server.meDelay = 200;
  online();
  await waitFor(() => expect(server.synced).toEqual(["1"]));
  await waitFor(() =>
    expect(screen.queryByText(banner)).not.toBeInTheDocument(),
  );
});

it("an expired session is not opened offline", async () => {
  server.expiresAt = "2020-01-01T00:00:00Z";
  open();
  await screen.findByText("pings: 3");
  server.up = false;
  reopen();
  expect(await screen.findByText(/can't reach the server/)).toBeInTheDocument();
});

it("a session that ended while offline goes to sign-in, keeping the queue but no copy", async () => {
  open();
  await screen.findByText("pings: 3");
  server.up = false;
  reopen();
  await screen.findByText(banner);
  await enqueue(write());
  await updateCopy("dummy/rows", {
    put: [{ id: "a" }],
    remove: [],
    cursor: 1,
  });
  server.session = false;
  server.up = true;
  online();
  expect(await screen.findByText("Sign in to Life-Board")).toBeInTheDocument();
  expect(
    await screen.findByText(/1 unsent change.*[Ss]ign in/),
  ).toBeInTheDocument();
  await waitFor(async () =>
    expect((await readCopy("dummy/rows")).rows).toEqual([]),
  );
  expect(await listQueue()).toHaveLength(1);
  expect(server.synced).toEqual([]);
  expect(Object.keys(localStorage).filter((k) => /remember/.test(k))).toEqual(
    [],
  );

  click("Sign in with passkey");
  await waitFor(() => expect(server.synced).toEqual(["1"]));
  expect(await listQueue()).toEqual([]);
});

it("a session that is over when the app opens leaves nothing remembered", async () => {
  open();
  await screen.findByText("pings: 3");
  expect(localStorage).not.toHaveLength(0);
  server.session = false;
  reopen();
  await screen.findByText("Sign in to Life-Board");
  expect(localStorage).toHaveLength(0);
});

// ---- sending ----

it("a waiting entry shows on the Sync tab and goes when the connection is back", async () => {
  open();
  await screen.findByText("pings: 3");
  server.up = false;
  await enqueue(write());
  await waitFor(() => expect(syncTab()).toHaveAccessibleName("Sync, 1 unsent"));
  server.up = true;
  online();
  await waitFor(() => expect(syncTab()).toHaveAccessibleName("Sync"));
  expect(server.synced).toEqual(["1"]);
});

it("an entry waiting from before is sent when the app starts", async () => {
  await enqueue(write());
  open();
  await waitFor(() => expect(server.synced).toEqual(["1"]));
});

it("tries again by itself, waiting longer each time, up to a minute", async () => {
  open();
  await screen.findByText("pings: 3");
  const real = window.setTimeout;
  const waits: number[] = [];
  vi.spyOn(window, "setTimeout").mockImplementation(((
    run: () => void,
    ms = 0,
  ) => {
    if (ms < 5000 || ms > 60_000) return real(run, ms); // not the retry timer
    waits.push(ms);
    if (waits.length === 6) server.up = true;
    return real(run, 0);
  }) as typeof window.setTimeout);
  server.up = false;
  await enqueue(write());
  await waitFor(() => expect(server.synced).toEqual(["1"]));
  expect(waits).toEqual([5000, 10_000, 20_000, 40_000, 60_000, 60_000]);
});

it("a save still held by its form is not shown as unsent, until its time is over", async () => {
  open();
  await screen.findByText("pings: 3");
  close();
  server.up = false;
  await enqueue(write(1));
  void sendOrQueue(write(2), () => new Promise(() => {}));
  await waitFor(async () => expect(await listQueue()).toHaveLength(2));
  open("/sync");
  expect(await screen.findByText("Book 1")).toBeInTheDocument();
  expect(screen.queryByText("Book 2")).not.toBeInTheDocument();
  expect(syncTab()).toHaveAccessibleName("Sync, 1 unsent");
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now + 11_000);
  // Nothing tells the app: it looks again by itself.
  await waitFor(
    () => expect(syncTab()).toHaveAccessibleName("Sync, 2 unsent"),
    { timeout: 3_000 },
  );
});

it("a sync round that works after one that failed refreshes what is shown", async () => {
  open();
  await screen.findByText("pings: 3");
  const asked = () => server.paths.filter((p) => p === "/api/summaries").length;
  server.up = false;
  await enqueue(write());
  await waitFor(() => expect(server.paths.at(-1)).toBe("/api/sync"));
  // Let the round end: nothing but the next one may refresh from here on.
  await withSyncLock(async () => {});
  await discardQueued((await listQueue())[0].seq);
  await new Promise((resolve) => setTimeout(resolve, 50));
  server.up = true;
  const before = asked();
  online();
  await waitFor(() => expect(asked()).toBeGreaterThan(before));
});

it("after sending, every plugin brings its copy up to date; a failing one stops nobody", async () => {
  await enqueue(write());
  const pulled: string[][] = [];
  open("/", [
    { ...plugin, id: "broken", pullOffline: () => Promise.reject(new Error()) },
    {
      ...plugin,
      pullOffline: async () => {
        pulled.push([...server.synced]);
      },
    },
  ]);
  await waitFor(() => expect(pulled).toEqual([["1"]]));
});

// ---- the Sync screen ----

it("a refused entry stays with its reason; it can be tried again or discarded", async () => {
  server.refuse = "title is too long";
  await enqueue(write(1));
  await enqueue(write(2));
  open("/sync");
  const row = async (n: number) =>
    within((await screen.findByText(`Book ${n}`)).closest("li") as HTMLElement);
  await waitFor(() =>
    expect(screen.getAllByText(/title is too long/)).toHaveLength(2),
  );
  server.refuse = undefined;
  fireEvent.click(
    (await row(1)).getByRole("button", { name: "Try again: Book 1" }),
  );
  await waitFor(() => expect(server.synced).toEqual(["1"]));

  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
  fireEvent.click(
    (await row(2)).getByRole("button", { name: "Discard: Book 2" }),
  );
  expect(await listQueue()).toHaveLength(1);
  confirm.mockReturnValueOnce(true);
  fireEvent.click(
    (await row(2)).getByRole("button", { name: "Discard: Book 2" }),
  );
  expect(
    await screen.findByText("Everything is on the server."),
  ).toBeInTheDocument();
  expect(server.synced).toEqual(["1"]);
  // The button is gone: the keyboard goes on from the top of the screen.
  expect(screen.getByRole("heading", { name: "Sync" })).toHaveFocus();
});

it("an entry that lost to a newer row offers no second try, which could only lose again", async () => {
  server.keep = true;
  await enqueue(write());
  open("/sync");
  expect(await screen.findByText(/newer change/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Discard/ })).toBeEnabled();
  expect(screen.queryByRole("button", { name: /Try/ })).toBeNull();
});

const photo = (id: string, parent = "item", plugin = "library") =>
  queueFile(
    {
      plugin,
      id,
      parent,
      blob: new Blob(["x"], { type: "image/jpeg" }),
      label: "Frieren",
    },
    { count: 20, bytes: 1000 },
  );

it("a photo that waits, or that the server refused, shows on the Sync screen and can be removed", async () => {
  await photo("p1");
  await photo("p2");
  await refuseFile(
    "p2",
    "The server has no such item (it may have been deleted).",
  );
  open("/sync");
  expect(await screen.findAllByText("Frieren")).toHaveLength(2);
  expect(screen.queryByText("Everything is on the server.")).toBeNull();
  expect(syncTab()).toHaveAccessibleName("Sync, 2 unsent");
  expect(screen.getByText("Waiting to send")).toBeInTheDocument();
  expect(screen.getByText(/The server has no such item/)).toBeInTheDocument();

  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
  fireEvent.click(
    screen.getByRole("button", { name: "Remove photo 2: Frieren, not sent" }),
  );
  expect(await listFiles("library")).toHaveLength(2);
  confirm.mockReturnValueOnce(true);
  fireEvent.click(
    screen.getByRole("button", { name: "Remove photo 2: Frieren, not sent" }),
  );
  await waitFor(async () =>
    expect((await listFiles("library")).map((f) => f.id)).toEqual(["p1"]),
  );
  expect(
    screen.getByRole("button", {
      name: "Remove photo 1: Frieren, waiting to send",
    }),
  ).toBeInTheDocument();
  await waitFor(() => expect(syncTab()).toHaveAccessibleName("Sync, 1 unsent"));
});

it("discarding an entry also drops its waiting photos, and the confirmation says so", async () => {
  server.refuse = "title is too long";
  await enqueue(write(1));
  await photo("p1", "1", "dummy");
  await photo("p2", "1"); // another app's file with the same parent id
  await photo("p3", "other", "dummy");
  open("/sync");
  await screen.findByText(/title is too long/);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Discard: Book 1" }));
  await waitFor(async () =>
    expect((await listAllFiles()).map((f) => f.id)).toEqual(["p2", "p3"]),
  );
  expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/1 photo/));
});

// ---- sign-out ----

it("signing out warns about unsent entries, then forgets everything", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  server.refuse = "no";
  await enqueue(write());
  await waitFor(async () =>
    expect(await listQueue()).toMatchObject([{ error: "no" }]),
  );
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
  click("Log out");
  await waitFor(() =>
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/1 unsent/)),
  );
  expect(server.session).toBe(true);
  expect(await listQueue()).toHaveLength(1);

  confirm.mockReturnValueOnce(true);
  click("Log out");
  await screen.findByText("Sign in to Life-Board");
  expect(await listQueue()).toEqual([]);
  expect(localStorage).toHaveLength(0);
});

it("signing out warns about a photo that waits to be sent, then forgets it", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  await queueFile(
    {
      plugin: "library",
      id: "p1",
      parent: "item",
      blob: new Blob(["x"], { type: "image/jpeg" }),
      label: "Frieren",
    },
    { count: 20, bytes: 1000 },
  );
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
  click("Log out");
  await waitFor(() =>
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/1 unsent/)),
  );
  expect(server.session).toBe(true);
  expect(await listFiles("library")).toHaveLength(1);

  confirm.mockReturnValueOnce(true);
  click("Log out");
  await screen.findByText("Sign in to Life-Board");
  expect(await listFiles("library")).toEqual([]);
});

it("a sign-out the server did not take forgets nothing, and asks nothing when all is sent", async () => {
  const confirm = vi.spyOn(window, "confirm");
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  await updateCopy("dummy/rows", { put: [{ id: "a" }], remove: [], cursor: 1 });
  server.logout = 500;
  click("Log out");
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-out failed");
  expect((await readCopy("dummy/rows")).rows).toHaveLength(1);
  expect(confirm).not.toHaveBeenCalled();
});

it("signing out without a server fails before it asks to lose anything", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  server.up = false;
  await enqueue(write());
  const confirm = vi.spyOn(window, "confirm");
  click("Log out");
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-out failed");
  expect(confirm).not.toHaveBeenCalled();
  expect(await listQueue()).toHaveLength(1);
});

it("signing out of a server in trouble fails before it asks to lose anything", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  server.refuse = "no";
  await enqueue(write());
  await waitFor(async () =>
    expect(await listQueue()).toMatchObject([{ error: "no" }]),
  );
  server.me = 500;
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  click("Log out");
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-out failed");
  expect(confirm).not.toHaveBeenCalled();
  expect(server.paths).not.toContain("/api/auth/logout");
  expect(await listQueue()).toHaveLength(1);
});

it("signing out of a session that is already over works, after the warning", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  server.refuse = "no";
  await enqueue(write());
  await waitFor(async () =>
    expect(await listQueue()).toMatchObject([{ error: "no" }]),
  );
  server.session = false;
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  click("Log out");
  await screen.findByText("Sign in to Life-Board");
  expect(confirm).toHaveBeenCalledOnce();
  expect(await listQueue()).toEqual([]);
});

it("signing out waits for a send or pull in progress", async () => {
  open("/settings");
  await screen.findByRole("button", { name: "Log out" });
  await withSyncLock(async () => {
    click("Log out");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Log out" })).toBeDisabled(),
    );
    // Long enough for a sign-out that does not wait; one that does can't be early.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(server.paths).not.toContain("/api/auth/logout");
  });
  await screen.findByText("Sign in to Life-Board");
});

// ---- what plugins declare ----

it("offline, an action that needs a connection is disabled and the app page says so", async () => {
  open();
  await screen.findByText("pings: 3");
  const action = (id: string) =>
    screen.getByRole("button", { name: new RegExp(`Dummy: ${id}`) });
  expect(action("needs")).toBeEnabled();
  server.up = false;
  reopen();
  await screen.findByText(banner);
  expect(action("works")).toBeEnabled();
  expect(action("needs")).toBeDisabled();
  reopen("/apps/dummy");
  expect(
    await screen.findByText(/Changes here need a connection/),
  ).toBeInTheDocument();
});
