/* Kínai tanuló — app shell service worker
   Frissítés: VERSION növelése + fájlok újrafeltöltése. */

const VERSION = 'v19';
const CACHE = 'kinai-' + VERSION;

const ASSETS = [
  './',
  './index.html',
  './manifest.webmanifest',
  './bolcsesseg.js',
  './hsk.js',
  './icon-192.png',
  './icon-512.png',
  './icon-maskable-512.png'
];

/* install: az összes app-shell fájl a cache-be, majd azonnali átvétel */
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(ASSETS))
      .then(() => self.skipWaiting())
  );
});

/* activate: régi verziójú cache-ek törlése, futó lapok megkapják a worker-t */
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

/* fetch: cache-first, network-fallback → offline is működik
   Kivételek a hangok (hangak/):
     - manifest.json → HÁLÓZAT ELŐL, cache csak tartalék (frissülhet)
     - *.mp3 → sima hálózati kérés, NEM cache-eljük (túl nagyok,
       precache-ben sem szerepelnek) */
self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.endsWith('/hangak/manifest.json')) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
          }
          return response;
        })
        .catch(() => caches.match(request).then((cached) => cached || Response.error()))
    );
    return;
  }

  if (url.pathname.indexOf('/hangak/') !== -1) {
    event.respondWith(fetch(request));
    return;
  }

  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      }).catch(() => {
        /* hálózat nincs: navigáció esetén az app shell-t adjuk vissza */
        if (request.mode === 'navigate' || request.destination === 'document') {
          return caches.match('./index.html');
        }
        throw new Error('offline és nincs a cache-ben: ' + request.url);
      });
    })
  );
});
