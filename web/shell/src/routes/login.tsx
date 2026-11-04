import { createFileRoute } from "@tanstack/react-router";
import { Login } from "@/screens/login";

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>) => ({
    redirect: typeof search.redirect === "string" ? search.redirect : "/",
  }),
  component: () => <Login redirect={Route.useSearch().redirect} />,
});
