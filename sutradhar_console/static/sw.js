// Copyright 2026 NG-NeXT Tech Private Limited
// SPDX-License-Identifier: AGPL-3.0-or-later

// Sutradhar service worker. Present so the console can be installed; it caches nothing,
// because every page shows live state.
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("fetch", function () {});
