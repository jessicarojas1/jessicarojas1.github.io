// Shows the published SHA-256 of the download so users can verify it.
(function () {
  'use strict';
  var el = document.getElementById('pmSha');
  if (!el) return;
  fetch('dist/PowerMac-macOS.zip.sha256', { cache: 'no-store' })
    .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
    .then(function (t) {
      var hash = t.trim().split(/\s+/)[0];
      el.textContent = /^[0-9a-f]{64}$/.test(hash) ? hash : 'unavailable';
    })
    .catch(function () { el.textContent = 'unavailable'; });
})();
