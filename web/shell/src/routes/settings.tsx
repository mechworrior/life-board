import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { endSession, logout } from "@/auth/session";
import { Button } from "@/components/ui/button";

function Settings() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [failed, setFailed] = useState(false);
  return (
    <div className="flex flex-col items-start gap-4">
      <h2 className="text-xl font-semibold">Settings</h2>
      <Button
        variant="outline"
        onClick={async () => {
          setFailed(false);
          try {
            await logout();
          } catch {
            setFailed(true);
            return;
          }
          endSession(queryClient);
          await navigate({ to: "/login", search: { redirect: "/" } });
        }}
      >
        Log out
      </Button>
      {failed && (
        <p role="alert" className="text-sm text-destructive">
          Sign-out failed. Try again.
        </p>
      )}
    </div>
  );
}

export const Route = createFileRoute("/settings")({ component: Settings });
