import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/sync")({
  component: () => <h2 className="text-xl font-semibold">Sync</h2>,
});
