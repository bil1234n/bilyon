/* Waits for the phone to approve this browser. */
(function () {
  "use strict";
  var box = document.querySelector("[data-poll]");
  if (!box) return;
  var note = document.getElementById("scan-note");
  function again(ms) { window.setTimeout(ask, ms); }
  function ask() {
    fetch(box.dataset.poll, {credentials: "same-origin", headers: {Accept: "application/json"}})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.status === "approved") { note.textContent = "Approved. Opening your dashboard."; window.location = d.to; return; }
        if (d.status === "denied") { note.textContent = "Refused on the phone. Reload the page to try again."; return; }
        if (d.status === "expired" || d.status === "used") { window.location.reload(); return; }
        again(2000);
      })
      .catch(function () { again(4000); });
  }
  again(2000);
})();
