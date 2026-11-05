import type { Me } from "@lifeboard/api-client";
import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { stubPasskeyClient } from "./passkey";
import { endSession, meQueryOptions } from "./session";

const fetchMock = vi.hoisted(() => {
  const mock = vi.fn();
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
});

afterEach(() => fetchMock.mockReset());

// No backoff waits between the session check's retries.
const fetchMe = () =>
  new QueryClient({
    defaultOptions: { queries: { retryDelay: 0 } },
  }).fetchQuery(meQueryOptions);

it("meQueryOptions resolves to Me on 200", async () => {
  fetchMock.mockImplementation(async () =>
    Response.json({ expiresAt: "2030-01-01T00:00:00Z" }),
  );
  expect(await fetchMe()).toEqual({ expiresAt: "2030-01-01T00:00:00Z" });
});

it("meQueryOptions resolves to null on 401 and throws on other errors", async () => {
  fetchMock.mockImplementation(async () => new Response("", { status: 401 }));
  expect(await fetchMe()).toBeNull();
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => new Response("", { status: 500 }));
  await expect(fetchMe()).rejects.toThrow();
  // A failure retries (three times) even through fetchQuery.
  expect(fetchMock).toHaveBeenCalledTimes(4);
});

it("the stub passkey client is unsupported and rejects", async () => {
  expect(stubPasskeyClient.isSupported()).toBe(false);
  await expect(stubPasskeyClient.authenticate({} as never)).rejects.toThrow(
    "Passkeys are not available yet",
  );
});

it("endSession nulls me in place, keeps auth queries, drops the rest and mutations", () => {
  const client = new QueryClient();
  const cache = client.getQueryCache();
  const signedIn: Me = { expiresAt: "2030-01-01T00:00:00Z" };
  client.setQueryData(meQueryOptions.queryKey, signedIn);
  client.setQueryData(["auth", "other"], 1);
  client.setQueryData(["summaries"], 2);
  client.setQueryData(["plugins"], 3);
  client.getMutationCache().build(client, { mutationFn: async () => 1 });
  const me = cache.find({ queryKey: meQueryOptions.queryKey });
  endSession(client);
  // The same query, so its watchers see the null.
  expect(cache.find({ queryKey: meQueryOptions.queryKey })).toBe(me);
  expect(me?.state.data).toBeNull();
  expect(client.getQueryData(["auth", "other"])).toBe(1);
  expect(cache.find({ queryKey: ["summaries"] })).toBeUndefined();
  expect(cache.find({ queryKey: ["plugins"] })).toBeUndefined();
  expect(client.getMutationCache().getAll()).toEqual([]);
});
