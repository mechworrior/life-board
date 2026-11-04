import type { PluginInfo, Summaries } from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { Smile } from "lucide-react";
import { lazy } from "react";
import { afterEach, expect, it, vi } from "vitest";
import type { WebPlugin } from "./plugin";
import { PluginsProvider } from "./plugins-context";
import { routeTree } from "./routeTree.gen";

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

// Evaluates "(min-width: Npx)" against a configurable viewport width.
function setWidth(width: number) {
  window.matchMedia = ((query: string) => ({
    matches: width >= Number(/min-width:\s*(\d+)px/.exec(query)?.[1]),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia;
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

function renderApp({
  desktop = false,
  width,
  path = "/",
  webPlugins,
}: {
  desktop?: boolean;
  width?: number;
  path?: string;
  webPlugins?: WebPlugin[];
} = {}) {
  if (width === undefined) setDesktop(desktop);
  else setWidth(width);
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <PluginsProvider plugins={webPlugins}>
        <RouterProvider router={router} />
      </PluginsProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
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

  fireEvent.click(screen.getByRole("button", { name: "Send ping" }));
  const dialog = await screen.findByRole("dialog", { name: "Send ping" });
  expect(dialog).toBeVisible();
  expect(await within(dialog).findByLabelText("Note")).toBeInTheDocument();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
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
    await screen.findByRole("dialog", { name: "Send ping" }),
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
  const dialog = await screen.findByRole("dialog", { name: "Action two" });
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
    "Summary unavailable",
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
    "Summary unavailable",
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
  fireEvent.click(await screen.findByRole("button", { name: "Go" }));
  const dialog = await screen.findByRole("dialog", { name: "Go" });
  expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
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
  renderApp({ desktop: true, webPlugins: [mk("a"), mk("web-only")] });
  await screen.findByText("Nothing needs attention.");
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
  fireEvent.click(await screen.findByRole("button", { name: "Send ping" }));
  const dialog = await screen.findByRole("dialog", { name: "Send ping" });
  const close = within(dialog).getByRole("button", { name: "Close" });
  const send = await within(dialog).findByRole("button", { name: "Send" });

  send.focus();
  fireEvent.keyDown(document, { key: "Tab" });
  expect(close).toHaveFocus();
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(send).toHaveFocus();
});
