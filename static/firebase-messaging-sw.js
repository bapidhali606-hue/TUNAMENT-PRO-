// ZX OM FF Firebase web-push worker
const ZX_ICON = "/static/images/zx-icon-192.png?v=20261230";
const ZX_BADGE = "/static/images/zx-icon-monochrome.png?v=20261230";
self.addEventListener("push", event => {
  let payload = {};
  try { payload = event.data ? event.data.json() : {}; } catch (_) {}
  const data = payload.notification || payload.data || payload;
  event.waitUntil(self.registration.showNotification(data.title || "ZX OM FF", {
    body: data.body || data.message || "You have a new update.",
    icon: ZX_ICON, badge: ZX_BADGE, tag: data.tag || "zx-fcm-alert",
    data: { url: data.url || "/" }
  }));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(self.clients.matchAll({type:"window",includeUncontrolled:true}).then(clients=>{
    for(const client of clients){if("focus" in client){client.navigate(target).catch(()=>{});return client.focus();}}
    if(self.clients.openWindow)return self.clients.openWindow(target);
  }));
});
