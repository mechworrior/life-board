import { UNAUTHORIZED_EVENT } from "@lifeboard/api-client";
import type { QueryClient } from "@tanstack/react-query";
import type { AnyRouter } from "@tanstack/react-router";
import { meQueryOptions } from "./session";

// On a data-request 401: forget the session and go to /login (keeping the page).
export function installUnauthorizedHandler(
  router: AnyRouter,
  queryClient: QueryClient,
) {
  const onUnauthorized = () => {
    const { pathname, href } = router.state.location;
    if (pathname === "/login") return;
    // Drop cached data from the dead session; null keeps the guard from refetching me.
    queryClient.clear();
    queryClient.setQueryData(meQueryOptions.queryKey, null);
    void router.navigate({ to: "/login", search: { redirect: href } });
  };
  window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
}
