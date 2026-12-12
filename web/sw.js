// r27 (02 ADV-02-1, 13 ADV-13-1 r26): the one lock-screen ping, one lot before her piece. Nothing is cached here.
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.title || "Your piece is next", {
    body: d.body || "", tag: d.tag || "lot-ahead", renotify: true, icon: "/icon.svg", badge: "/icon.svg",
    data: { url: d.url || "/" } }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then((ws) => {
    const w = ws.find((x) => new URL(x.url).origin === self.location.origin);
    return w ? w.navigate(url).then((x) => (x || w).focus()) : clients.openWindow(url);
  }));
});
