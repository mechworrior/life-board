import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { logout } from "@/auth/session";
import { Button } from "@/components/ui/button";

function Settings() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return (
    <div className="flex flex-col items-start gap-4">
      <h2 className="text-xl font-semibold">Settings</h2>
      <Button
        variant="outline"
        onClick={async () => {
          await logout();
          queryClient.clear();
          await navigate({ to: "/login", search: { redirect: "/" } });
        }}
      >
        Log out
      </Button>
    </div>
  );
}

export const Route = createFileRoute("/settings")({ component: Settings });
