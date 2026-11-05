import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  Link,
  Outlet,
  redirect,
  useLocation,
  useRouter,
} from "@tanstack/react-router";
import { useCallback, useEffect, useRef } from "react";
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
// Every 5s (and on Retry) it tries the check once, quietly: the card stays up
// until it succeeds, and only then does the guard re-run.
function ServerError() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const checking = useRef(false);
  const recheck = useCallback(async () => {
    if (checking.current) return;
    checking.current = true;
    try {
      await queryClient.fetchQuery({ ...meQueryOptions, retry: 0 });
    } catch {
      return;
    } finally {
      checking.current = false;
    }
    void router.invalidate();
  }, [queryClient, router]);
  useEffect(() => {
    const id = setInterval(() => void recheck(), RETRY_MS);
    return () => clearInterval(id);
  }, [recheck]);
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center p-4">
      <Card>
        <CardHeader>
          <CardTitle>Life-Board can't reach the server</CardTitle>
        </CardHeader>
        <CardContent>
          <Button onClick={() => void recheck()}>Retry</Button>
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
