import { useSyncExternalStore } from "react";

// Set once a newer version of the app than this page is installed.
let updated = false;
const watchers = new Set<() => void>();

export const useUpdated = () =>
  useSyncExternalStore(
    (changed) => {
      watchers.add(changed);
      return () => watchers.delete(changed);
    },
    () => updated,
  );

// The page that a worker just took over may already be the new version: the server's page is
// used whenever there is a connection. Compare what index.html starts.
async function checkVersion() {
  const entry = document
    .querySelector('script[type="module"][src]')
    ?.getAttribute("src");
  const latest = await (await fetch("/index.html")).text();
  if (!entry || latest.includes(`"${entry}"`)) return;
  updated = true;
  for (const changed of watchers) changed();
}

// Best effort throughout: without a worker the app only needs a connection to open.
export function registerWorker() {
  const workers = navigator.serviceWorker;
  if (!workers) return;
  workers.addEventListener("controllerchange", () => {
    checkVersion().catch(() => {});
  });
  workers.register("/sw.js", { updateViaCache: "none" }).then(
    (registration) =>
      // An installed app can stay open for weeks: look for an update when it is used again.
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible")
          registration.update().catch(() => {});
      }),
    (error) => console.warn("The app will not open offline:", error),
  );
}
