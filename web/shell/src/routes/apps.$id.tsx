import { createFileRoute } from "@tanstack/react-router";
import { AppPage } from "@/screens/apps";

export const Route = createFileRoute("/apps/$id")({
  component: function AppRoute() {
    const { id } = Route.useParams();
    return <AppPage id={id} />;
  },
});
