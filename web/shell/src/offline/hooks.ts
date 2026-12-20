import { listQueue } from "@lifeboard/api-client";
import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { meQueryOptions } from "@/auth/session";

const EVENTS = ["online", "offline"];
function subscribe(changed: () => void) {
  for (const e of EVENTS) window.addEventListener(e, changed);
  return () => {
    for (const e of EVENTS) window.removeEventListener(e, changed);
  };
}

// No network, or the app was opened without reaching the server and still hasn't.
export function useOffline(): boolean {
  const online = useSyncExternalStore(subscribe, () => navigator.onLine);
  const me = useQuery({ ...meQueryOptions, enabled: false }).data;
  return !online || !!me?.offline;
}

// What has not been sent, in send order. startSync refetches it when the queue changes.
export function useQueue() {
  return (
    useQuery({
      queryKey: ["queue"],
      networkMode: "always",
      // No IndexedDB: nothing can be queued.
      queryFn: () => listQueue().catch(() => []),
    }).data ?? []
  );
}
