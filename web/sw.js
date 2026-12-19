// JARVIS AI service worker.
// Network first for everything on this origin: the UI is served from the same
// process as the API, so a cached shell would go stale the moment the code
// changes. The cache only answers when the network does not.
const CACHE = 'jarvis-shell-v1';
const SHELL = [
  '/',
  '/assets/index.html',
  '/assets/app.js',
  '/assets/hologram.js',
  '/assets/style.css',
  '/assets/icon.svg',
  '/assets/models/RobotExpressive.glb',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;   // never cache API responses

  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok && response.type === 'basic') {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })
      .catch(() => caches.match(request).then((hit) => hit || caches.match('/')))
  );
});
