self.addEventListener("push", function (event) {
  let data = { title: "Welcome to ZX ESPROT", body: "Your account is ready!" };
  try {
    if (event.data) data = event.data.json();
  } catch (e) {}
  event.waitUntil(
    self.registration.showNotification(data.title || "ZX ESPROT", {
      body: data.body || "",
      icon: "/static/images/logo.svg",
      badge: "/static/images/logo.svg",
      tag: "zx-fcm-alert"
    })
  );
});
