import { createApiClient, UNAUTHORIZED_EVENT } from "@lifeboard/api-client";
import { afterEach, expect, it, vi } from "vitest";

// openapi-fetch captures globalThis.fetch when the client is created.
const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

afterEach(() => fetchMock.mockReset());

function listen() {
  const handler = vi.fn();
  window.addEventListener(UNAUTHORIZED_EVENT, handler);
  return {
    handler,
    stop: () => window.removeEventListener(UNAUTHORIZED_EVENT, handler),
  };
}

it("sends the CSRF header on every request", async () => {
  fetchMock.mockImplementation(async () => Response.json([]));
  const client = createApiClient("http://localhost");
  await client.GET("/api/plugins");
  await client.POST("/api/auth/register/begin", { body: {} });
  for (const [req] of fetchMock.mock.calls) {
    expect((req as Request).headers.get("X-Lifeboard-CSRF")).toBe("1");
  }
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("fires the unauthorized event on a 401 outside /api/auth/", async () => {
  fetchMock.mockImplementation(async () => new Response("no", { status: 401 }));
  const { handler, stop } = listen();
  await createApiClient("http://localhost").GET("/api/summaries");
  stop();
  expect(handler).toHaveBeenCalledTimes(1);
});

it("does not fire the event for a 401 from /api/auth/*", async () => {
  fetchMock.mockImplementation(async () => new Response("no", { status: 401 }));
  const { handler, stop } = listen();
  await createApiClient("http://localhost").GET("/api/auth/me");
  stop();
  expect(handler).not.toHaveBeenCalled();
});
