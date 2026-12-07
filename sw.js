// 2.9.115 (owner, 7 Dec: "installing as an app"): the page and its script come from the network first, so an update
// shows at once; the copy kept here is used only when the phone is offline. Data files (*.json) are not touched here:
// the page keeps its own last copy of page.json and says when it is showing it.
const SHELL = 'pead-shell-v1';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('pead-shell-') && k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== 'GET' || u.origin !== self.location.origin || u.pathname.endsWith('.json')) return;
  e.respondWith(fetch(req).then(r => {
    if (r.ok) { const c = r.clone(); caches.open(SHELL).then(x => x.put(req, c)).catch(() => {}); }
    return r;
  }).catch(() => caches.match(req, { ignoreSearch: true })
    .then(r => r || (req.mode === 'navigate' ? caches.match('./', { ignoreSearch: true }) : null))
    .then(r => r || Response.error())));
});
