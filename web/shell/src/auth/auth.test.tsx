import { UNAUTHORIZED_EVENT } from "@lifeboard/api-client";
import dummyWeb from "@lifeboard/plugin-dummy";
import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { Fragment, StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { App, setupApp } from "@/app-setup";
import { safeRedirect } from "@/screens/login";
import type { PasskeyClient } from "./passkey";
import { meQueryOptions } from "./session";

const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

const me = { expiresAt: "2030-01-01T00:00:00Z" };
const range = { start: "2026-01-01T00:00:00Z", end: "2026-01-02T00:00:00Z" };
const beginResponse = { flowId: "flow-1", options: { challenge: "c" } };

type Calls = { path: string; body: unknown }[];

// A request loop (e.g. 401 → endSession → refetch → 401) never yields to the
// test timeout, so past this many requests per test the stub stops answering.
const MAX_REQUESTS = 300;
let requests = 0;

const okResults = {
  dummy: {
    status: "ok" as const,
    summary: { metrics: { pings: 3, streak_days: 5 }, attention: [] },
  },
};

// Answers the auth routes; `me` and `summaries` set the status each returns.
// Like the server, data routes answer 401 until there is a session.
function stubApi({
  meStatus = 401,
  pluginsStatus = 200,
  summariesStatus = 200,
  beginStatus = 200,
  finishStatus = 200,
  finishDetail = "Finish failed",
  logoutStatus = 204,
}: {
  meStatus?: number; // 0 = network error
  pluginsStatus?: number;
  summariesStatus?: number;
  beginStatus?: number; // an error answers a 422-style array detail
  finishStatus?: number;
  finishDetail?: string;
  logoutStatus?: number; // 0 = network error
} = {}) {
  const calls: Calls = [];
  let session = meStatus === 200;
  fetchMock.mockImplementation(async (input: Request) => {
    if (++requests > MAX_REQUESTS) return new Promise<Response>(() => {});
    const { pathname } = new URL(input.url);
    const text = input.method === "GET" ? "" : await input.clone().text();
    calls.push({ path: pathname, body: text ? JSON.parse(text) : undefined });
    if (pathname === "/api/auth/logout") {
      if (logoutStatus === 0) throw new TypeError("network down");
      if (logoutStatus !== 204)
        return new Response("", { status: logoutStatus });
      session = false;
      return new Response(null, { status: 204 });
    }
    if (pathname === "/api/auth/me") {
      if (meStatus === 0) throw new TypeError("network down");
      if (meStatus !== 200 && meStatus !== 401)
        return new Response("", { status: meStatus });
      return session ? Response.json(me) : new Response("", { status: 401 });
    }
    if (pathname.endsWith("/begin")) {
      if (beginStatus !== 200)
        return Response.json(
          { detail: [{ type: "string_pattern_mismatch", loc: ["body"] }] },
          { status: beginStatus },
        );
      return Response.json(beginResponse);
    }
    if (pathname.endsWith("/finish")) {
      if (finishStatus !== 200)
        return Response.json(
          { detail: finishDetail },
          { status: finishStatus },
        );
      session = true;
      return Response.json(me);
    }
    if (!session) return new Response("", { status: 401 });
    if (pathname === "/api/plugins")
      return pluginsStatus === 200
        ? Response.json([{ id: "dummy", name: "Dummy", description: "d" }])
        : new Response("", { status: pluginsStatus });
    if (pathname === "/api/summaries")
      return summariesStatus === 200
        ? Response.json({ range, results: okResults })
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

const cleanups: (() => void)[] = [];
// The scaffold template stands in for a registered plugin.
const plugins = [dummyWeb];

function renderApp(
  path: string,
  passkey?: PasskeyClient,
  strict = false,
  // Production retry counts, without the backoff waits.
  queryClient = new QueryClient({
    defaultOptions: { queries: { retryDelay: 0 } },
  }),
) {
  const app = setupApp({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
    plugins,
  });
  cleanups.push(app.cleanup);
  const Root = strict ? StrictMode : Fragment;
  render(
    <Root>
      <App app={app} passkey={passkey} plugins={plugins} />
    </Root>,
  );
  return app.router;
}

afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup();
  const made = requests;
  requests = 0;
  expect(made, "requests (a loop?)").toBeLessThanOrEqual(MAX_REQUESTS);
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

it("a client error shows its message in an alert", async () => {
  stubApi();
  const passkey = fakePasskey();
  vi.mocked(passkey.authenticate).mockRejectedValue(
    new Error("Passkey request was cancelled or timed out."),
  );
  renderApp("/login", passkey);
  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with passkey" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Passkey request was cancelled or timed out.",
  );
});

it.each([
  [401, "Authentication failed"],
  [403, "Setup token is invalid or expired"],
  [409, "Passkey already registered"],
])("a server %i shows its detail in the alert", async (status, detail) => {
  stubApi({ finishStatus: status, finishDetail: detail });
  renderApp("/login", fakePasskey());
  fireEvent.change(await screen.findByLabelText("Setup token"), {
    target: { value: "tok" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set up passkey" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(detail);
});

it.each(["begin", "finish"])(
  "a 422 with an array detail from register/%s shows the malformed message",
  async (step) => {
    stubApi(
      step === "begin"
        ? { beginStatus: 422 }
        : { finishStatus: 422, finishDetail: "ignored" },
    );
    renderApp("/login", fakePasskey());
    fireEvent.change(await screen.findByLabelText("Setup token"), {
      target: { value: "a+b c" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Set up passkey" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Setup token is malformed. Copy it again from make issue-setup-token.",
    );
  },
);

it("typing in the setup token input clears the alert", async () => {
  stubApi({ finishStatus: 403, finishDetail: "Setup token is invalid" });
  renderApp("/login", fakePasskey());
  const input = await screen.findByLabelText("Setup token");
  fireEvent.change(input, { target: { value: "tok" } });
  fireEvent.click(screen.getByRole("button", { name: "Set up passkey" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  fireEvent.change(input, { target: { value: "tok2" } });
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
});

it("editing the token while registration is pending still lands on the redirect", async () => {
  stubApi();
  const passkey = fakePasskey();
  let resolve: (value: never) => void = () => {};
  vi.mocked(passkey.register).mockReturnValue(
    new Promise<never>((r) => {
      resolve = r;
    }),
  );
  const router = renderApp("/login?redirect=%2Fsettings", passkey);
  const input = await screen.findByLabelText("Setup token");
  fireEvent.change(input, { target: { value: "tok" } });
  fireEvent.click(screen.getByRole("button", { name: "Set up passkey" }));
  await waitFor(() => expect(passkey.register).toHaveBeenCalled());
  expect(input).toHaveAttribute("readonly");
  expect(
    screen.getByRole("button", { name: "Sign in with passkey" }),
  ).toBeDisabled();
  fireEvent.change(input, { target: { value: "tok2" } });
  resolve({ id: "reg" } as never);
  await waitFor(() => expect(router.state.location.pathname).toBe("/settings"));
});

it("two synchronous submits start one registration ceremony", async () => {
  const calls = stubApi();
  const passkey = fakePasskey();
  const router = renderApp("/login", passkey);
  const input = await screen.findByLabelText("Setup token");
  fireEvent.change(input, { target: { value: "tok" } });
  const form = input.closest("form") as HTMLFormElement;
  // One act: React has no chance to re-render between the two, as with a fast double-click.
  act(() => {
    fireEvent.submit(form);
    fireEvent.submit(form);
  });
  await waitFor(() => expect(router.state.location.pathname).toBe("/"));
  expect(passkey.register).toHaveBeenCalledTimes(1);
  expect(
    calls.filter((c) => c.path === "/api/auth/register/begin"),
  ).toHaveLength(1);
});

it("two synchronous sign-in clicks start one login ceremony", async () => {
  const calls = stubApi();
  const passkey = fakePasskey();
  const router = renderApp("/login", passkey);
  const button = await screen.findByRole("button", {
    name: "Sign in with passkey",
  });
  act(() => {
    fireEvent.click(button);
    fireEvent.click(button);
  });
  await waitFor(() => expect(router.state.location.pathname).toBe("/"));
  expect(passkey.authenticate).toHaveBeenCalledTimes(1);
  expect(calls.filter((c) => c.path === "/api/auth/login/begin")).toHaveLength(
    1,
  );
});

it("the token input keeps focus through a pending and a cancelled registration", async () => {
  stubApi();
  const passkey = fakePasskey();
  let reject: (error: Error) => void = () => {};
  vi.mocked(passkey.register).mockReturnValue(
    new Promise<never>((_, r) => {
      reject = r;
    }),
  );
  renderApp("/login", passkey);
  const input = await screen.findByLabelText("Setup token");
  fireEvent.change(input, { target: { value: "tok" } });
  input.focus();
  fireEvent.submit(input.closest("form") as HTMLFormElement);
  await waitFor(() => expect(passkey.register).toHaveBeenCalled());
  expect(input).toHaveAttribute("readonly");
  expect(input).toHaveAttribute("aria-disabled", "true");
  expect(document.activeElement).toBe(input);
  reject(new Error("Passkey request was cancelled or timed out."));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(input).not.toHaveAttribute("readonly");
  expect(document.activeElement).toBe(input);
});

it("an unsupported browser shows a notice and disables both buttons", async () => {
  stubApi();
  const passkey = { ...fakePasskey(), isSupported: () => false };
  renderApp("/login", passkey);
  expect(
    await screen.findByText("This browser doesn't support passkeys."),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "Sign in with passkey" }),
  ).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Setup token"), {
    target: { value: "tok" },
  });
  expect(screen.getByRole("button", { name: "Set up passkey" })).toBeDisabled();
});

it("a supported browser shows no notice and enables the buttons", async () => {
  stubApi();
  renderApp("/login", fakePasskey());
  const signIn = await screen.findByRole("button", {
    name: "Sign in with passkey",
  });
  expect(signIn).toBeEnabled();
  expect(
    screen.queryByText("This browser doesn't support passkeys."),
  ).toBeNull();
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

it("visiting / unauthenticated shows login and keeps the redirect", async () => {
  stubApi({ meStatus: 401 });
  const router = renderApp("/");
  expect(
    await screen.findByRole("heading", { name: "Sign in to Life-Board" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/login");
  expect(router.state.location.search).toEqual({ redirect: "/" });
});

it("visiting / authenticated shows home", async () => {
  stubApi({ meStatus: 200 });
  renderApp("/");
  expect(
    await screen.findByRole("navigation", { name: "Primary" }),
  ).toBeInTheDocument();
  expect(screen.queryByText("Sign in to Life-Board")).toBeNull();
});

it("a later 401 from a data request redirects to login", async () => {
  stubApi({ meStatus: 200, summariesStatus: 401 });
  const router = renderApp("/");
  expect(
    await screen.findByRole("heading", { name: "Sign in to Life-Board" }),
  ).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/login");
  expect(router.state.location.search).toEqual({ redirect: "/" });
});

it("logout from Settings posts logout, clears the session and goes to login", async () => {
  const calls = stubApi({ meStatus: 200 });
  const router = renderApp("/settings");
  fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
  expect(
    await screen.findByRole("heading", { name: "Sign in to Life-Board" }),
  ).toBeInTheDocument();
  expect(calls.some((c) => c.path === "/api/auth/logout")).toBe(true);
  expect(router.state.location.pathname).toBe("/login");
});

const deepLink = "/apps/dummy?x=1";
const loginHeading = { name: "Sign in to Life-Board" };

it("the guard keeps a deep link as the redirect and login returns to it", async () => {
  stubApi();
  const router = renderApp(deepLink, fakePasskey());
  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with passkey" }),
  );
  await waitFor(() =>
    expect(router.state.location.pathname).toBe("/apps/dummy"),
  );
  expect(router.state.location.href).toBe(deepLink);
});

it("the guard puts the deep link in the login redirect", async () => {
  stubApi();
  const router = renderApp(deepLink);
  await screen.findByRole("heading", loginHeading);
  expect(router.state.location.search).toEqual({ redirect: deepLink });
});

it("a 401 event redirects to login with the current deep link", async () => {
  stubApi({ meStatus: 200 });
  const router = renderApp(deepLink);
  await screen.findByRole("navigation", { name: "Primary" });
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
  await screen.findByRole("heading", loginHeading);
  expect(router.state.location.search).toEqual({ redirect: deepLink });
});

it("a 401 event clears cached data and marks the session signed out", async () => {
  stubApi({ meStatus: 200 });
  const router = renderApp("/settings");
  const queryClient = router.options.context.queryClient;
  await screen.findByRole("button", { name: "Log out" });
  queryClient.setQueryData(["summaries"], { results: {} });
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
  await screen.findByRole("heading", loginHeading);
  expect(queryClient.getQueryData(["summaries"])).toBeUndefined();
  expect(queryClient.getQueryData(meQueryOptions.queryKey)).toBeNull();
});

it("logout clears cached data", async () => {
  stubApi({ meStatus: 200 });
  const router = renderApp("/settings");
  const queryClient = router.options.context.queryClient;
  const logoutButton = await screen.findByRole("button", { name: "Log out" });
  queryClient.setQueryData(["summaries"], { results: {} });
  fireEvent.click(logoutButton);
  await screen.findByRole("heading", loginHeading);
  expect(queryClient.getQueryData(["summaries"])).toBeUndefined();
});

it("a 502 from /api/auth/me shows a retry screen that recovers", async () => {
  stubApi({ meStatus: 502 });
  renderApp("/");
  expect(
    await screen.findByText("Life-Board can't reach the server"),
  ).toBeInTheDocument();
  stubApi({ meStatus: 200 });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(
    await screen.findByRole("navigation", { name: "Primary" }),
  ).toBeInTheDocument();
  expect(screen.queryByText("Life-Board can't reach the server")).toBeNull();
});

it("Retry makes one quiet check at a time and keeps the card up meanwhile", async () => {
  stubApi({ meStatus: 502 });
  const router = renderApp("/");
  const invalidate = vi.spyOn(router, "invalidate");
  await screen.findByText("Life-Board can't reach the server");
  stubApi({ meStatus: 200 });
  const ok = fetchMock.getMockImplementation() as (
    r: Request,
  ) => Promise<Response>;
  let checks = 0;
  let answer = () => {};
  fetchMock.mockImplementation(async (r: Request) => {
    if (new URL(r.url).pathname === "/api/auth/me") {
      checks++;
      await new Promise<void>((resolve) => {
        answer = resolve;
      });
    }
    return ok(r);
  });
  const retry = screen.getByRole("button", { name: "Retry" });
  fireEvent.click(retry);
  fireEvent.click(retry);
  await act(() => new Promise((r) => setTimeout(r, 500)));
  expect(checks).toBe(1);
  expect(screen.queryByText("Connecting…")).toBeNull();
  expect(screen.getByText("Life-Board can't reach the server")).toBeVisible();
  answer();
  expect(
    await screen.findByRole("navigation", { name: "Primary" }),
  ).toBeInTheDocument();
  // Only the click that made the check re-runs the guard.
  expect(invalidate).toHaveBeenCalledTimes(1);
});

const serverDown = "Life-Board can't reach the server";
const dataPaths = ["/api/plugins", "/api/summaries"];

it("signing in from / loads home and apps without a Retry", async () => {
  const calls = stubApi();
  const router = renderApp("/", fakePasskey());
  const signIn = await screen.findByRole("button", {
    name: "Sign in with passkey",
  });
  // Time for any anonymous data query to fail and use up its retries.
  await act(() => new Promise((r) => setTimeout(r, 50)));
  expect(calls.filter((c) => dataPaths.includes(c.path))).toEqual([]);
  fireEvent.click(signIn);
  expect(await screen.findByText("Pings")).toBeInTheDocument();
  expect(screen.queryByText("Could not load apps.")).toBeNull();
  // One session check: watching the session never fetches it again.
  expect(calls.filter((c) => c.path === "/api/auth/me")).toHaveLength(1);
  await act(() => router.navigate({ to: "/apps" }));
  expect(
    await screen.findByRole("link", { name: /Dummy/ }),
  ).toBeInTheDocument();
  expect(screen.queryByText("Could not load apps.")).toBeNull();
});

it("logging out and signing in again loads home without a Retry", async () => {
  stubApi({ meStatus: 200 });
  renderApp("/settings", fakePasskey());
  fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with passkey" }),
  );
  expect(await screen.findByText("Pings")).toBeInTheDocument();
  expect(screen.queryByText("Could not load apps.")).toBeNull();
});

it.each([
  [502, false],
  [0, false],
  [502, true],
])(
  "a single failed session check (status %i, strict %s) retries on its own and shows home",
  async (status, strict) => {
    stubApi({ meStatus: 200 });
    const ok = fetchMock.getMockImplementation() as (
      r: Request,
    ) => Promise<Response>;
    let failed = false;
    fetchMock.mockImplementation(async (r: Request) => {
      if (failed || new URL(r.url).pathname !== "/api/auth/me") return ok(r);
      failed = true;
      if (status === 0) throw new TypeError("network down");
      return new Response("", { status });
    });
    renderApp("/", undefined, strict);
    expect(
      await screen.findByRole("navigation", { name: "Primary" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(serverDown)).toBeNull();
  },
);

it.each([
  ["/\t/evil.example", "/"],
  ["/\n/evil.example", "/"],
  ["//evil.example", "/"],
  ["/\\evil.example", "/"],
  ["https://evil.example", "/"],
  ["javascript:alert(1)", "/"],
  ["/.//evil.com", "/"],
  ["/..//evil.com", "/"],
  ["/%2e//evil.com", "/"],
  ["/x/..//evil.com", "/"],
  ["/x/../\\evil.com", "/"],
  [`blob:${window.location.origin}//evil.example`, "/"],
  [`${window.location.origin}/apps/dummy`, "/apps/dummy"],
  ["/%09/evil.example", "/%09/evil.example"],
  ["/apps/dummy?x=1#top", "/apps/dummy?x=1#top"],
])("safeRedirect(%j) is %j", (target, expected) => {
  expect(safeRedirect(target)).toBe(expected);
});

it.each([
  ["/login?redirect=%2Fsettings", "/settings"],
  ["/login", "/"],
  ["/login?redirect=%2F%2Fevil.example", "/"],
])("visiting %s while signed in lands on %s", async (path, expected) => {
  stubApi({ meStatus: 200 });
  const router = renderApp(path);
  await screen.findByRole("navigation", { name: "Primary" });
  expect(router.state.location.pathname).toBe(expected);
  expect(screen.queryByText("Sign in to Life-Board")).toBeNull();
});

it.each([500, 0])(
  "a failed logout (status %i) shows an alert and keeps the session",
  async (logoutStatus) => {
    stubApi({ meStatus: 200, logoutStatus });
    const router = renderApp("/settings");
    const queryClient = router.options.context.queryClient;
    fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Sign-out failed",
    );
    expect(router.state.location.pathname).toBe("/settings");
    expect(queryClient.getQueryData(meQueryOptions.queryKey)).toEqual(me);
  },
);

const count = (calls: Calls, path: string) =>
  calls.filter((c) => c.path === path).length;

// Ends the session the way a user (Log out) or a dead cookie (a 401) would.
async function endSession(router: ReturnType<typeof renderApp>, how: string) {
  if (how === "logout") {
    await act(() => router.navigate({ to: "/settings" }));
    fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
  } else {
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
  }
  await screen.findByRole("heading", loginHeading);
}

it.each(["logout", "401"])(
  "after a %s, signing in fetches apps and summaries again",
  async (how) => {
    const calls = stubApi({ meStatus: 200 });
    const router = renderApp("/", fakePasskey());
    expect(await screen.findByText("Pings")).toBeInTheDocument();
    await endSession(router, how);
    // Nothing is fetched while signed out.
    await act(() => new Promise((r) => setTimeout(r, 50)));
    expect(count(calls, "/api/plugins")).toBe(1);
    expect(count(calls, "/api/summaries")).toBe(1);
    fireEvent.click(
      await screen.findByRole("button", { name: "Sign in with passkey" }),
    );
    expect(await screen.findByText("Pings")).toBeInTheDocument();
    await waitFor(() => expect(count(calls, "/api/plugins")).toBe(2));
    expect(count(calls, "/api/summaries")).toBe(2);
    await act(() => router.navigate({ to: "/apps" }));
    expect(
      await screen.findByRole("link", { name: /Dummy/ }),
    ).toBeInTheDocument();
  },
);

it.each([
  ["logout", "plugins"],
  ["401", "plugins"],
  ["logout", "summaries"],
  ["401", "summaries"],
])(
  "after a %s, %s that had failed load on sign-in with no Retry",
  async (how, what) => {
    stubApi({ meStatus: 200, [`${what}Status`]: 500 });
    const router = renderApp("/", fakePasskey());
    if (what === "plugins")
      expect(
        await screen.findByText("Could not load apps."),
      ).toBeInTheDocument();
    else
      expect(
        await screen.findByRole("button", { name: "Retry" }),
      ).toBeInTheDocument();
    expect(screen.queryByText("Pings")).toBeNull();
    stubApi({ meStatus: 200 });
    await endSession(router, how);
    fireEvent.click(
      await screen.findByRole("button", { name: "Sign in with passkey" }),
    );
    expect(await screen.findByText("Pings")).toBeInTheDocument();
    expect(screen.queryByText("Could not load apps.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    await act(() => router.navigate({ to: "/apps" }));
    expect(
      await screen.findByRole("link", { name: /Dummy/ }),
    ).toBeInTheDocument();
  },
);

it("with the API down, the card stays up and re-checks once per 5s until it is back", async () => {
  // Fake timers with the real backoff: the guard retries after 1s, 2s and 4s.
  vi.useFakeTimers();
  try {
    let calls = stubApi({ meStatus: 502 });
    renderApp("/", undefined, false, new QueryClient());
    const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const connecting = () => screen.queryByText("Connecting…");
    const card = () => screen.queryByText(serverDown);
    const meCalls = () => count(calls, "/api/auth/me");
    await tick(400);
    expect(connecting()).toBeInTheDocument();
    await tick(6400);
    expect(connecting()).toBeInTheDocument();
    expect(card()).toBeNull();
    // The card comes up after the retries (~7s); found within 100ms.
    for (let t = 6800; !card() && t < 8000; t += 100) await tick(100);
    expect(card()).toBeInTheDocument();
    expect(meCalls()).toBe(4);
    for (let n = 1; n <= 3; n++) {
      // Up all the way through the interval, without Connecting….
      for (let i = 0; i < 23; i++) {
        await tick(200);
        expect(card()).toBeInTheDocument();
        expect(connecting()).toBeNull();
      }
      expect(meCalls()).toBe(3 + n);
      // One quiet attempt per tick.
      await tick(400);
      expect(meCalls()).toBe(4 + n);
      expect(card()).toBeInTheDocument();
      expect(connecting()).toBeNull();
    }
    calls = stubApi({ meStatus: 200 });
    // The next tick's check succeeds and the guard re-runs.
    await tick(5000);
    expect(meCalls()).toBe(1);
    // Home's route chunk loads for real: wait for it while the clock runs.
    await vi.waitFor(async () => {
      await tick(50);
      expect(
        screen.getByRole("navigation", { name: "Primary" }),
      ).toBeInTheDocument();
    });
    expect(card()).toBeNull();
    // Once gone, it stops checking.
    const checked = meCalls();
    await tick(30000);
    expect(meCalls()).toBe(checked);
  } finally {
    vi.useRealTimers();
  }
});

it("a slow session check shows Connecting… from 300ms until it resolves", async () => {
  stubApi({ meStatus: 200 });
  const ok = fetchMock.getMockImplementation() as (
    r: Request,
  ) => Promise<Response>;
  let answer = () => {};
  fetchMock.mockImplementation(async (r: Request) => {
    if (new URL(r.url).pathname !== "/api/auth/me") return ok(r);
    await new Promise<void>((resolve) => {
      answer = resolve;
    });
    return ok(r);
  });
  vi.useFakeTimers();
  try {
    renderApp("/");
    const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    // After the root's 300ms pendingMs, well before the router's 1s default.
    await tick(250);
    expect(screen.queryByText("Connecting…")).toBeNull();
    await tick(150);
    expect(screen.getByText("Connecting…")).toBeInTheDocument();
    answer();
    // Home's route chunk loads for real: wait for it while the clock runs.
    await vi.waitFor(async () => {
      await tick(50);
      expect(
        screen.getByRole("navigation", { name: "Primary" }),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("Connecting…")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});
