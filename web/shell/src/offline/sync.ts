// Sends the queue and refreshes the offline copies: at startup and sign-in, when something is
// queued, when the connection or the user comes back, and on a timer while there is a reason
// to try again.
import {
  clearCopies,
  isUnreachable,
  QUEUE_EVENT,
  sendQueue,
  UNAUTHORIZED_EVENT,
  withSyncLock,
} from "@lifeboard/api-client";
import type { QueryClient } from "@tanstack/react-query";
import { meQueryOptions } from "@/auth/session";
import type { WebPlugin } from "@/plugin";

const FIRST_RETRY_MS = 5_000;
const MAX_RETRY_MS = 60_000;

const isAuth = (key: readonly unknown[]) =>
  key[0] === meQueryOptions.queryKey[0];

// The Sync screen's "Send now".
export const sendNow = () =>
  window.dispatchEvent(new CustomEvent(QUEUE_EVENT, { detail: "added" }));

export function startSync(queryClient: QueryClient, plugins: WebPlugin[]) {
  const me = () => queryClient.getQueryData(meQueryOptions.queryKey);
  const refetchAll = () =>
    void queryClient.invalidateQueries({
      predicate: (q) => !isAuth(q.queryKey),
    });

  // One round, inside the lock. True: try again later.
  async function round(): Promise<boolean> {
    if (me()?.offline) {
      // Opened without the server: is it there now, and is the session still good?
      const now = await queryClient.fetchQuery({
        ...meQueryOptions,
        retry: 0,
        staleTime: 0,
      });
      if (!now) window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
      else if (now.offline) return true;
      else refetchAll();
    }
    if (!me()) return false;
    const sent = await sendQueue().catch(() => "done"); // no IndexedDB: no queue
    if (sent === "signed-out") return false;
    let again = sent === "retry";
    for (const { pullOffline } of plugins) {
      if (!me()) return false;
      // A copy that can't be refreshed stays as old as it says it is.
      await pullOffline?.().catch((error) => {
        again ||= isUnreachable(error);
      });
    }
    return again;
  }

  let running = false;
  let asked = false;
  let stopped = false;
  let failed = false;
  let retryMs = FIRST_RETRY_MS;
  let timer: number | undefined;

  async function run() {
    asked = true;
    if (running) return;
    running = true;
    window.clearTimeout(timer);
    let again = false;
    while (asked && !stopped) {
      asked = false;
      again = me() ? await withSyncLock(round).catch(() => true) : false;
    }
    running = false;
    if (stopped) return;
    if (failed && !again) refetchAll(); // what is shown may be an offline answer
    failed = again;
    if (again) timer = window.setTimeout(run, retryMs);
    retryMs = again ? Math.min(retryMs * 2, MAX_RETRY_MS) : FIRST_RETRY_MS;
  }

  const onQueue = (event: Event) => {
    refetchAll(); // what is shown may include waiting entries
    if ((event as CustomEvent).detail === "added") void run();
  };
  const onVisible = () => {
    if (document.visibilityState === "visible") void run();
  };
  const onWake = () => void run();

  // undefined until the first session check has answered.
  let signedIn: boolean | undefined;
  const unsubscribe = queryClient.getQueryCache().subscribe(() => {
    const data = me();
    if (data === undefined || signedIn === !!data) return;
    signedIn = !!data;
    if (signedIn) void run();
    // The session is over: drop the copies, also those of one that ended while the app was
    // closed. The queue stays, to be sent after the next sign-in.
    else void withSyncLock(clearCopies).catch(() => {});
  });

  window.addEventListener(QUEUE_EVENT, onQueue);
  window.addEventListener("online", onWake);
  window.addEventListener("focus", onWake);
  document.addEventListener("visibilitychange", onVisible);
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    unsubscribe();
    window.removeEventListener(QUEUE_EVENT, onQueue);
    window.removeEventListener("online", onWake);
    window.removeEventListener("focus", onWake);
    document.removeEventListener("visibilitychange", onVisible);
  };
}
