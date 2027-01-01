/* Bilyon checkout inside your own page.
 *
 *   <script src="https://YOUR-BILYON-SERVER/js/checkout.js"></script>
 *   Bilyon.pay(checkout_url, {onPaid: function (p) {...}, onClose: function () {...}})
 *
 * `checkout_url` comes from POST /v1/checkout/initialize on your server. Add your website under Developers, Websites
 * first. onPaid is for showing a thank-you: deliver only after your server saw the webhook or called /v1/checkout/verify.
 */
(function () {
  'use strict';
  var me = document.currentScript, home = new URL(me && me.src ? me.src : location.href).origin, open = null;

  function close(told) {
    if (!open) return;
    var o = open; open = null;
    window.removeEventListener('message', o.hear);
    document.removeEventListener('keydown', o.key);
    o.box.remove(); document.documentElement.style.overflow = o.scroll;
    if (o.focus && o.focus.focus) o.focus.focus();
    if (!told && o.opts.onClose) o.opts.onClose();
  }

  function pay(where, opts) {
    var id = String(where).match(/[0-9a-f]{8}-[0-9a-f-]{27}/i);
    if (!id) throw new Error('Bilyon.pay needs the checkout_url from /v1/checkout/initialize');
    close(true);
    var box = document.createElement('div'), frame = document.createElement('iframe'), x = document.createElement('button');
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', 'Pay with Bilyon');
    box.style.cssText = 'position:fixed;inset:0;z-index:2147483000;background:rgba(6,28,20,.62);display:grid;place-items:center;padding:12px';
    var inner = document.createElement('div');
    inner.style.cssText = 'position:relative;width:min(440px,100%);height:min(720px,100%)';
    frame.src = home + '/checkout/' + id[0] + '?embed=1&parent=' + encodeURIComponent(location.origin);
    frame.title = 'Pay with Bilyon'; frame.allow = 'clipboard-write';
    frame.style.cssText = 'width:100%;height:100%;border:0;border-radius:18px;background:#fff;display:block';
    x.type = 'button'; x.setAttribute('aria-label', 'Close'); x.textContent = '\u00d7';
    x.style.cssText = 'position:absolute;top:10px;right:10px;width:44px;height:44px;border:0;border-radius:50%;background:rgba(255,255,255,.16);' +
      'color:#fff;font:26px/1 system-ui;cursor:pointer';
    x.onclick = function () { close(false); };
    inner.appendChild(frame); inner.appendChild(x); box.appendChild(inner);
    var o = open = {box: box, opts: opts || {}, focus: document.activeElement, scroll: document.documentElement.style.overflow,
      key: function (e) { if (e.key === 'Escape') close(false); },
      hear: function (e) {
        if (e.origin !== home || e.source !== frame.contentWindow || !e.data || !e.data.bilyon) return;
        if (e.data.bilyon === 'paid') {
          setTimeout(function () {
            if (open !== o) return;
            close(true);
            if (o.opts.onPaid) o.opts.onPaid({id: e.data.id, ref_id: e.data.ref_id, status: e.data.status});
          }, 1800);
        }
      }};
    window.addEventListener('message', o.hear); document.addEventListener('keydown', o.key);
    document.documentElement.style.overflow = 'hidden';
    document.body.appendChild(box); x.focus();
    return {close: function () { close(false); }};
  }

  window.Bilyon = {pay: pay, close: function () { close(false); }};
})();
