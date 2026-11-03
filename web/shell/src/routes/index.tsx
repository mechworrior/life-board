import { createApiClient } from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { Button } from "@/components/ui/button";

const api = createApiClient(window.location.origin); // absolute: Request() rejects relative URLs outside browsers

export const Route = createFileRoute("/")({ component: Home });

function Home() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/health");
      if (error || !data) throw new Error("health check failed");
      return data;
    },
    retry: false,
  });

  const status = health.isPending
    ? "checking"
    : health.isError
      ? "unreachable"
      : "ok";

  return (
    <div className="space-y-4">
      <p>Your apps will appear here.</p>
      <div className="flex items-center gap-3">
        <span>API: {status}</span>
        <Button variant="outline" size="sm" onClick={() => health.refetch()}>
          Refresh
        </Button>
      </div>
    </div>
  );
}
