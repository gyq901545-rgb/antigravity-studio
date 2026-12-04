/* Antigravity Service Worker：代码脚本网络优先，vendor/图标缓存兜底 */
const BASE = self.location.pathname.replace(/\/static\/sw\.js$/, '');
const CACHE = 'agweb-v15';
const INSTANCE_SCOPE = (BASE || '/').replace(/^\/+|\/+$/g, '').replace(/[^a-zA-Z0-9._-]+/g, '_') || 'root';
const CACHE_PREFIX = 'agweb-' + INSTANCE_SCOPE + '-';
const INSTANCE_CACHE = CACHE_PREFIX + CACHE;
const ASSETS = [
  BASE + '/static/icon-192.png', BASE + '/static/icon-512.png',
  BASE + '/static/manifest.json', BASE + '/static/offline.html'
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(INSTANCE_CACHE).then(c => c.addAll(ASSETS))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys =>
    Promise.all(
      keys
        .filter(k => k !== INSTANCE_CACHE && (k.startsWith(CACHE_PREFIX) || (INSTANCE_SCOPE === 'root' && /^agweb-v\d+$/.test(k))))
        .map(k => caches.delete(k))
    )
  ).then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  const relPath = BASE && url.pathname.startsWith(BASE + '/') ? url.pathname.slice(BASE.length) : url.pathname;
  // API 与 SSE 绝不缓存
  if (relPath.startsWith('/api/') || relPath.startsWith('/uploads/')) return;

  // 应用脚本/样式与构建清单（非 vendor）：网络优先，确保更新立即可见，仅缓存 200 OK
  if (relPath.startsWith('/static/') && !relPath.startsWith('/static/vendor/') &&
      (relPath.endsWith('.js') || relPath.endsWith('.css') || relPath === '/static/app-studio.manifest.json')) {
    e.respondWith(
      fetch(e.request).then(r => {
        if (r && r.ok) {
          const cp = r.clone();
          caches.open(INSTANCE_CACHE).then(c => c.put(e.request, cp));
        }
        return r;
      }).catch(() => caches.match(e.request))
    );
    return;
  }

  // vendor 与图标字体等不可变静态资源：缓存优先，仅缓存 200 OK
  if (relPath.startsWith('/static/')) {
    e.respondWith(
      caches.match(e.request).then(hit => hit ||
        fetch(e.request).then(r => {
          if (r && r.ok) {
            const cp = r.clone();
            caches.open(INSTANCE_CACHE).then(c => c.put(e.request, cp));
          }
          return r;
        })
      )
    );
    return;
  }
  // 页面：网络优先，失败回缓存（离线提示）
  e.respondWith(
    fetch(e.request).catch(() =>
      caches.match(e.request).then(hit => hit || caches.match(BASE + '/static/offline.html'))
    )
  );
});
