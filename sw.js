const CACHE_NAME = "carsharing-map-20261227-v1"; // bumped: 97 GoSmart App-verified stations + street-level GoSmart dual-Taipei roadside polygons
const STATIC_ASSETS = [
  "./",
  "./index.html",
  "./app.css",
  "./app.js",
  "./manifest.json",
  "./lib/leaflet.css",
  "./lib/leaflet.js",
  "./lib/leaflet.markercluster.js",
  "./lib/MarkerCluster.css",
  "./lib/MarkerCluster.Default.css",
  "./data/uride_stations.json",
  "./data/gosmart_stations.json",
  "./data/irent_stations.json",
  "./data/zones.json",
  "./data/metro_lines.json",
  "./data/metro_stations.json",
  "./icon-192.png",
  "./icon-512.png"
];

// On install, cache all static assets
self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => {
      console.log("[Service Worker] Pre-caching static assets");
      return cache.addAll(STATIC_ASSETS);
    })
  );
  self.skipWaiting();
});

// On activate, clean up old caches
self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys => {
      return Promise.all(
        keys.map(key => {
          if (key !== CACHE_NAME) {
            console.log("[Service Worker] Deleting old cache:", key);
            return caches.delete(key);
          }
        })
      );
    })
  );
  self.clients.claim();
});

// Fetch event handler
self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;

  const url = new URL(event.request.url);

  // 1. 站點 JSON 資料檔（/data/*.json）：採用 Network-First 策略，確保連線時永遠取得最新站點，離線時自動回退至快取
  if (url.pathname.includes("/data/") && url.pathname.endsWith(".json")) {
    event.respondWith(
      fetch(event.request)
        .then(networkResponse => {
          if (networkResponse && networkResponse.status === 200) {
            const responseToCache = networkResponse.clone();
            caches.open(CACHE_NAME).then(cache => {
              cache.put(event.request, responseToCache);
            });
          }
          return networkResponse;
        })
        .catch(() => caches.match(event.request))
    );
    return;
  }

  // 2. 地圖圖磚（OpenStreetMap）：採用 Cache-First 策略，節省行動數據流量
  if (url.hostname.includes("tile.openstreetmap.org") || url.hostname.includes("basemaps.cartocdn.com")) {
    event.respondWith(
      caches.match(event.request).then(cachedResponse => {
        if (cachedResponse) {
          return cachedResponse;
        }
        return fetch(event.request).then(networkResponse => {
          if (networkResponse && networkResponse.status === 200) {
            const responseToCache = networkResponse.clone();
            caches.open(CACHE_NAME).then(cache => {
              cache.put(event.request, responseToCache);
            });
          }
          return networkResponse;
        }).catch(() => new Response("", { status: 404 }));
      })
    );
    return;
  }

  // 非本站網域之外部 API（如地標／門牌地理編碼查詢）直接走網路，不攔截快取
  if (url.origin !== self.location.origin) {
    return;
  }

  // 3. 靜態資源（HTML/CSS/JS）：改用 Network-First 策略（連線時永遠取得最新程式碼與樣式，離線時自動回退至快取）
  event.respondWith(
    fetch(event.request)
      .then(networkResponse => {
        if (networkResponse && networkResponse.status === 200) {
          const responseToCache = networkResponse.clone();
          caches.open(CACHE_NAME).then(cache => {
            cache.put(event.request, responseToCache);
          });
        }
        return networkResponse;
      })
      .catch(() => caches.match(event.request, { ignoreSearch: true }))
  );
});
