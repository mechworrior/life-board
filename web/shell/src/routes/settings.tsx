import {
  clearOfflineData,
  countFiles,
  listQueue,
  withSyncLock,
} from "@lifeboard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { checkSession, endSession, logout } from "@/auth/session";
import { Button } from "@/components/ui/button";

const confirmLoss = (n: number) =>
  window.confirm(
    `${n} unsent ${n === 1 ? "change exists" : "changes exist"} only on this device and will be lost. Log out anyway?`,
  );

function Settings() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const signOut = useMutation({
    networkMode: "always",
    // Under the lock: nothing may be sent or copied to this device meanwhile.
    mutationFn: () =>
      withSyncLock(async () => {
        // Writes and files (photos) that wait; both go when the data is cleared.
        const unsent =
          (await listQueue().catch(() => [])).length +
          (await countFiles().catch(() => 0));
        if (unsent > 0) {
          // Don't ask about a loss when the sign-out can't go through anyway.
          await checkSession();
          if (!confirmLoss(unsent)) return false;
        }
        await logout();
        await clearOfflineData().catch(() => {}); // no IndexedDB: nothing to clear
        return true;
      }),
    onSuccess: async (done) => {
      if (!done) return;
      endSession(queryClient);
      await navigate({ to: "/login", search: { redirect: "/" } });
    },
  });
  return (
    <div className="flex flex-col items-start gap-4">
      <h2 className="text-xl font-semibold">Settings</h2>
      <Button
        variant="outline"
        disabled={signOut.isPending}
        onClick={() => signOut.mutate()}
      >
        Log out
      </Button>
      {signOut.isError && (
        <p role="alert" className="text-sm text-destructive">
          Sign-out failed. Try again.
        </p>
      )}
    </div>
  );
}

export const Route = createFileRoute("/settings")({ component: Settings });
