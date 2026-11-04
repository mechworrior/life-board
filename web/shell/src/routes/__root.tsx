import { createRootRoute, Link, Outlet } from "@tanstack/react-router";
import { AppLayout } from "@/components/layouts";

function NotFound() {
  return (
    <div className="space-y-3">
      <h2 className="text-xl font-semibold">Page not found</h2>
      <Link to="/" className="underline">
        Go home
      </Link>
    </div>
  );
}

export const Route = createRootRoute({
  notFoundComponent: NotFound,
  component: () => (
    <AppLayout>
      <Outlet />
    </AppLayout>
  ),
});
