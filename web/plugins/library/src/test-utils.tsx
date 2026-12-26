import { isNewer, type LibraryItemOut } from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

export interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  body?: Record<string, unknown>;
  signal: AbortSignal;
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
      body: req.method !== "GET" ? await req.clone().json() : undefined,
      signal: req.signal,
    };
    calls.push(call);
    const out = await handler(call);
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
  const view = render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
  );
  return { ...view, client };
}

// A small stand-in for the real server: stored items, last write wins, deleted
// items left out of the list. `onPut` may answer (or delay) a PUT instead; it
// runs before the item is stored.
export function fakeLibrary(items: LibraryItemOut[] = []) {
  const db = new Map(items.map((i) => [i.id, i]));
  const server = {
    db,
    onPut: undefined as Handler | undefined,
    photos: [] as unknown[],
    calls: [] as Call[],
    puts: () => server.calls.filter((c) => c.method === "PUT"),
    // Another device changes an item.
    edit(id: string, over: Partial<LibraryItemOut>) {
      const row = db.get(id) as LibraryItemOut;
      const updated_at = new Date(
        Date.parse(row.updated_at) + 60_000,
      ).toISOString();
      db.set(id, { ...row, updated_at, ...over });
    },
  };
  server.calls = mockApi(async (c) => {
    if (c.path === "/api/library/collections")
      return {
        collections: [
          { id: "c1", name: "Manga" },
          { id: "c2", name: "Novels" },
        ],
      };
    if (c.path === "/api/library/photos" && c.method === "GET")
      return { photos: server.photos };
    if (c.path === "/api/library/items") {
      const kind = c.query.get("kind");
      const isBook = (i: LibraryItemOut) =>
        i.kind !== "figure" && i.kind !== "goods";
      return {
        items: [...db.values()].filter(
          (i) =>
            !i.deleted_at &&
            (!kind || (kind === "book" ? isBook(i) : i.kind === kind)),
        ),
      };
    }
    if (c.path === "/api/library/changes")
      return { items: [...db.values()], more: false };
    if (c.path === "/api/sync") {
      const { operations } = c.body as {
        operations: { id: string; body: LibraryItemOut }[];
      };
      return {
        results: operations.map(({ id, body }) => {
          const row = db.get(id);
          if (row && isNewer(row.updated_at, body.updated_at))
            return { status: "kept" };
          db.set(id, makeItem({ ...row, ...body, id }));
          return { status: "applied" };
        }),
      };
    }
    const id = c.path.split("/").pop() as string;
    if (c.method === "PUT") {
      const answer = await server.onPut?.(c);
      if (answer) return answer;
      const sent = echoPut(c);
      const row = db.get(id);
      if (!row || isNewer(sent.updated_at, row.updated_at))
        db.set(id, { ...row, ...sent });
    }
    return db.get(id) ?? Response.json({}, { status: 404 });
  });
  return server;
}

// A promise to settle by hand, for a request kept in flight.
export function deferred<T = void>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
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
    franchise: null,
    jan: null,
    quantity: 1,
    price_paid: null,
    shop: null,
    release: null,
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
