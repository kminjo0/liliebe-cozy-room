// RoseLock Service Worker — PWA Shell Cache + Real Background Web Push Notifications (iOS 16.4+, Android, Desktop)
const CACHE_NAME = "roselock-pwa-v31";
const SHELL_ASSETS = [
  "./",
  "./index.html",
  "./manifest.json",
  "./cover-front.png?v=roselock2",
  "./icon-192.png",
  "./apple-touch-icon.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

// Network-first for HTML & app files so Cloudflare Pages updates arrive right away, cache fallback when offline
self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (req.mode === "navigate" || url.pathname.endsWith(".html") || url.pathname === "/") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match(req).then((r) => r || caches.match("./index.html")))
    );
    return;
  }

  event.respondWith(
    caches.match(req).then((cached) =>
      cached ||
      fetch(req).then((res) => {
        if (res.ok && res.type === "basic") {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      })
    )
  );
});

// Real Background Web Push Event (works on iPhone/iPad Lock Screen once installed via Add to Home Screen!)
self.addEventListener("push", (event) => {
  let payload = {
    title: "RoseLock ♡",
    body: "Ada pengingat hangat di kamarmu!",
    tag: "roselock-reminder",
    url: "./"
  };
  try {
    if (event.data) {
      const parsed = event.data.json();
      if (parsed && typeof parsed === "object") payload = { ...payload, ...parsed };
    }
  } catch {
    try {
      const txt = event.data?.text();
      if (txt) payload.body = txt;
    } catch {}
  }

  event.waitUntil(
    self.registration.showNotification(payload.title || "RoseLock ♡", {
      body: payload.body || "",
      icon: payload.icon || "./icon-192.png",
      badge: "./icon-192.png",
      tag: payload.tag || "roselock-reminder",
      renotify: true,
      vibrate: [120, 60, 120],
      data: { url: payload.url || "./" }
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = new URL(event.notification?.data?.url || "./", self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.startsWith(self.location.origin)) {
          client.focus();
          client.postMessage({ type: "ROSELOCK_NAV", url: targetUrl });
          return;
        }
      }
      return self.clients.openWindow(targetUrl);
    })
  );
});
