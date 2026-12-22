/*
 * Doc-mate service worker. Hand written, no dependencies.
 *
 *   /api/*        never touched: not cached, not intercepted. Patient data
 *                 offline lives only in the app's encrypted IndexedDB cache.
 *   navigation    network-first; offline, the last copy of that route (the
 *                 app shell, which holds no patient data), else offline.html.
 *   /_next/static cache-first (content-hashed, immutable).
 *   icons, fonts  stale-while-revalidate.
 *
 * Cache Storage is cleared by the app on sign-out (lib/offline/wipe.ts).
 */

const VERSION = "v2";
const SHELL_CACHE = `docmate-shell-${VERSION}`;
const STATIC_CACHE = `docmate-static-${VERSION}`;
const CURRENT = [SHELL_CACHE, STATIC_CACHE];
const OFFLINE_URL = "/offline.html";
const PRECACHE = [OFFLINE_URL, "/manifest.webmanifest", "/icons/icon.svg", "/icons/icon-192.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((c) => c.addAll(PRECACHE))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => !CURRENT.includes(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

function isApi(url) {
  return url.pathname === "/api" || url.pathname.startsWith("/api/");
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || isApi(url)) return;

  if (req.mode === "navigate") {
    event.respondWith(navigation(req));
    return;
  }
  if (url.pathname.startsWith("/_next/static/")) {
    event.respondWith(cacheFirst(req));
    return;
  }
  if (url.pathname.startsWith("/icons/") || url.pathname.startsWith("/_next/static/media/")) {
    event.respondWith(staleWhileRevalidate(req));
  }
});

async function navigation(req) {
  try {
    const res = await fetch(req);
    // Only plain successful HTML is kept; redirects (to /login) are not.
    if (res.ok && res.type === "basic" && (res.headers.get("content-type") || "").includes("text/html")) {
      const cache = await caches.open(SHELL_CACHE);
      await cache.put(stripSearch(req.url), res.clone());
    }
    return res;
  } catch {
    const cache = await caches.open(SHELL_CACHE);
    return (await cache.match(stripSearch(req.url))) || (await cache.match(OFFLINE_URL)) || Response.error();
  }
}

function stripSearch(href) {
  const u = new URL(href);
  u.search = "";
  u.hash = "";
  return u.toString();
}

async function cacheFirst(req) {
  const cache = await caches.open(STATIC_CACHE);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) await cache.put(req, res.clone());
  return res;
}

async function staleWhileRevalidate(req) {
  const cache = await caches.open(STATIC_CACHE);
  const hit = await cache.match(req);
  const network = fetch(req)
    .then((res) => {
      if (res.ok) void cache.put(req, res.clone());
      return res;
    })
    .catch(() => hit || Response.error());
  return hit || network;
}
