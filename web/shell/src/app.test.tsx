import type { PluginInfo, Summaries } from "@lifeboard/api-client";
import { QueryClient, useMutation } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { Smile } from "lucide-react";
import { Fragment, lazy, StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { App, setupApp } from "./app-setup";
import type { WebPlugin } from "./plugin";

// openapi-fetch captures globalThis.fetch when the api client is created (at
// import time), so install one delegating mock before any module loads.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

const range = { start: "2026-01-01T00:00:00Z", end: "2026-01-02T00:00:00Z" };
const dummyInfo: PluginInfo = { id: "dummy", name: "Dummy", description: "d" };
const dummySummary = {
  status: "ok" as const,
  summary: {
    metrics: { pings: 3, streak_days: 5 },
    attention: [
      {
        id: "dummy-ping",
        title: "Send today's ping",
        action: "quick" as const,
        quick_action: "ping",
      },
      {
        id: "dummy-settings",
        title: "Review dummy settings",
        action: "open" as const,
      },
    ],
  },
};

const other: WebPlugin = {
  id: "other",
  icon: Smile,
  surface: "both",
  Tile: () => <p>other tile body</p>,
  Page: lazy(async () => ({ default: () => <p>other page</p> })),
};

// Evaluates "(min-width: Npx)" against a configurable viewport width and
// fires `change` on registered listeners when the width is set.
let viewport = 375;
const mediaListeners = new Set<() => void>();
window.matchMedia = ((query: string) => ({
  get matches() {
    return viewport >= Number(/min-width:\s*(\d+)px/.exec(query)?.[1]);
  },
  media: query,
  addEventListener: (_: string, fn: () => void) => mediaListeners.add(fn),
  removeEventListener: (_: string, fn: () => void) => mediaListeners.delete(fn),
})) as unknown as typeof window.matchMedia;
function setWidth(width: number) {
  viewport = width;
  act(() => {
    for (const fn of mediaListeners) fn();
  });
}
const setDesktop = (desktop: boolean) => setWidth(desktop ? 1024 : 375);

type Hang = "plugins" | "summaries";

function stubApi({
  plugins = [dummyInfo],
  results = { dummy: dummySummary },
  fail = [],
  hang = [],
}: {
  plugins?: PluginInfo[];
  results?: Summaries["results"];
  fail?: Hang[];
  hang?: Hang[];
} = {}) {
  fetchMock.mockImplementation(async (input: Request) => {
    const { pathname } = new URL(input.url);
    if (pathname === "/api/auth/me")
      return Response.json({ expiresAt: "2030-01-01T00:00:00Z" });
    if (pathname === "/api/auth/logout")
      return new Response(null, { status: 204 });
    const key = pathname === "/api/plugins" ? "plugins" : "summaries";
    if (hang.includes(key as Hang)) return new Promise<Response>(() => {});
    if (fail.includes(key as Hang))
      return new Response("boom", { status: 500 });
    if (pathname === "/api/plugins") return Response.json(plugins);
    if (pathname === "/api/summaries") return Response.json({ range, results });
    if (pathname === "/api/dummy/hello")
      return Response.json({ message: "Hello from the dummy plugin" });
    return new Response("not found", { status: 404 });
  });
}

const appCleanups: (() => void)[] = [];

function renderApp({
  desktop = false,
  width,
  path = "/",
  webPlugins,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  strict = false,
}: {
  desktop?: boolean;
  width?: number;
  path?: string;
  webPlugins?: WebPlugin[];
  client?: QueryClient;
  strict?: boolean;
} = {}) {
  if (width === undefined) setDesktop(desktop);
  else setWidth(width);
  const app = setupApp({
    queryClient: client,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  appCleanups.push(app.cleanup);
  const Root = strict ? StrictMode : Fragment;
  const tree = () => (
    <Root>
      <App app={app} plugins={webPlugins} />
    </Root>
  );
  const { rerender } = render(tree());
  // Re-renders the provider with a fresh element (no bail-out) and equal props.
  return { rerender: () => rerender(tree()) };
}

afterEach(() => {
  for (const stop of appCleanups.splice(0)) stop();
  fetchMock.mockReset();
  vi.restoreAllMocks();
  setDesktop(false);
});

it("phone home renders tiles, quick actions and tabs; the action opens its Sheet", async () => {
  stubApi();
  renderApp();

  expect(await screen.findByText("Life-Board")).toBeInTheDocument();
  expect(await screen.findByText("Pings")).toBeInTheDocument();
  expect(screen.getByText("Dummy")).toBeInTheDocument();
  const tabs = within(screen.getByRole("navigation", { name: "Primary" }));
  for (const label of ["Home", "Apps", "Sync", "Settings"]) {
    expect(tabs.getByRole("link", { name: label })).toBeInTheDocument();
  }

  fireEvent.click(screen.getByRole("button", { name: "Dummy: Send ping" }));
  const dialog = await screen.findByRole("dialog", {
    name: "Dummy · Send ping",
  });
  expect(dialog).toBeVisible();
  expect(await within(dialog).findByLabelText("Note")).toBeInTheDocument();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("closing a quick-action Sheet refetches the summaries", async () => {
  stubApi();
  renderApp();
  await screen.findByText("Pings");
  const summaryCalls = () =>
    fetchMock.mock.calls.filter(
      ([req]) => new URL((req as Request).url).pathname === "/api/summaries",
    ).length;
  const before = summaryCalls();

  fireEvent.click(screen.getByRole("button", { name: "Dummy: Send ping" }));
  await screen.findByRole("dialog", { name: "Dummy · Send ping" });
  expect(summaryCalls()).toBe(before);
  fireEvent.keyDown(document, { key: "Escape" });
  await vi.waitFor(() => expect(summaryCalls()).toBe(before + 1));
});

let finishSave = () => {};
function SlowForm() {
  const save = useMutation({
    mutationFn: () =>
      new Promise<void>((resolve) => {
        finishSave = resolve;
      }),
  });
  return (
    <button type="button" onClick={() => save.mutate()}>
      Save it
    </button>
  );
}

it("a save that finishes after its Sheet was closed refetches the summaries", async () => {
  stubApi({ plugins: [info("a")], results: {} });
  renderApp({
    webPlugins: [
      mk("a", {
        quickActions: [
          {
            id: "go",
            label: "Go",
            icon: Smile,
            Sheet: lazy(async () => ({ default: SlowForm })),
            worksOffline: false,
          },
        ],
      }),
    ],
  });
  const summaryCalls = () =>
    fetchMock.mock.calls.filter(
      ([req]) => new URL((req as Request).url).pathname === "/api/summaries",
    ).length;
  fireEvent.click(await screen.findByRole("button", { name: "A: Go" }));
  fireEvent.click(await screen.findByText("Save it"));
  const before = summaryCalls();
  fireEvent.keyDown(document, { key: "Escape" });
  await vi.waitFor(() => expect(summaryCalls()).toBe(before + 1));
  await act(async () => finishSave());
  await vi.waitFor(() => expect(summaryCalls()).toBe(before + 2));
});

it("desktop home shows the badge count and attention list; the quick item opens the Sheet", async () => {
  stubApi();
  renderApp({ desktop: true });

  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(await launcher.findByText("2")).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { name: "Needs your attention" }),
  ).toBeInTheDocument();
  expect(await screen.findByText("Review dummy settings")).toBeInTheDocument();

  fireEvent.click(await screen.findByText("Send today's ping"));
  expect(
    await screen.findByRole("dialog", { name: "Dummy · Send ping" }),
  ).toBeVisible();
});

it("registering the dummy plugin makes it appear in the launcher", async () => {
  stubApi();
  renderApp({ desktop: true });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(
    await launcher.findByRole("link", { name: /Dummy/ }),
  ).toBeInTheDocument();
});

it("an empty registry leaves the dummy plugin out", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => {});
  stubApi();
  renderApp({ desktop: true, webPlugins: [] });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(launcher.queryByRole("link", { name: /Dummy/ })).toBeNull();
  expect(
    await screen.findByText("Nothing needs attention."),
  ).toBeInTheDocument();
});

it("shows the plugin name from the API, not a hard-coded one", async () => {
  stubApi({ plugins: [{ ...dummyInfo, name: "Dummy From API" }] });
  renderApp({ desktop: true });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(await launcher.findByText("Dummy From API")).toBeInTheDocument();
});

it("skips unmatched plugins with a warning and renders the rest", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  stubApi({
    plugins: [
      dummyInfo,
      { id: "server-only", name: "Server Only", description: "" },
    ],
  });
  const dummyWeb = (await import("./registry")).plugins[0];
  renderApp({ desktop: true, webPlugins: [dummyWeb, other] });

  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(
    await launcher.findByRole("link", { name: /Dummy/ }),
  ).toBeInTheDocument();
  expect(launcher.queryByText("Server Only")).toBeNull();
  expect(launcher.queryByRole("link", { name: /other/i })).toBeNull();
  expect(warn).toHaveBeenCalledWith(expect.stringContaining("server-only"));
  expect(warn).toHaveBeenCalledWith(expect.stringContaining('"other"'));
});

it("a summary error shows an error state while other plugins still render", async () => {
  stubApi({
    plugins: [dummyInfo, { id: "other", name: "Other", description: "" }],
    results: {
      dummy: dummySummary,
      other: { status: "error", kind: "failed", error: "Summary failed" },
    },
  });
  const dummyWeb = (await import("./registry")).plugins[0];
  renderApp({ webPlugins: [dummyWeb, other] });

  expect(await screen.findByText("Pings")).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Summary unavailable",
  );
  expect(screen.queryByText("other tile body")).toBeNull();
});

// ---- fixtures for the review-fix tests ----

const GenericTile = () => <p>generic tile body</p>;
const GenericPage = lazy(async () => ({
  default: () => <p>generic page body</p>,
}));

function mk(id: string, over: Partial<WebPlugin> = {}): WebPlugin {
  return {
    id,
    icon: Smile,
    surface: "both",
    Tile: GenericTile,
    Page: GenericPage,
    ...over,
  };
}
const info = (id: string): PluginInfo => ({
  id,
  name: id.toUpperCase(),
  description: "",
});
const okSummary = (n: number): Summaries["results"][string] => ({
  status: "ok",
  summary: {
    metrics: {},
    attention: Array.from({ length: n }, (_, i) => ({
      id: `i${i}`,
      title: `item ${i}`,
      action: "open" as const,
    })),
  },
});
const boom = () => {
  throw new Error("exploded");
};

it("each launcher badge shows that plugin's own attention count", async () => {
  stubApi({
    plugins: [info("a"), info("b")],
    results: { a: okSummary(1), b: okSummary(3) },
  });
  renderApp({ desktop: true, webPlugins: [mk("a"), mk("b")] });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  const a = await launcher.findByRole("link", { name: /^A/ });
  const b = launcher.getByRole("link", { name: /^B/ });
  expect(await within(a).findByText("1")).toBeInTheDocument();
  expect(within(b).getByText("3")).toBeInTheDocument();
  expect(within(a).queryByText("3")).toBeNull();
  expect(within(b).queryByText("1")).toBeNull();
});

it("a desktop-only plugin is absent on phone and a mobile-only one on desktop", async () => {
  const plugins = [
    mk("deskonly", { surface: "desktop" }),
    mk("mobonly", { surface: "mobile" }),
  ];
  const results = { deskonly: okSummary(0), mobonly: okSummary(0) };
  stubApi({ plugins: [info("deskonly"), info("mobonly")], results });
  renderApp({ webPlugins: plugins });
  expect(await screen.findByText("MOBONLY")).toBeInTheDocument();
  expect(screen.queryByText("DESKONLY")).toBeNull();
  cleanup();

  renderApp({ desktop: true, webPlugins: plugins });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(await launcher.findByText("DESKONLY")).toBeInTheDocument();
  expect(launcher.queryByText("MOBONLY")).toBeNull();
});

it("an attention item opens the quick action it names, not the first", async () => {
  const sheet = (text: string) =>
    lazy(async () => ({ default: () => <p>{text}</p> }));
  const qa = (id: string) => ({
    id,
    label: `Action ${id}`,
    icon: Smile,
    Sheet: sheet(`sheet ${id}`),
    worksOffline: false,
  });
  const p = mk("q", { quickActions: [qa("one"), qa("two")] });
  stubApi({
    plugins: [info("q")],
    results: {
      q: {
        status: "ok",
        summary: {
          metrics: {},
          attention: [
            { id: "x", title: "Do two", action: "quick", quick_action: "two" },
          ],
        },
      },
    },
  });
  renderApp({ desktop: true, webPlugins: [p] });
  fireEvent.click(await screen.findByText("Do two"));
  const dialog = await screen.findByRole("dialog", { name: "Q · Action two" });
  expect(await within(dialog).findByText("sheet two")).toBeInTheDocument();
});

it("767px is the phone layout and 768px the desktop layout", async () => {
  stubApi();
  renderApp({ width: 767 });
  expect(await screen.findByRole("region", { name: "Tiles" })).toBeVisible();
  expect(screen.queryByRole("region", { name: "Apps" })).toBeNull();
  cleanup();

  renderApp({ width: 768 });
  expect(await screen.findByRole("region", { name: "Apps" })).toBeVisible();
  expect(screen.queryByRole("region", { name: "Tiles" })).toBeNull();
});

it("desktop launcher shows the per-plugin error state", async () => {
  stubApi({
    plugins: [info("a")],
    results: {
      a: { status: "error", kind: "failed", error: "Summary failed" },
    },
  });
  renderApp({ desktop: true, webPlugins: [mk("a")] });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(await launcher.findByText("Summary unavailable")).toBeInTheDocument();
});

it("a sync attention item links to /sync", async () => {
  stubApi({
    plugins: [info("a")],
    results: {
      a: {
        status: "ok",
        summary: {
          metrics: {},
          attention: [{ id: "s", title: "Sync me", action: "sync" }],
        },
      },
    },
  });
  renderApp({ desktop: true, webPlugins: [mk("a")] });
  const link = await screen.findByRole("link", { name: /Sync me/ });
  expect(link).toHaveAttribute("href", "/sync");
});

it("a failing summaries endpoint shows the tile error state", async () => {
  stubApi({ fail: ["summaries"] });
  renderApp();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Summary unavailable",
  );
  expect(screen.queryByText("Pings")).toBeNull();
});

it("requests summaries without a start/end window (server default applies)", async () => {
  stubApi();
  renderApp();
  await screen.findByText("Pings");
  const urls = fetchMock.mock.calls
    .map(([r]) => new URL((r as Request).url))
    .filter((u) => u.pathname === "/api/summaries");
  expect(urls.length).toBeGreaterThan(0);
  for (const u of urls) {
    expect(u.searchParams.has("start")).toBe(false);
    expect(u.searchParams.has("end")).toBe(false);
  }
});

// ---- B2: error boundaries ----

it("a throwing Tile shows the error state and the other tiles still render (phone)", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const dummyWeb = (await import("./registry")).plugins[0];
  stubApi({
    plugins: [dummyInfo, info("bad")],
    results: { dummy: dummySummary, bad: okSummary(0) },
  });
  renderApp({ webPlugins: [dummyWeb, mk("bad", { Tile: boom })] });
  expect(await screen.findByText("Pings")).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This tile failed to render",
  );
});

it("a throwing Page shows the error state inside the layout (desktop)", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const Bad = lazy(async () => ({ default: boom as () => never }));
  stubApi({ plugins: [info("bad")], results: { bad: okSummary(0) } });
  renderApp({
    desktop: true,
    path: "/apps/bad",
    webPlugins: [mk("bad", { Page: Bad })],
  });
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This app failed to load",
  );
  expect(
    within(screen.getByRole("navigation", { name: "Apps" })).getByRole("link", {
      name: /BAD/,
    }),
  ).toBeInTheDocument();
});

it("a throwing quick-action Sheet shows the error state in the dialog", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const BadSheet = lazy(async () => ({ default: boom as () => never }));
  const p = mk("bad", {
    quickActions: [
      {
        id: "go",
        label: "Go",
        icon: Smile,
        Sheet: BadSheet,
        worksOffline: false,
      },
    ],
  });
  stubApi({ plugins: [info("bad")], results: { bad: okSummary(0) } });
  renderApp({ webPlugins: [p] });
  fireEvent.click(await screen.findByRole("button", { name: "BAD: Go" }));
  const dialog = await screen.findByRole("dialog", { name: "BAD · Go" });
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "This action failed to load",
  );
});

// ---- B3: loading and error states ----

it("desktop home shows an error, not a false all-clear, when summaries fail", async () => {
  stubApi({ fail: ["summaries"] });
  renderApp({ desktop: true });
  const attention = within(
    await screen.findByRole("region", { name: "Attention" }),
  );
  expect(await attention.findByRole("alert")).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs attention.")).toBeNull();
});

it("desktop home shows loading, not a false all-clear, while summaries load", async () => {
  stubApi({ hang: ["summaries"] });
  renderApp({ desktop: true });
  const attention = within(
    await screen.findByRole("region", { name: "Attention" }),
  );
  expect(attention.getByText("Loading...")).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs attention.")).toBeNull();
});

it("/apps shows an error when the plugin list fails", async () => {
  stubApi({ fail: ["plugins"] });
  renderApp({ path: "/apps" });
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});

it("/apps shows loading while the plugin list loads", async () => {
  stubApi({ hang: ["plugins"] });
  renderApp({ path: "/apps" });
  expect(await screen.findByText("Loading...")).toBeInTheDocument();
});

it("/apps/:id shows an error, not 'App not found.', when the plugin list fails", async () => {
  stubApi({ fail: ["plugins"] });
  renderApp({ path: "/apps/dummy" });
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.queryByText("App not found.")).toBeNull();
});

it("/apps/:id shows loading while the plugin list loads", async () => {
  stubApi({ hang: ["plugins"] });
  renderApp({ path: "/apps/dummy" });
  expect(await screen.findByText("Loading...")).toBeInTheDocument();
  expect(screen.queryByText("App not found.")).toBeNull();
});

it("/apps/:id says 'App not found.' only once plugins loaded without it", async () => {
  stubApi();
  renderApp({ path: "/apps/nope" });
  expect(await screen.findByText("App not found.")).toBeInTheDocument();
});

// ---- S5, S6, S9, S10 ----

it("a quick attention item naming an unknown action falls back to the app link and warns", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  stubApi({
    plugins: [info("a")],
    results: {
      a: {
        status: "ok",
        summary: {
          metrics: {},
          attention: [
            {
              id: "x",
              title: "Mystery",
              action: "quick",
              quick_action: "ghost",
            },
          ],
        },
      },
    },
  });
  renderApp({ desktop: true, webPlugins: [mk("a")] });
  const link = await screen.findByRole("link", { name: /Mystery/ });
  expect(link).toHaveAttribute("href", "/apps/a");
  expect(warn).toHaveBeenCalledWith(expect.stringContaining("ghost"));
});

it("duplicate web plugin ids keep the first, warn, and render one entry", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
  renderApp({
    desktop: true,
    webPlugins: [mk("a"), mk("a", { surface: "desktop" })],
  });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(await launcher.findAllByRole("link", { name: /A/ })).toHaveLength(1);
  expect(warn).toHaveBeenCalledWith(expect.stringContaining('"a"'));
  expect(error).not.toHaveBeenCalled();
});

it("each registry mismatch warns exactly once per load", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  stubApi({
    plugins: [info("a"), info("server-only")],
    results: { a: okSummary(0) },
  });
  const app = renderApp({
    desktop: true,
    webPlugins: [mk("a"), mk("web-only")],
  });
  await screen.findByText("Nothing needs attention.");
  app.rerender();
  const count = (needle: string) =>
    warn.mock.calls.filter(([m]) => String(m).includes(needle)).length;
  expect(count("server-only")).toBe(1);
  expect(count("web-only")).toBe(1);
});

it("an unknown URL shows a friendly not-found page with a link home", async () => {
  stubApi();
  renderApp({ path: "/nope" });
  expect(
    await screen.findByRole("heading", { name: "Page not found" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go home" })).toHaveAttribute(
    "href",
    "/",
  );
});

// ---- focus trap ----

it("Tab and Shift+Tab cycle within the open Sheet", async () => {
  stubApi();
  renderApp();
  fireEvent.click(
    await screen.findByRole("button", { name: "Dummy: Send ping" }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: "Dummy · Send ping",
  });
  const close = within(dialog).getByRole("button", { name: "Close" });
  const send = await within(dialog).findByRole("button", { name: "Send" });

  send.focus();
  fireEvent.keyDown(document, { key: "Tab" });
  expect(close).toHaveFocus();
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(send).toHaveFocus();
});

// ---- review round 2 ----

it("closing the Sheet returns focus to the button that opened it", async () => {
  stubApi();
  renderApp();
  const opener = await screen.findByRole("button", {
    name: "Dummy: Send ping",
  });
  for (const close of [
    () => fireEvent.keyDown(document, { key: "Escape" }),
    () =>
      fireEvent.click(
        within(screen.getByRole("dialog")).getByRole("button", {
          name: "Close",
        }),
      ),
  ]) {
    opener.focus();
    fireEvent.click(opener);
    await screen.findByRole("dialog", { name: "Dummy · Send ping" });
    close();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus();
  }
});

it("the Close button has focus right after the Sheet opens", async () => {
  stubApi();
  renderApp();
  fireEvent.click(
    await screen.findByRole("button", { name: "Dummy: Send ping" }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: "Dummy · Send ping",
  });
  expect(within(dialog).getByRole("button", { name: "Close" })).toHaveFocus();
});

it("Tab from outside the open Sheet moves focus into it", async () => {
  stubApi();
  renderApp();
  const outside = await screen.findByRole("button", {
    name: "Dummy: Send ping",
  });
  fireEvent.click(outside);
  const dialog = await screen.findByRole("dialog", {
    name: "Dummy · Send ping",
  });
  const close = within(dialog).getByRole("button", { name: "Close" });
  const send = await within(dialog).findByRole("button", { name: "Send" });

  outside.focus();
  fireEvent.keyDown(document, { key: "Tab" });
  expect(close).toHaveFocus();
  outside.focus();
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(send).toHaveFocus();
});

const flaky = { failing: true };
const Flaky = () => {
  if (flaky.failing) throw new Error("exploded");
  return <p>recovered tile</p>;
};

it("an error boundary's Retry recovers once the child stops throwing", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  flaky.failing = true;
  stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
  renderApp({ webPlugins: [mk("a", { Tile: Flaky })] });
  const retry = await screen.findByRole("button", { name: "Retry" });
  flaky.failing = false;
  fireEvent.click(retry);
  expect(await screen.findByText("recovered tile")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

// A rejected React.lazy import stays rejected, so lazy surfaces only Reload,
// whatever the error says.
it.each([
  "Failed to fetch dynamically imported module",
  "something else entirely",
])("a lazy Page failing with %j offers Reload only", async (message) => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const reload = vi.fn();
  vi.stubGlobal("location", { ...window.location, reload });
  const Gone = lazy(() => Promise.reject(new TypeError(message)));
  stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
  renderApp({
    desktop: true,
    path: "/apps/a",
    webPlugins: [mk("a", { Page: Gone })],
  });
  const button = await screen.findByRole("button", { name: "Reload" });
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  fireEvent.click(button);
  expect(reload).toHaveBeenCalledTimes(1);
  vi.unstubAllGlobals();
});

it("a failing lazy MobilePage and quick-action Sheet offer Reload only", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const Bad = lazy(async () => ({ default: boom as () => never }));
  const p = mk("a", {
    MobilePage: Bad,
    quickActions: [
      { id: "go", label: "Go", icon: Smile, Sheet: Bad, worksOffline: false },
    ],
  });
  stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
  renderApp({ path: "/apps/a", webPlugins: [p] });
  expect(
    await screen.findByRole("button", { name: "Reload" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  cleanup();

  renderApp({ webPlugins: [p] });
  fireEvent.click(await screen.findByRole("button", { name: "A: Go" }));
  const dialog = await screen.findByRole("dialog", { name: "A · Go" });
  expect(
    await within(dialog).findByRole("button", { name: "Reload" }),
  ).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Retry" })).toBeNull();
});

it("navigating from a failed app page to a healthy one renders the healthy one", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const Bad = lazy(async () => ({ default: boom as () => never }));
  const Good = lazy(async () => ({ default: () => <p>b page body</p> }));
  stubApi({
    plugins: [info("a"), info("b")],
    results: { a: okSummary(0), b: okSummary(0) },
  });
  renderApp({
    desktop: true,
    path: "/apps/a",
    webPlugins: [mk("a", { Page: Bad }), mk("b", { Page: Good })],
  });
  await screen.findByRole("alert");
  fireEvent.click(
    within(screen.getByRole("navigation", { name: "Apps" })).getByRole("link", {
      name: /B/,
    }),
  );
  expect(await screen.findByText("b page body")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("the layout follows a live viewport change", async () => {
  stubApi();
  renderApp({ width: 375 });
  expect(await screen.findByRole("region", { name: "Tiles" })).toBeVisible();
  setWidth(1024);
  expect(await screen.findByRole("region", { name: "Apps" })).toBeVisible();
  expect(screen.queryByRole("region", { name: "Tiles" })).toBeNull();
  setWidth(375);
  expect(await screen.findByRole("region", { name: "Tiles" })).toBeVisible();
});

it("a failed refetch keeps the stale tile and shows the offline marker", async () => {
  stubApi();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  renderApp({ client });
  expect(await screen.findByText("Pings")).toBeInTheDocument();

  stubApi({ fail: ["summaries"] });
  await act(() => client.invalidateQueries({ queryKey: ["summaries"] }));
  expect(await screen.findByRole("status")).toHaveTextContent(
    "showing last known summaries",
  );
  expect(screen.getByText("Pings")).toBeInTheDocument();
  expect(screen.queryByText("Summary unavailable")).toBeNull();
});

it("registry warnings fire once each, not on every render (StrictMode)", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  stubApi({
    plugins: [info("a"), info("server-only")],
    results: {
      a: {
        status: "ok",
        summary: {
          metrics: {},
          attention: [
            {
              id: "x",
              title: "Mystery",
              action: "quick",
              quick_action: "ghost",
            },
          ],
        },
      },
    },
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  renderApp({
    desktop: true,
    strict: true,
    client,
    webPlugins: [mk("a"), mk("web-only")],
  });
  await screen.findByText("Mystery");
  // Unrelated re-renders: refetches that return identical data.
  await act(() => client.invalidateQueries());
  await screen.findByText("Mystery");
  const count = (needle: string) =>
    warn.mock.calls.filter(([m]) => String(m).includes(needle)).length;
  expect(count("server-only")).toBe(1);
  expect(count("web-only")).toBe(1);
  expect(count("ghost")).toBe(1);
});

it("a launcher link announces its attention count", async () => {
  stubApi();
  renderApp({ desktop: true });
  const launcher = within(await screen.findByRole("region", { name: "Apps" }));
  expect(
    await launcher.findByRole("link", {
      name: "Dummy, 2 items need attention",
    }),
  ).toBeInTheDocument();
});

it("phone quick actions with the same label are told apart by plugin", async () => {
  const qa = {
    id: "go",
    label: "Go",
    icon: Smile,
    Sheet: GenericPage,
    worksOffline: false,
  };
  stubApi({
    plugins: [info("a"), info("b")],
    results: { a: okSummary(0), b: okSummary(0) },
  });
  renderApp({
    webPlugins: [
      mk("a", { quickActions: [qa] }),
      mk("b", { quickActions: [qa] }),
    ],
  });
  expect(await screen.findByRole("button", { name: "A: Go" })).toBeVisible();
  expect(screen.getByRole("button", { name: "B: Go" })).toBeVisible();
});

it("a tile's Retry is not nested in a link, and the tile still opens the app", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  flaky.failing = true;
  stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
  renderApp({ webPlugins: [mk("a", { Tile: Flaky })] });
  const retry = await screen.findByRole("button", { name: "Retry" });
  expect(retry.closest("a")).toBeNull();
  const tiles = within(screen.getByRole("region", { name: "Tiles" }));
  expect(tiles.getByRole("link", { name: /A/ })).toHaveAttribute(
    "href",
    "/apps/a",
  );
});

it("a render failure and a failed fetch show different tile messages", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  stubApi({
    plugins: [info("bad"), info("gone")],
    results: {
      bad: okSummary(0),
      gone: { status: "error", kind: "failed", error: "Summary failed" },
    },
  });
  renderApp({ webPlugins: [mk("bad", { Tile: boom }), mk("gone")] });
  const alerts = await screen.findAllByRole("alert");
  expect(alerts).toHaveLength(2);
  expect(alerts[0]).toHaveTextContent("This tile failed to render");
  expect(alerts[1]).toHaveTextContent("Summary unavailable");
});

// ---- busy / timeout summaries ----

const errResult = (kind: "failed" | "timeout" | "invalid" | "busy") =>
  ({ status: "error", kind, error: kind }) as Summaries["results"][string];
const summaryCalls = () =>
  fetchMock.mock.calls.filter(
    ([r]) => new URL((r as Request).url).pathname === "/api/summaries",
  ).length;

for (const kind of ["busy", "timeout"] as const) {
  for (const desktop of [false, true]) {
    it(`a ${kind} summary shows "Still working" on ${desktop ? "desktop" : "phone"}`, async () => {
      stubApi({ plugins: [info("a")], results: { a: errResult(kind) } });
      renderApp({ desktop, webPlugins: [mk("a")] });
      expect(await screen.findByText(/Still working/)).toBeInTheDocument();
      expect(screen.queryByText("Summary unavailable")).toBeNull();
    });
  }
}

for (const kind of ["failed", "invalid"] as const) {
  it(`a ${kind} summary keeps "Summary unavailable"`, async () => {
    stubApi({ plugins: [info("a")], results: { a: errResult(kind) } });
    renderApp({ webPlugins: [mk("a")] });
    expect(await screen.findByText("Summary unavailable")).toBeInTheDocument();
    expect(screen.queryByText(/Still working/)).toBeNull();
  });
}

for (const desktop of [false, true]) {
  it(`Retry refetches summaries on ${desktop ? "desktop" : "phone"}`, async () => {
    stubApi({ plugins: [info("a")], results: { a: errResult("failed") } });
    renderApp({ desktop, webPlugins: [mk("a")] });
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(retry.closest("a")).toBeNull();
    const before = summaryCalls();
    fireEvent.click(retry);
    await vi.waitFor(() => expect(summaryCalls()).toBe(before + 1));
  });
}

it("a busy result is refetched automatically until it is ok", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    stubApi({ plugins: [info("a")], results: { a: errResult("busy") } });
    renderApp({ webPlugins: [mk("a")] });
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(await screen.findByText("generic tile body")).toBeInTheDocument();
    expect(screen.queryByText(/Still working/)).toBeNull();
    const settled = summaryCalls();
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(summaryCalls()).toBe(settled);
  } finally {
    vi.useRealTimers();
  }
});

const stubOne = (r: Summaries["results"][string]) =>
  stubApi({ plugins: [info("a")], results: { a: r } });

it("three consecutive busy results give up: Summary unavailable, no more polling", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    stubOne(errResult("busy"));
    renderApp({ webPlugins: [mk("a")] });
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(11000));
    expect(await screen.findByText("Summary unavailable")).toBeInTheDocument();
    expect(screen.queryByText(/Still working/)).toBeNull();
    const settled = summaryCalls();
    expect(settled).toBe(3);
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(summaryCalls()).toBe(settled);
  } finally {
    vi.useRealTimers();
  }
});

it("an ok result resets the busy count", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    stubOne(errResult("busy"));
    renderApp({ client, webPlugins: [mk("a")] });
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(5500)); // busy #2
    stubOne(okSummary(0));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("generic tile body")).toBeInTheDocument();
    stubOne(errResult("busy"));
    await act(() => client.invalidateQueries({ queryKey: ["summaries"] })); // busy #1 again
    await act(() => vi.advanceTimersByTimeAsync(5500)); // busy #2
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    expect(screen.queryByText("Summary unavailable")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("Retry after giving up fetches again and shows Still working if still busy", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    stubOne(errResult("timeout"));
    renderApp({ webPlugins: [mk("a")] });
    await act(() => vi.advanceTimersByTimeAsync(11000));
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(await screen.findByText("Summary unavailable")).toBeInTheDocument();
    const before = summaryCalls();
    fireEvent.click(retry);
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    expect(summaryCalls()).toBe(before + 1);
  } finally {
    vi.useRealTimers();
  }
});

// Summaries requests made after this call stay pending until resolved.
function holdSummaries() {
  const held: { req: Request; resolve: () => void }[] = [];
  const base = fetchMock.getMockImplementation() as (
    r: Request,
  ) => Promise<Response>;
  fetchMock.mockImplementation((r: Request) => {
    if (new URL(r.url).pathname !== "/api/summaries") return base(r);
    return new Promise<Response>((res, rej) => {
      r.signal.addEventListener("abort", () => rej(new Error("aborted")));
      held.push({ req: r, resolve: () => res(base(r) as Promise<Response>) });
    });
  });
  return held;
}

async function giveUp() {
  stubOne(errResult("busy"));
  renderApp({ webPlugins: [mk("a")] });
  expect(await screen.findByText(/Still working/)).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(11000));
  expect(await screen.findByText("Summary unavailable")).toBeInTheDocument();
  return screen.getByRole("button", { name: "Retry" });
}

it("Retry after giving up, with the plugin still busy, gives up again and stops polling", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const retry = await giveUp();
    fireEvent.click(retry);
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(11000));
    expect(await screen.findByText("Summary unavailable")).toBeInTheDocument();
    const settled = summaryCalls();
    await act(() => vi.advanceTimersByTimeAsync(30000));
    expect(summaryCalls()).toBe(settled);
  } finally {
    vi.useRealTimers();
  }
});

it("the desktop launcher's Retry works while the plugin is still busy", async () => {
  stubOne(errResult("busy"));
  renderApp({ desktop: true, webPlugins: [mk("a")] });
  expect(await screen.findByText(/Still working/)).toBeInTheDocument();
  const retry = await screen.findByRole("button", { name: "Retry" });
  const before = summaryCalls();
  fireEvent.click(retry);
  await vi.waitFor(() => expect(summaryCalls()).toBe(before + 1));
});

it("a double-click on Retry still restarts the busy count", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const retry = await giveUp();
    const held = holdSummaries();
    fireEvent.click(retry);
    fireEvent.click(retry);
    // The api client's middleware starts fetch a microtask after the click.
    await vi.waitFor(() => expect(held).toHaveLength(2));
    for (const h of held) await act(async () => h.resolve());
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    const before = summaryCalls();
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(summaryCalls()).toBeGreaterThan(before);
  } finally {
    vi.useRealTimers();
  }
});

it("a cancelled summaries fetch is aborted", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const retry = await giveUp();
    const held = holdSummaries();
    fireEvent.click(retry);
    fireEvent.click(retry);
    await vi.waitFor(() => expect(held).toHaveLength(2));
    expect(held[0].req.signal.aborted).toBe(true);
    expect(held[1].req.signal.aborted).toBe(false);
  } finally {
    vi.useRealTimers();
  }
});

it("a Retry aborted by leaving Home still restarts the busy count", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const retry = await giveUp();
    const held = holdSummaries();
    fireEvent.click(retry);
    await vi.waitFor(() => expect(held).toHaveLength(1));
    const tabs = within(screen.getByRole("navigation", { name: "Primary" }));
    fireEvent.click(tabs.getByRole("link", { name: "Apps" }));
    await vi.waitFor(() => expect(held[0].req.signal.aborted).toBe(true));
    fireEvent.click(tabs.getByRole("link", { name: "Home" }));
    await vi.waitFor(() => expect(held).toHaveLength(2));
    await act(async () => held[1].resolve());
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    expect(screen.queryByText("Summary unavailable")).toBeNull();
    const before = summaryCalls();
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(summaryCalls()).toBeGreaterThan(before);
  } finally {
    vi.useRealTimers();
  }
});

it("a Retry whose fetch fails still restarts the busy count", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const retry = await giveUp();
    stubApi({ plugins: [info("a")], fail: ["summaries"] });
    const before = summaryCalls();
    fireEvent.click(retry);
    await vi.waitFor(() => expect(summaryCalls()).toBe(before + 1));
    expect(
      await screen.findByText(/showing last known summaries/),
    ).toBeInTheDocument();
    stubOne(errResult("busy"));
    await act(() => vi.advanceTimersByTimeAsync(POLL + 500));
    expect(await screen.findByText(/Still working/)).toBeInTheDocument();
    expect(screen.queryByText("Summary unavailable")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("an all-ok result is not refetched on a timer", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    stubApi({ plugins: [info("a")], results: { a: okSummary(0) } });
    renderApp({ webPlugins: [mk("a")] });
    expect(await screen.findByText("generic tile body")).toBeInTheDocument();
    const settled = summaryCalls();
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(summaryCalls()).toBe(settled);
  } finally {
    vi.useRealTimers();
  }
});

it("phone quick actions show the plugin name visibly", async () => {
  const qa = {
    id: "go",
    label: "Go",
    icon: Smile,
    Sheet: lazy(async () => ({ default: () => <p>s</p> })),
    worksOffline: false,
  };
  stubApi({
    plugins: [info("a"), info("b")],
    results: { a: okSummary(0), b: okSummary(0) },
  });
  renderApp({
    webPlugins: [
      mk("a", { quickActions: [qa] }),
      mk("b", { quickActions: [qa] }),
    ],
  });
  const a = await screen.findByRole("button", { name: "A: Go" });
  expect(a.textContent).toMatch(/A\s*·?\s*Go/);
  expect(screen.getByRole("button", { name: "B: Go" }).textContent).toMatch(
    /B\s*·?\s*Go/,
  );
});

it("the quick-action Sheet title carries the plugin name on phone and desktop", async () => {
  for (const desktop of [false, true]) {
    stubApi({
      plugins: [info("a")],
      results: {
        a: {
          status: "ok",
          summary: {
            metrics: {},
            attention: [
              { id: "x", title: "Do go", action: "quick", quick_action: "go" },
            ],
          },
        },
      },
    });
    const qa = {
      id: "go",
      label: "Go",
      icon: Smile,
      Sheet: lazy(async () => ({ default: () => <p>s</p> })),
      worksOffline: false,
    };
    renderApp({
      desktop,
      webPlugins: [mk("a", { quickActions: [qa] })],
    });
    fireEvent.click(
      desktop
        ? await screen.findByText("Do go")
        : await screen.findByRole("button", { name: "A: Go" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "A · Go" });
    expect(within(dialog).getByText("A · Go")).toBeVisible();
    cleanup();
  }
});

const newClient = () =>
  new QueryClient({ defaultOptions: { queries: { retry: false } } });
const refetch = (client: QueryClient, key: string) =>
  act(() => client.refetchQueries({ queryKey: [key] }));

for (const desktop of [false, true]) {
  const surface = desktop ? "desktop" : "phone";

  it(`a failed plugins refetch keeps the cached apps on ${surface} home`, async () => {
    const client = newClient();
    stubApi();
    renderApp({ desktop, client });
    expect((await screen.findAllByText("Dummy")).length).toBeGreaterThan(0);
    stubApi({ fail: ["plugins"] });
    await refetch(client, "plugins");
    expect(
      await screen.findByText(/showing last known apps/),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Dummy").length).toBeGreaterThan(0);
    expect(screen.queryByText("Could not load apps.")).toBeNull();
  });

  it(`a failed summaries refetch keeps the cached summaries on ${surface}`, async () => {
    const client = newClient();
    stubApi();
    renderApp({ desktop, client });
    const shown = desktop ? "Review dummy settings" : "Pings";
    expect(await screen.findByText(shown)).toBeInTheDocument();
    stubApi({ fail: ["summaries"] });
    await refetch(client, "summaries");
    expect(
      await screen.findByText(/showing last known summaries/),
    ).toBeInTheDocument();
    expect(screen.getByText(shown)).toBeInTheDocument();
    expect(screen.queryByText("Could not load summaries.")).toBeNull();
  });

  it(`Retry recovers a failed initial plugins load on ${surface}`, async () => {
    stubApi({ fail: ["plugins"] });
    renderApp({ desktop });
    expect(await screen.findByText("Could not load apps.")).toBeInTheDocument();
    stubApi();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect((await screen.findAllByText("Dummy")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Could not load apps.")).toBeNull();
  });
}

it("Retry recovers a failed initial summaries load on desktop", async () => {
  stubApi({ fail: ["summaries"] });
  renderApp({ desktop: true });
  expect(
    await screen.findByText("Could not load summaries."),
  ).toBeInTheDocument();
  stubApi();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Review dummy settings")).toBeInTheDocument();
});

for (const path of ["/apps", "/apps/other"]) {
  it(`${path} keeps rendering cached apps after a failed refetch`, async () => {
    const client = newClient();
    stubApi({
      plugins: [dummyInfo, { ...dummyInfo, id: "other", name: "Other" }],
    });
    renderApp({ desktop: true, path, client, webPlugins: [other] });
    await vi.waitFor(() =>
      expect(client.getQueryData(["plugins"])).toBeDefined(),
    );
    stubApi({ fail: ["plugins"] });
    await refetch(client, "plugins");
    expect(
      await screen.findByText(/showing last known apps/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Could not load apps.")).toBeNull();
    expect(
      path === "/apps"
        ? (await screen.findAllByRole("link", { name: /Other/ })).at(0)
        : await screen.findByText("other page"),
    ).toBeInTheDocument();
  });
}

it("on an app page only the plugin's sidebar link is the current page", async () => {
  stubApi();
  renderApp({ desktop: true, path: "/apps/dummy" });
  await screen.findByText("Hello from the dummy plugin");
  expect(document.querySelectorAll('a[aria-current="page"]')).toHaveLength(1);
  expect(
    within(screen.getByRole("navigation", { name: "Apps" })).getByRole("link", {
      name: "Dummy",
    }),
  ).toHaveAttribute("aria-current", "page");
});

it("a mobile-only plugin page on desktop marks the Apps nav item current", async () => {
  stubApi({ plugins: [info("m"), info("d")] });
  renderApp({
    desktop: true,
    path: "/apps/m",
    webPlugins: [mk("m", { surface: "mobile" }), mk("d")],
  });
  await screen.findByText("generic page body");
  const current = document.querySelectorAll('a[aria-current="page"]');
  expect(current).toHaveLength(1);
  expect(current[0]).toHaveTextContent("Apps");
});

// ---- stale marker: Retry + polling ----

const POLL = 10000;
const callsTo = (path: string) =>
  fetchMock.mock.calls.filter(
    ([r]) => new URL((r as Request).url).pathname === path,
  ).length;

for (const desktop of [false, true]) {
  const surface = desktop ? "desktop" : "phone";
  for (const [key, what, path] of [
    ["plugins", "apps", "/api/plugins"],
    ["summaries", "summaries", "/api/summaries"],
  ] as const) {
    it(`the offline ${what} marker has Retry and clears on its own on ${surface}`, async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const client = newClient();
        stubApi();
        renderApp({ desktop, client });
        await vi.waitFor(() =>
          expect(client.getQueryData([key])).toBeDefined(),
        );
        stubApi({ fail: [key] });
        await refetch(client, key);
        const marker = await screen.findByText(
          new RegExp(`showing last known ${what}`),
        );
        const retry = within(marker.parentElement as HTMLElement).getByRole(
          "button",
          { name: "Retry" },
        );
        // Retry while still offline fetches again.
        const before = callsTo(path);
        fireEvent.click(retry);
        await vi.waitFor(() => expect(callsTo(path)).toBeGreaterThan(before));
        expect(
          await screen.findByText(/showing last known/),
        ).toBeInTheDocument();
        // API recovers: the poll clears the marker, no focus event.
        stubApi();
        await act(() => vi.advanceTimersByTimeAsync(POLL + 500));
        await vi.waitFor(() =>
          expect(screen.queryByText(/showing last known/)).toBeNull(),
        );
      } finally {
        vi.useRealTimers();
      }
    });
  }
}

// ---- production retry settings (the default) ----

const prodClient = () => new QueryClient();

it("Retry on the offline summaries marker keeps the marker through the retry window", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const client = prodClient();
    stubApi();
    renderApp({ client });
    await vi.waitFor(() =>
      expect(client.getQueryData(["summaries"])).toBeDefined(),
    );
    stubApi({ fail: ["summaries"] });
    void client.refetchQueries({ queryKey: ["summaries"] });
    await act(() => vi.advanceTimersByTimeAsync(8000));
    const marker = () => screen.queryByText(/showing last known summaries/);
    expect(marker()).toBeInTheDocument();
    const held = holdSummaries();
    fireEvent.click(
      within(marker()?.parentElement as HTMLElement).getByRole("button", {
        name: "Retry",
      }),
    );
    // The Retry fetch is still in flight: the marker must stay.
    await vi.waitFor(() => expect(held).toHaveLength(1));
    await act(() => vi.advanceTimersByTimeAsync(100));
    expect(marker()).toBeInTheDocument();
    await act(async () => held[0].resolve());
    for (const ms of [100, 1000, 2000, 4000, 4000]) {
      await act(() => vi.advanceTimersByTimeAsync(ms));
      expect(marker()).toBeInTheDocument();
    }
  } finally {
    vi.useRealTimers();
  }
});

it("a first load with nothing cached retries on its own and renders", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    stubApi();
    const ok = fetchMock.getMockImplementation() as (
      r: Request,
    ) => Promise<Response>;
    let failed = 0;
    fetchMock.mockImplementation(async (r: Request) => {
      if (!failed++) return new Response("boom", { status: 500 });
      return ok(r);
    });
    renderApp({ client: prodClient(), webPlugins: [mk("dummy")] });
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("generic tile body")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

for (const [key, path] of [
  ["plugins", "/api/plugins"],
  ["summaries", "/api/summaries"],
] as const) {
  it(`stale ${key} polling sends one request per poll, no retry bursts`, async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const client = prodClient();
      stubApi();
      renderApp({ client });
      await vi.waitFor(() => expect(client.getQueryData([key])).toBeDefined());
      stubApi({ fail: [key] });
      void client.refetchQueries({ queryKey: [key] });
      await act(() => vi.advanceTimersByTimeAsync(100));
      const before = callsTo(path);
      await act(() => vi.advanceTimersByTimeAsync(25000));
      expect(callsTo(path) - before).toBeLessThanOrEqual(3);
    } finally {
      vi.useRealTimers();
    }
  });
}

it("a healthy /api/plugins is not polled", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const client = prodClient();
    stubApi();
    renderApp({ client });
    await vi.waitFor(() =>
      expect(client.getQueryData(["plugins"])).toBeDefined(),
    );
    const before = callsTo("/api/plugins");
    await act(() => vi.advanceTimersByTimeAsync(POLL * 4));
    expect(callsTo("/api/plugins")).toBe(before);
  } finally {
    vi.useRealTimers();
  }
});

it("a cancelled plugins fetch is aborted", async () => {
  const held: Request[] = [];
  fetchMock.mockImplementation(async (r: Request) => {
    const { pathname } = new URL(r.url);
    // Signed in: plugins load only with a session.
    if (pathname === "/api/auth/me")
      return Response.json({ expiresAt: "2030-01-01T00:00:00Z" });
    if (pathname === "/api/plugins") held.push(r);
    return new Promise<Response>(() => {});
  });
  const client = prodClient();
  renderApp({ client });
  await vi.waitFor(() => expect(held).toHaveLength(1));
  await client.cancelQueries({ queryKey: ["plugins"] });
  expect(held[0].signal.aborted).toBe(true);
});
