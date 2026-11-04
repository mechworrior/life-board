import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  Outlet,
  redirect,
  useLocation,
  useRouter,
} from "@tanstack/react-router";
import { meQueryOptions } from "@/auth/session";
import { AppLayout } from "@/components/layouts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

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

// Shown when the session check itself fails (e.g. the API is still starting).
function ServerError() {
  const router = useRouter();
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center p-4">
      <Card>
        <CardHeader>
          <CardTitle>Life-Board can't reach the server</CardTitle>
        </CardHeader>
        <CardContent>
          <Button onClick={() => void router.invalidate()}>Retry</Button>
        </CardContent>
      </Card>
    </main>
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
  errorComponent: ServerError,
});
