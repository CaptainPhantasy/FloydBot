/* FLOYDBOT app shell. API responses always come from the Mac. */
const VERSION = 'floydbot-v15';
const SHELL = [
  '/', '/index.html', '/style.css', '/preview.css', '/interface.css', '/prompts.css', '/typography.css', '/runtime.css', '/chat.css?v=7', '/chat-features.js', '/vendor/highlight-11.11.1.min.js', '/vendor/katex-0.16.22/katex.min.js', '/vendor/katex-0.16.22/katex.min.css',
  '/boot.js', '/interface-init.js', '/app.js', '/core.js', '/markdown.js', '/local-tools.js', '/mind.js',
  '/spending.js', '/readability.js', '/preview.js', '/apps.js', '/connections.js', '/skills.js', '/interface.js',
  '/vendor/markdown-it-14.1.0.min.js', '/vendor/qrcode.js', '/onboarding.js', '/onboarding.css', '/sharing.js', '/favicon.svg', '/staff-presets.json',
  '/assets/office-evening.png', '/assets/office-morning.png', '/assets/icon-192.png', '/assets/icon-512.png'
];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(VERSION).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key !== VERSION).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/media/') || url.pathname.startsWith('/backgrounds/')) return;
  event.respondWith(fetch(request).then(response => {
    if (response.ok) caches.open(VERSION).then(cache => cache.put(request, response.clone()));
    return response;
  }).catch(() => caches.match(request).then(hit => hit || caches.match('/index.html'))));
});
