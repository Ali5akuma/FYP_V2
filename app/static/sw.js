/* Shows a friendly page when the phone is offline. Farm data is never stored here, since phones are shared. */
const CACHE = 'crop-pulse-1', FILES = ['/static/offline.html', '/static/logo.svg'];
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
    if (e.request.mode === 'navigate' && e.request.method === 'GET') {
        e.respondWith(fetch(e.request).catch(() => caches.match('/static/offline.html')));
    } else if (new URL(e.request.url).pathname === '/static/logo.svg') {
        e.respondWith(fetch(e.request).catch(() => caches.match('/static/logo.svg')));
    }
});
