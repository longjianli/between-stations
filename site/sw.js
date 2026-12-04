/* Between Stations — service worker.
 *
 * BUILD and the SHELL list below are rewritten by scripts/stamp_sw.py (run on every deploy):
 * BUILD is a hash of the shell files, so a changed shell installs a new worker and cache.
 *
 * Strategy
 *   navigations (the app page)   -> cached index.html, then network, then a tiny offline page
 *   shell assets (SHELL)         -> cache-first
 *   data/articles.json           -> stale-while-revalidate; a changed body updates the cache and
 *                                   posts {type: "DATA_UPDATED"} to every open page
 *   data/archive/*.json?v=<hash> -> cache-first by full URL; a fetched shard is stored only if
 *                                   it is the version the cached index lists, and then the
 *                                   other versions are pruned; offline falls back to any
 *                                   cached version
 *   other same-origin GETs       -> cache-first with runtime caching
 *   cross-origin (api.github.com)-> not intercepted, never cached
 */
'use strict';

const BUILD = "1407af0fbcca";
// <shell>
const SHELL = [
  "index.html",
  "manifest.json",
  "assets/app.css",
  "assets/app.js",
  "assets/boot.js",
  "assets/icons/apple-touch-icon.png",
  "assets/icons/favicon.svg",
  "assets/icons/icon-192.png",
  "assets/icons/icon-512.png",
  "assets/icons/maskable-512.png",
  "assets/md.js",
  "vendor/katex/fonts/KaTeX_AMS-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Caligraphic-Bold.woff2",
  "vendor/katex/fonts/KaTeX_Caligraphic-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Fraktur-Bold.woff2",
  "vendor/katex/fonts/KaTeX_Fraktur-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Main-Bold.woff2",
  "vendor/katex/fonts/KaTeX_Main-BoldItalic.woff2",
  "vendor/katex/fonts/KaTeX_Main-Italic.woff2",
  "vendor/katex/fonts/KaTeX_Main-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Math-BoldItalic.woff2",
  "vendor/katex/fonts/KaTeX_Math-Italic.woff2",
  "vendor/katex/fonts/KaTeX_SansSerif-Bold.woff2",
  "vendor/katex/fonts/KaTeX_SansSerif-Italic.woff2",
  "vendor/katex/fonts/KaTeX_SansSerif-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Script-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Size1-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Size2-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Size3-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Size4-Regular.woff2",
  "vendor/katex/fonts/KaTeX_Typewriter-Regular.woff2",
  "vendor/katex/katex.min.css",
  "vendor/katex/katex.min.js"
];
// </shell>

const SCOPE = self.registration.scope;
const SHELL_CACHE = 'bs-shell-' + BUILD;
const DATA_CACHE = 'bs-data-v1';
const RUNTIME_CACHE = 'bs-runtime-v1';
const INDEX_URL = new URL('data/articles.json', SCOPE).href;
const INDEX_HTML = new URL('index.html', SCOPE).href;
const DATA_PREFIX = new URL('data/', SCOPE).href;
const ARCHIVE_PREFIX = new URL('data/archive/', SCOPE).href;
const SHELL_URLS = SHELL.map((p) => new URL(p, SCOPE).href);
const SHELL_SET = new Set(SHELL_URLS);
const SCOPE_PATH = new URL(SCOPE).pathname;

const OFFLINE_HTML = '<!doctype html><html lang="zh-CN"><meta charset="utf-8">' +
  '<meta name="viewport" content="width=device-width,initial-scale=1"><title>两站之间 · 离线</title>' +
  '<body style="font:16px/1.7 system-ui,-apple-system,sans-serif;background:#FAF9F5;color:#1F1E1D;max-width:34em;margin:14vh auto;padding:0 20px">' +
  '<h1 style="font:600 22px Georgia,\'Songti SC\',serif">两站之间 · Between Stations</h1>' +
  '<p>当前离线，且这台设备还没有缓存本站。请在有网络时打开一次，之后即可离线阅读。</p>' +
  '<p style="color:#6E6B65">You are offline and this site has not been cached on this device yet. Open it once while online; after that it works offline.</p>' +
  '</body></html>';

// ------------------------------------------------------------------ lifecycle

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL_CACHE);
    await cache.addAll(SHELL_URLS.map((u) => new Request(u, { cache: 'reload' })));
    try {
      await refreshIndex({ notify: false, warm: false });
    } catch (e) {
      /* data is best-effort during install */
    }
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys
      .filter((k) => k.startsWith('bs-shell-') && k !== SHELL_CACHE)
      .map((k) => caches.delete(k)));
    if (self.registration.navigationPreload) {
      try { await self.registration.navigationPreload.disable(); } catch (e) { /* ignore */ }
    }
    await self.clients.claim();
    // Warm the full library in the background (does not block activation).
    warmFromCachedIndex().catch(() => {});
  })());
});

self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  } else if (data.type === 'VERSION' && event.ports && event.ports[0]) {
    event.ports[0].postMessage({ build: BUILD });
  } else if (data.type === 'WARM') {
    event.waitUntil(warmFromCachedIndex().catch(() => {}));
  }
});

// ------------------------------------------------------------------ routing

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;     // api.github.com etc.: straight to network
  if (!req.url.startsWith(SCOPE)) return;
  const clean = url.origin + url.pathname;

  if (req.mode === 'navigate') {
    event.respondWith(isAppPage(url) ? serveAppPage(req) : networkFirst(req, RUNTIME_CACHE));
    return;
  }
  if (clean === INDEX_URL) {
    handleIndex(event);
    return;
  }
  if (clean.startsWith(ARCHIVE_PREFIX) && clean.endsWith('.json')) {
    event.respondWith(handleShard(req, url));
    return;
  }
  if (SHELL_SET.has(clean)) {
    event.respondWith(cacheFirst(req, SHELL_CACHE, clean));
    return;
  }
  if (clean.startsWith(DATA_PREFIX)) {
    event.respondWith(networkFirst(req, RUNTIME_CACHE));
    return;
  }
  event.respondWith(cacheFirst(req, RUNTIME_CACHE, null));
});

function isAppPage(url) {
  const p = url.pathname;
  if (p === SCOPE_PATH || p === SCOPE_PATH + 'index.html') return true;
  const last = p.slice(p.lastIndexOf('/') + 1);
  return p.startsWith(SCOPE_PATH) && last.indexOf('.') === -1;
}

async function serveAppPage(req) {
  const hit = await caches.match(INDEX_HTML, { ignoreSearch: true });
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res && res.ok) return res;
    return offlinePage();
  } catch (e) {
    return offlinePage();
  }
}

function offlinePage() {
  return new Response(OFFLINE_HTML, { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

async function cacheFirst(req, cacheName, key) {
  const hit = await caches.match(key || req, key ? { ignoreSearch: true } : undefined);
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res && res.ok && res.type === 'basic') {
      const cache = await caches.open(cacheName);
      await cache.put(key || req, res.clone());
    }
    return res;
  } catch (e) {
    return new Response('', { status: 504, statusText: 'Offline' });
  }
}

async function networkFirst(req, cacheName) {
  try {
    const res = await fetch(req);
    if (res && res.ok && res.type === 'basic') {
      const cache = await caches.open(cacheName);
      await cache.put(req, res.clone());
    }
    return res;
  } catch (e) {
    const hit = await caches.match(req);
    if (hit) return hit;
    if (req.mode === 'navigate') return offlinePage();
    return new Response('', { status: 504, statusText: 'Offline' });
  }
}

// ------------------------------------------------------------------ data: articles.json (SWR)

function jsonResponse(text) {
  return new Response(text, { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
}

function offlineIndex() {
  return new Response(JSON.stringify({ error: 'offline' }), {
    status: 503, statusText: 'Offline', headers: { 'Content-Type': 'application/json; charset=utf-8' }
  });
}

// Fetch articles.json from the network; if it differs from the cached copy, store it,
// optionally notify pages and warm the shards it lists. Resolves to the fresh text.
async function refreshIndex(opts) {
  const res = await fetch(INDEX_URL, { cache: 'no-cache', credentials: 'same-origin' });
  if (!res || !res.ok) throw new Error('index HTTP ' + (res && res.status));
  const text = await res.text();
  JSON.parse(text);  // never cache a truncated / invalid body
  const cache = await caches.open(DATA_CACHE);
  const old = await cache.match(INDEX_URL);
  const oldText = old ? await old.text() : null;
  if (oldText !== text) {
    await cache.put(INDEX_URL, jsonResponse(text));
    if (opts.notify && oldText !== null) await notifyClients({ type: 'DATA_UPDATED' });
  }
  if (opts.warm) await warmShards(text);
  return text;
}

function handleIndex(event) {
  const cached = caches.open(DATA_CACHE).then((c) => c.match(INDEX_URL));
  const fresh = refreshIndex({ notify: true, warm: true });
  event.waitUntil(fresh.catch(() => {}));
  event.respondWith((async () => {
    const hit = await cached;
    if (hit) return hit;
    try {
      return jsonResponse(await fresh);
    } catch (e) {
      return offlineIndex();
    }
  })());
}

async function notifyClients(msg) {
  const list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  list.forEach((c) => c.postMessage(msg));
}

// ------------------------------------------------------------------ data: one shard per edition

function shardUrl(s) {
  return new URL(s.path, SCOPE).href + '?v=' + encodeURIComponent(s.v || '');
}

async function pruneOtherVersions(cache, url) {
  const keys = await cache.keys();
  await Promise.all(keys.map((k) => {
    const u = new URL(k.url);
    return (u.pathname === url.pathname && u.search !== url.search) ? cache.delete(k) : null;
  }));
}

async function anyCachedVersion(cache, pathname) {
  const keys = await cache.keys();
  for (const k of keys) {
    if (new URL(k.url).pathname === pathname) return cache.match(k);
  }
  return null;
}

// The version ("v") that the cached articles.json lists for a shard path, or null if unknown.
let indexMemo = { text: null, versions: null };
async function currentShardVersion(cache, pathname) {
  const hit = await cache.match(INDEX_URL);
  if (!hit) return null;
  const text = await hit.text();
  if (text !== indexMemo.text) {
    const versions = new Map();
    try {
      const index = JSON.parse(text);
      for (const s of (index && index.shards) || []) versions.set(new URL(s.path, SCOPE).pathname, String(s.v || ''));
    } catch (e) { /* treat as unknown */ }
    indexMemo = { text, versions };
  }
  return indexMemo.versions.has(pathname) ? indexMemo.versions.get(pathname) : null;
}

// Store a fetched shard and prune its other versions, but only while it is the version the
// cached index lists. A page (or a warm-up pass) still holding yesterday's index must not put
// the old version back and prune today's; the server ignores ?v=, and a CDN may not.
async function storeShard(cache, key, url, res) {
  const current = await currentShardVersion(cache, url.pathname);
  if (current !== null && current !== (url.searchParams.get('v') || '')) return false;
  await cache.put(key, res.clone());
  await pruneOtherVersions(cache, url);
  return true;
}

async function handleShard(req, url) {
  const cache = await caches.open(DATA_CACHE);
  const hit = await cache.match(req);
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res && res.ok) await storeShard(cache, req, url, res);
    return res;
  } catch (e) {
    const older = await anyCachedVersion(cache, url.pathname);
    if (older) return older;
    return new Response(JSON.stringify({ schema: 1, articles: [], offline: true }), {
      status: 503, statusText: 'Offline', headers: { 'Content-Type': 'application/json; charset=utf-8' }
    });
  }
}

async function warmShards(indexText) {
  let index;
  try { index = JSON.parse(indexText); } catch (e) { return; }
  const shards = (index && index.shards) || [];
  const cache = await caches.open(DATA_CACHE);
  for (const s of shards) {
    const u = shardUrl(s);
    if (await cache.match(u)) continue;
    try {
      const res = await fetch(u, { credentials: 'same-origin' });
      if (res && res.ok) await storeShard(cache, u, new URL(u), res);
    } catch (e) {
      return;  // offline: try again next time
    }
  }
}

async function warmFromCachedIndex() {
  const cache = await caches.open(DATA_CACHE);
  const hit = await cache.match(INDEX_URL);
  if (hit) await warmShards(await hit.text());
}
