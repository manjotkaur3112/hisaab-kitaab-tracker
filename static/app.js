/* Offline queue + sync + install of the service worker. Loaded on every page for logged-in users. */
(function () {
  var KB = 'hk_boot', KQ = 'hk_queue', listeners = [];
  function read(k, d) { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } }
  function queue() { return read(KQ, []); }
  function setQueue(a) { try { localStorage.setItem(KQ, JSON.stringify(a)); } catch (e) {} changed(); }
  function uid() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 10); }
  function changed() { listeners.forEach(function (f) { try { f(); } catch (e) {} }); banner(); }

  function push(item) { item.id = uid(); var q = queue(); q.push(item); setQueue(q); if (navigator.onLine) sync(); }

  async function boot() {                       // remember workers + crops for offline use
    if (!navigator.onLine) return;
    try {
      var r = await fetch('/api/bootstrap', { credentials: 'same-origin' });
      if (r.ok) { localStorage.setItem(KB, JSON.stringify(await r.json())); changed(); }
    } catch (e) {}
  }

  var syncing = false;
  async function sync() {
    var q = queue();
    if (!q.length || !navigator.onLine || syncing) return 0;
    syncing = true;
    try {
      var r = await fetch('/api/sync', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items: q }) });
      if (!r.ok) return 0;                      // e.g. logged out: keep the queue
      var j = await r.json(), done = {};
      (j.done || []).forEach(function (id) { done[id] = 1; });
      setQueue(queue().filter(function (x) { return !done[x.id]; }));
      if (j.saved) boot();
      return j.saved || 0;
    } catch (e) { return 0; } finally { syncing = false; }
  }

  function banner() {
    var bar = document.getElementById('offbar');
    if (!bar) return;
    var n = queue().length, off = !navigator.onLine;
    bar.hidden = !(off || n);
    if (bar.hidden) return;
    document.getElementById('offtxt').textContent = (off ? bar.dataset.offline : '') + (n ? ' ' + bar.dataset.pending + ': ' + n : '');
    document.getElementById('syncbtn').hidden = off || !n;
  }

  window.HK = { queue: queue, push: push, sync: sync, boot: boot,
    data: function () { return read(KB, { workers: [], crops: [] }); },
    onchange: function (f) { listeners.push(f); } };

  window.addEventListener('online', function () { sync().then(boot); banner(); });
  window.addEventListener('offline', banner);
  document.addEventListener('DOMContentLoaded', function () {
    var b = document.getElementById('syncbtn');
    if (b) b.addEventListener('click', function () { sync(); });
    document.querySelectorAll('[data-logout]').forEach(function (a) {   // do not leave data on shared phones
      a.addEventListener('click', function () {
        localStorage.removeItem(KB);
        if (window.caches) caches.keys().then(function (ks) { ks.forEach(function (k) { caches.delete(k); }); });
      });
    });
    banner(); boot(); sync();
  });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(function () {});
})();
