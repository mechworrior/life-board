import { isHeld, listAllFiles, listQueue } from "@lifeboard/api-client";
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
// An entry that a form is still sending is left out; one found here was left by an app that was
// closed, so look again until its time is over.
export function useQueue() {
  const { data } = useQuery({
    queryKey: ["queue"],
    networkMode: "always",
    queryFn: async () => {
      // No IndexedDB: nothing can be queued.
      const all = await listQueue().catch(() => []);
      const entries = all.filter((e) => !isHeld(e));
      return { entries, held: all.length > entries.length };
    },
    refetchInterval: (q) => (q.state.data?.held ? 1000 : false),
  });
  return data?.entries ?? [];
}

// The files (photos) that wait on this device for the server, refused ones included. startSync
// refetches it when the queue changes, as it does the queue.
export function useFiles() {
  const { data } = useQuery({
    queryKey: ["files"],
    networkMode: "always",
    queryFn: () => listAllFiles().catch(() => []), // no IndexedDB: nothing waits
  });
  return data ?? [];
}
