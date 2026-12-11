// STM's own files, kept on this device: the stylesheet, the script and the
// pictures under /static/. Each is asked for at an address stamped with the
// file's version (?v=, see add_static_version), so a kept copy is never out
// of date: a new version has a new address. Pages, /api/ answers and
// uploaded photos are never kept; they always come from the server.
// Served at /sw.js (main.service_worker) so it covers the whole site.
var STORE = "stm-files-v1";

self.addEventListener("install", function () {
  self.skipWaiting();
});

self.addEventListener("activate", function (e) {
  e.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all(names.filter(function (name) {
        return name.indexOf("stm-files-") === 0 && name !== STORE;
      }).map(function (name) { return caches.delete(name); }));
    }).then(function () { return self.clients.claim(); })
  );
});

function keepable(url) {
  return url.origin === self.location.origin
    && url.pathname.indexOf("/static/") === 0
    && url.pathname.indexOf("/static/uploads/") !== 0
    && url.searchParams.has("v");
}

// Older versions of the same file are dropped once a new one is kept.
function dropOlder(store, url) {
  return store.keys().then(function (kept) {
    return Promise.all(kept.filter(function (old) {
      var was = new URL(old.url);
      return was.pathname === url.pathname && was.search !== url.search;
    }).map(function (old) { return store.delete(old); }));
  });
}

self.addEventListener("fetch", function (e) {
  var req = e.request;
  if (req.method !== "GET") return;
  var url = new URL(req.url);
  if (!keepable(url)) return;
  e.respondWith(caches.open(STORE).then(function (store) {
    return store.match(req).then(function (kept) {
      if (kept) return kept;
      return fetch(req).then(function (res) {
        if (res.ok && res.type === "basic") {
          e.waitUntil(store.put(req, res.clone()).then(function () { return dropOlder(store, url); }));
        }
        return res;
      });
    });
  }));
});
