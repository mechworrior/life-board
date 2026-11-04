import type { PluginInfo, Summaries } from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { fireEvent, render, screen, within } from "@testing-library/react";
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

function setDesktop(desktop: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: desktop,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia;
}

function stubApi({
  plugins = [dummyInfo],
  results = { dummy: dummySummary },
}: {
  plugins?: PluginInfo[];
  results?: Summaries["results"];
} = {}) {
  fetchMock.mockImplementation(async (input: Request) => {
    const { pathname } = new URL(input.url);
    if (pathname === "/api/auth/me")
      return Response.json({ expiresAt: "2030-01-01T00:00:00Z" });
    if (pathname === "/api/plugins") return Response.json(plugins);
    if (pathname === "/api/summaries") return Response.json({ range, results });
    if (pathname === "/api/dummy/hello")
      return Response.json({ message: "Hello from the dummy plugin" });
    return new Response("not found", { status: 404 });
  });
}

function renderApp({
  desktop = false,
  path = "/",
  webPlugins,
}: {
  desktop?: boolean;
  path?: string;
  webPlugins?: WebPlugin[];
} = {}) {
  setDesktop(desktop);
  const queryClient = new QueryClient();
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(
    <QueryClientProvider client={queryClient}>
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
  expect(screen.getByText("Nothing needs attention.")).toBeInTheDocument();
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
      other: { status: "error", kind: "failed", error: "boom" },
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
