import { createFileRoute, redirect } from "@tanstack/react-router";
import { meQueryOptions } from "@/auth/session";
import { Login, safeRedirect } from "@/screens/login";

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>) => ({
    redirect: typeof search.redirect === "string" ? search.redirect : "/",
  }),
  // Already signed in: skip the login screen.
  beforeLoad: async ({ context, search }) => {
    if (await context.queryClient.ensureQueryData(meQueryOptions))
      throw redirect({ href: safeRedirect(search.redirect) });
  },
  component: () => <Login redirect={Route.useSearch().redirect} />,
});
