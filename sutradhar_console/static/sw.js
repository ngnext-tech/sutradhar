// Copyright 2026 NG-NeXT Tech Private Limited
// SPDX-License-Identifier: AGPL-3.0-or-later

// Sutradhar service worker. It caches nothing, because every page shows live state.
// It exists so the console can be installed, and to show notifications the console sends.
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("fetch", function () {});

self.addEventListener("push", function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "Sutradhar", {
    body: d.body || "", tag: d.tag || undefined, renotify: !!d.tag,
    icon: "/static/icon-192.png", badge: "/static/icon-192.png", data: { url: d.url || "/waiting" }
  }));
});

self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  var url = new URL((e.notification.data && e.notification.data.url) || "/waiting", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (all) {
    for (var i = 0; i < all.length; i++) {
      if ("focus" in all[i]) { return all[i].focus().then(function (c) { return "navigate" in c ? c.navigate(url) : c; }); }
    }
    return self.clients.openWindow(url);
  }));
});
