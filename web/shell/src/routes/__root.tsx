import { createRootRoute, Outlet, useLocation } from "@tanstack/react-router";
import { AppLayout } from "@/components/layouts";

function Root() {
  const bare = useLocation({ select: (l) => l.pathname === "/login" });
  return bare ? (
    <Outlet />
  ) : (
    <AppLayout>
      <Outlet />
    </AppLayout>
  );
}

export const Route = createRootRoute({ component: Root });
