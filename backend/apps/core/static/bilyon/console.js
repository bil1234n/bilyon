/* Shared behaviour for the dashboard and the staff console. No inline handlers anywhere, so the page policy can
   refuse every script that isn't ours. */
(function () {
  "use strict";
  document.querySelectorAll("tr[data-href]").forEach(function (r) {
    r.addEventListener("click", function (e) {
      if (!e.target.closest("a,button,form,input,select,label")) window.location = r.dataset.href;
    });
  });
  document.querySelectorAll("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy);
      b.textContent = "Copied";
    });
  });
  document.querySelectorAll("[data-refresh]").forEach(function (b) {
    setTimeout(function () { window.location.reload(); }, Number(b.dataset.refresh) * 1000);
  });
  document.querySelectorAll("[data-confirm]").forEach(function (b) {
    b.addEventListener("click", function (e) {
      if (!window.confirm(b.dataset.confirm)) e.preventDefault();
    });
  });
})();
