import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  Link,
  Outlet,
  redirect,
  useLocation,
  useRouter,
} from "@tanstack/react-router";
import { useEffect } from "react";
import { meQueryOptions } from "@/auth/session";
import { AppLayout } from "@/components/layouts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const RETRY_MS = 5000;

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

// Shown while a slow session check runs (e.g. retrying while the API starts).
function Connecting() {
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center p-4">
      <p className="text-center text-sm text-foreground/60">Connecting…</p>
    </main>
  );
}

// Shown when the session check itself fails (e.g. the API is still starting).
// Keeps retrying on its own while shown.
function ServerError() {
  const router = useRouter();
  useEffect(() => {
    const id = setInterval(() => void router.invalidate(), RETRY_MS);
    return () => clearInterval(id);
  }, [router]);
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
  notFoundComponent: NotFound,
  errorComponent: ServerError,
  pendingComponent: Connecting,
  pendingMs: 300,
});
