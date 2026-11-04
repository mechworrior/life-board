import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PluginsProvider } from "@/plugins-context";
import { routeTree } from "@/routeTree.gen";
import { type PasskeyClient, PasskeyProvider } from "./passkey";

const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

const me = { expiresAt: "2030-01-01T00:00:00Z" };
const range = { start: "2026-01-01T00:00:00Z", end: "2026-01-02T00:00:00Z" };
const beginResponse = { flowId: "flow-1", options: { challenge: "c" } };

type Calls = { path: string; body: unknown }[];

// Answers the auth routes; `me` and `summaries` set the status each returns.
function stubApi({
  meStatus = 401,
  summariesStatus = 200,
  finishStatus = 200,
}: {
  meStatus?: number;
  summariesStatus?: number;
  finishStatus?: number;
} = {}) {
  const calls: Calls = [];
  fetchMock.mockImplementation(async (input: Request) => {
    const { pathname } = new URL(input.url);
    const text = input.method === "GET" ? "" : await input.clone().text();
    calls.push({ path: pathname, body: text ? JSON.parse(text) : undefined });
    if (pathname === "/api/auth/me")
      return meStatus === 200
        ? Response.json(me)
        : new Response("", { status: meStatus });
    if (pathname.endsWith("/begin")) return Response.json(beginResponse);
    if (pathname.endsWith("/finish"))
      return finishStatus === 200
        ? Response.json(me)
        : Response.json(
            { detail: "Passkeys are not available yet" },
            { status: finishStatus },
          );
    if (pathname === "/api/plugins") return Response.json([]);
    if (pathname === "/api/summaries")
      return summariesStatus === 200
        ? Response.json({ range, results: {} })
        : new Response("", { status: summariesStatus });
    return new Response("not found", { status: 404 });
  });
  return calls;
}

function fakePasskey(): PasskeyClient {
  return {
    isSupported: () => true,
    register: vi.fn(async () => ({ id: "reg" }) as never),
    authenticate: vi.fn(async () => ({ id: "auth" }) as never),
  };
}

function renderApp(path: string, passkey?: PasskeyClient) {
  const queryClient = new QueryClient();
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(
    <QueryClientProvider client={queryClient}>
      <PasskeyProvider client={passkey}>
        <PluginsProvider plugins={[]}>
          <RouterProvider router={router} />
        </PluginsProvider>
      </PasskeyProvider>
    </QueryClientProvider>,
  );
  return router;
}

afterEach(() => {
  fetchMock.mockReset();
  vi.restoreAllMocks();
});

it("the login page has no app chrome", async () => {
  stubApi();
  renderApp("/login");
  expect(
    await screen.findByRole("heading", { name: "Sign in to Life-Board" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("navigation", { name: "Primary" })).toBeNull();
});

it("login runs begin, authenticate, finish and lands on the redirect target", async () => {
  const calls = stubApi();
  const passkey = fakePasskey();
  const router = renderApp("/login?redirect=%2Fsettings", passkey);

  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with passkey" }),
  );
  await waitFor(() => expect(router.state.location.pathname).toBe("/settings"));
  expect(passkey.authenticate).toHaveBeenCalledWith(beginResponse.options);
  expect(calls.filter((c) => c.path.startsWith("/api/auth/login"))).toEqual([
    { path: "/api/auth/login/begin", body: undefined },
    {
      path: "/api/auth/login/finish",
      body: { flowId: "flow-1", credential: { id: "auth" } },
    },
  ]);
});

it("the stub client shows its message in an alert", async () => {
  stubApi();
  renderApp("/login");
  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with passkey" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Passkeys are not available yet",
  );
});

it("setup-token registration sends the token to begin and finish", async () => {
  const calls = stubApi();
  const passkey = fakePasskey();
  const router = renderApp("/login", passkey);

  fireEvent.change(await screen.findByLabelText("Setup token"), {
    target: { value: "tok-123" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set up passkey" }));
  await waitFor(() => expect(router.state.location.pathname).toBe("/"));
  expect(passkey.register).toHaveBeenCalledWith(beginResponse.options);
  const reg = calls.filter((c) => c.path.startsWith("/api/auth/register"));
  expect(reg.map((c) => (c.body as { setupToken: string }).setupToken)).toEqual(
    ["tok-123", "tok-123"],
  );
});

it.each(["//evil.example", "https://evil.example"])(
  "redirect %s lands on /",
  async (redirect) => {
    stubApi();
    const router = renderApp(
      `/login?redirect=${encodeURIComponent(redirect)}`,
      fakePasskey(),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Sign in with passkey" }),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(router.state.location.href).toBe("/");
  },
);
