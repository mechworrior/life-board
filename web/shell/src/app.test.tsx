import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { routeTree } from "./routeTree.gen";

afterEach(() => vi.unstubAllGlobals());

it("renders the header and API status from /api/health", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ status: "ok" })),
  );
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  expect(await screen.findByText("Life-Board")).toBeInTheDocument();
  expect(
    await screen.findByText("Your apps will appear here."),
  ).toBeInTheDocument();
  expect(await screen.findByText("API: ok")).toBeInTheDocument();
});
