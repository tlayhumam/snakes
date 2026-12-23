const CACHE_NAME = "snakes-shell-v39";
const SHELL = ["/", "/manifest.webmanifest", "/favicon.svg", "/icons/icon-192.png", "/icons/icon-512.png", "/sukkara-studio.webp", "/snickz-loading.webp", "/snickz-lobby-gold.webp", "/snickz-lobby-emblems.webp", "/snickz-stadium.webp", "/snickz-arena-head.webp", "/snickz-power-icons.webp", "/snickz-profile-emblem.webp", "/snickz-cobra-scene.webp", "/snickz-profile-scene.webp", "/snickz-winners-scene.webp", "/snickz-roulette-scene.webp", "/snickz-challenges-scene.webp", "/snickz-challenges-archive.webp", "/snickz-reward-atlas.webp", "/snickz-settings-scene.webp", "/snickz-designer-scene.webp", "/snickz-podium-snakes.webp"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  const route = url.pathname.replace(/\.rsc$/, "");
  if (url.origin !== self.location.origin || route === "/snickz-lobby-music.mp3" || route.startsWith("/api/")
    || route === "/admin-login" || route === "/admin" || route.startsWith("/admin/")) return;

  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(async () => {
      if (url.pathname === "/") return await caches.match("/") ?? Response.error();
      return Response.error();
    }));
    return;
  }

  event.respondWith(
    caches.match(request).then(cached => cached || fetch(request).then(response => {
      if (response.ok) {
        const copy = response.clone();
        void caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
      }
      return response;
    }))
  );
});
