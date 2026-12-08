/* GridScope offline cache.
 *
 * The studio never uploads data, so once these files are cached it works with
 * no connection at all. Same-origin GETs are served from the cache and
 * refreshed in the background (stale-while-revalidate). scripts/build_site.py
 * replaces CACHE with a hash of the shipped files, so every deploy that changes
 * anything installs a new worker and clears the old cache. Fonts come from
 * Google and simply fall back offline.
 */
const CACHE = "gridscope-dev";
const FILES = [
  "./",
  "index.html",
  "studio.css",
  "studio.js",
  "analysis.js",
  "sample_energy_upload.csv",
  "sample_nem12.csv",
  "sample_cdr_plans.json",
  "manifest.webmanifest",
  "icon.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || new URL(request.url).origin !== self.location.origin) {
    return;
  }
  event.respondWith(
    caches.open(CACHE).then((cache) =>
      cache.match(request, { ignoreSearch: true }).then((cached) => {
        const network = fetch(request)
          .then((response) => {
            if (response && response.ok) {
              cache.put(request, response.clone());
            }
            return response;
          })
          .catch(() => cached);
        return cached || network;
      })
    )
  );
});
