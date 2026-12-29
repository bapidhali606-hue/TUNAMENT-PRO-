// ZX OM FF notification worker
const ZX_NOTIFICATION_ICON = "/static/uploads/branding/logo_b9440fb78c.png?v=4";
const ZX_NOTIFICATION_BADGE = "/static/images/notif_badge.png?v=4";

self.addEventListener("push", function (event) {
  let data = { title: "ZX OM FF", body: "You have a new notification." };
  try {
    if (event.data) data = event.data.json();
  } catch (e) {}

  const title = data.title || "ZX OM FF";
  const options = {
    body: data.body || "",
    icon: ZX_NOTIFICATION_ICON,
    badge: ZX_NOTIFICATION_BADGE,
    tag: data.tag || "zx-fcm-alert",
    data: data.data || { url: data.url || "/" }
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", function (event) {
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
      if (self.clients.openWindow) return self.clients.openWindow(targetUrl);
    })
  );
});
