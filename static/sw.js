self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ("focus" in client) {
          client.navigate(targetUrl).catch(() => {});
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
    })
  );
});

self.addEventListener("push", (event) => {
  let payload = {};
  try { payload = event.data ? event.data.json() : {}; } catch (_) {}
  const data = payload.notification || payload.data || {};
  const title = data.title || "ZX OM FF";
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || "You have a new update.",
    icon: "/static/images/zx-icon-192.png",
    badge: "/static/images/zx-icon-monochrome.png",
    tag: "zx-" + title.slice(0, 24),
    data: { url: "/profile" }
  }));
});
