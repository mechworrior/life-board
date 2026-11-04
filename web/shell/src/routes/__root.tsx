import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  Outlet,
  redirect,
  useLocation,
} from "@tanstack/react-router";
import { meQueryOptions } from "@/auth/session";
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

export const Route = createRootRouteWithContext<{
  queryClient: QueryClient;
}>()({
  beforeLoad: async ({ context, location }) => {
    if (location.pathname === "/login") return;
    const me = await context.queryClient.ensureQueryData(meQueryOptions);
    if (!me)
      throw redirect({ to: "/login", search: { redirect: location.href } });
  },
  component: Root,
});
