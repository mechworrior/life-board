// The service worker: opens the app shell without a connection (ADR 0018). It never touches
// /api, /mcp or the docs, so no data or auth answer is ever cached here.
// The build fills in the two constants (see offlineShell in vite.config.ts).
const VERSION = "__VERSION__"; // changes when any file does
const FILES = ["__FILES__"]; // every built file

const PREFIX = "shell-";
const CURRENT = PREFIX + VERSION;
// Older versions are kept so that tabs still running one can load the rest of it.
const KEEP = 3;
const SLOW_MS = 4000;
const SERVER_ONLY = /^\/(api|mcp|docs|redoc|openapi\.json)(\/|$)/i;

self.addEventListener("install", (event) => {
  // All or nothing: one missing file (an update during the install) and the browser tries the
  // whole install again later, with the previous worker still in place.
  const requests = FILES.map(
    (file) => new Request(file, { cache: "no-cache" }),
  );
  event.waitUntil(
    caches
      .open(CURRENT)
      .then((cache) => cache.addAll(requests))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const shells = (await caches.keys()).filter((k) => k.startsWith(PREFIX));
      const old = shells.filter((k) => k !== CURRENT).slice(0, -(KEEP - 1));
      await Promise.all(old.map((k) => caches.delete(k)));
      await self.clients.claim();
    })(),
  );
});

const fromCurrent = async (file) => (await caches.open(CURRENT)).match(file);

// The server's page whenever it answers, so an update shows on the next visit; the saved one
// when it doesn't, is slow, or only the proxy is up.
async function openPage(request) {
  const slow = new Promise((resolve) => setTimeout(resolve, SLOW_MS));
  const fresh = fetch(request).catch(() => undefined);
  const response = await Promise.race([fresh, slow]);
  if (response && response.status < 500) return response;
  return (
    (await fromCurrent("/index.html")) ?? (await fresh) ?? Response.error()
  );
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (
    request.method !== "GET" ||
    url.origin !== self.location.origin ||
    SERVER_ONLY.test(url.pathname)
  )
    return;
  if (request.mode === "navigate") event.respondWith(openPage(request));
  else if (FILES.includes(url.pathname) || url.pathname.startsWith("/assets/"))
    event.respondWith(
      (async () =>
        (await fromCurrent(url.pathname)) ??
        (await caches.match(url.pathname)) ??
        fetch(request))(),
    );
});
