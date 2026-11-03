import { createRootRoute, Outlet } from "@tanstack/react-router";

export const Route = createRootRoute({
  component: () => (
    <div className="min-h-screen">
      <header className="border-b px-4 py-3">
        <h1 className="text-lg font-semibold">Life-Board</h1>
      </header>
      <main className="p-4">
        <Outlet />
      </main>
    </div>
  ),
});
