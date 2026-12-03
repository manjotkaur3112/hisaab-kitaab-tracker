/* Service worker: lets the app open and take entries without internet. */
const CACHE = 'hk-v6';
const PRECACHE = ['/offline', '/static/style.css', '/static/app.js', '/static/mic.js', '/static/icon-192.png', '/manifest.json'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE)
    .then(c => Promise.all(PRECACHE.map(u => c.add(u).catch(() => null))))
    .then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const r = e.request;
  if (r.method !== 'GET') return;
  const url = new URL(r.url);
  if (url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  if (r.mode === 'navigate') {            // pages: network first, cached copy when offline
    e.respondWith(fetch(r).then(res => {
      if (res.ok && !res.redirected) { const cp = res.clone(); caches.open(CACHE).then(c => c.put(r, cp)); }
      return res;
    }).catch(() => caches.match(r).then(m => m || caches.match('/offline'))));
    return;
  }
  if (url.pathname.startsWith('/static/')) {   // assets: cache first, refresh in background
    e.respondWith(caches.match(r).then(m => {
      const net = fetch(r).then(res => {
        if (res.ok) { const cp = res.clone(); caches.open(CACHE).then(c => c.put(r, cp)); }
        return res;
      }).catch(() => m);
      return m || net;
    }));
  }
});
