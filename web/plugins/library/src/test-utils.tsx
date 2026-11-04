import type { LibraryItemOut } from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

export interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  body?: Record<string, unknown>;
}

type Handler = (call: Call) => unknown;

// Installs a fetch mock answering with the handler's JSON; records each call.
export function mockApi(handler: Handler) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    const url = new URL(req.url);
    const call: Call = {
      method: req.method,
      path: url.pathname,
      query: url.searchParams,
      body: req.method === "PUT" ? await req.clone().json() : undefined,
    };
    calls.push(call);
    const out = handler(call);
    return out instanceof Response ? out : Response.json(out ?? {});
  }) as unknown as typeof fetch;
  return calls;
}

// What the real server returns for a PUT that wins: the body, echoed back.
export function echoPut(c: Call): LibraryItemOut {
  return makeItem({
    ...(c.body as Partial<LibraryItemOut>),
    id: c.path.split("/").pop() as string,
  });
}

export function renderWithQuery(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
  );
}

export function makeItem(over: Partial<LibraryItemOut> = {}): LibraryItemOut {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    kind: "book",
    status: "owned",
    title: null,
    subtitle: null,
    title_yomi: null,
    series: null,
    series_index: null,
    edition: null,
    creators: [],
    isbn13: "9784088820002",
    attrs: {},
    location: null,
    lent_to: null,
    lent_at: null,
    notes: null,
    acquired_at: null,
    collection_ids: [],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    received_at: "2026-01-01T00:00:00Z",
    deleted_at: null,
    metadata: null,
    metadata_source: null,
    metadata_fetched_at: null,
    metadata_pending: false,
    ...over,
  };
}
