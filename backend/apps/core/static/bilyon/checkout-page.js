/* The hosted checkout. Knows nothing secret: it shows what the server says and passes on what the customer picks. */
(function () {
  'use strict';
  var d = JSON.parse(document.getElementById('page').textContent), t = d.words, api = '/v1/public/checkout/' + d.id;
  var $ = function (id) { return document.getElementById(id); };
  var embedded = window.parent !== window, over = false, away = null, stay = false, timer = 0, seen = '';
  var phoneSize = window.matchMedia('(max-width: 820px) and (pointer: coarse)').matches;
  var names = {telebirr: 'telebirr', mpesa: 'M-PESA', card: t.card, bilyon: 'Bilyon'};

  function say(text, vars) {
    return text.replace(/\{(\w+)\}/g, function (_, k) { return vars && vars[k] !== undefined ? vars[k] : ''; });
  }
  function show(id) {
    ['choose', 'wait', 'over'].forEach(function (s) { $(s).hidden = s !== id; });
  }
  function note(text, tone) {
    $('note').hidden = !text; $('note').className = 'note ' + (tone || 'bad'); $('note').textContent = text || '';
  }
  function tell(type, extra) {  // the page we're embedded in, if it's on the shop's list
    if (embedded && d.parent) window.parent.postMessage(Object.assign({bilyon: type, id: d.id}, extra || {}), d.parent);
  }
  function call(path, body) {
    return fetch(api + path, body ? {method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify(body)} : {headers: {Accept: 'application/json'}})
      .then(function (r) { return r.json().then(function (j) { return {ok: r.ok, j: j}; }); });
  }

  function pick(way) {
    var r = document.querySelector('input[name=way][value=' + way + ']');
    if (r && !r.closest('.way').hidden) r.checked = true;
  }
  function choose(offered) {
    document.querySelectorAll('[data-way]').forEach(function (el) {
      el.hidden = !offered.some(function (m) { return m.code === el.dataset.way; });
    });
    if (!document.querySelector('input[name=way]:checked')) pick('bilyon');
    show('choose');
  }
  function waiting(a) {
    var v = {method: names[a.method]};
    if (a.action && a.action.type === 'phone') {
      v.phone = a.action.phone;
      $('wait-title').textContent = t.look_phone; $('wait-more').textContent = say(t.look_phone_more, v);
      $('reopen').hidden = true;
    } else if (away) {
      $('wait-title').textContent = t.away; $('wait-more').textContent = say(t.away_more, v);
      $('reopen').hidden = false; $('reopen').textContent = say(t.again, v);
    } else {
      $('wait-title').textContent = say(t.asking, v); $('wait-more').textContent = t.asking_more; $('reopen').hidden = true;
    }
    show('wait');
  }

  function finish(s) {
    over = true; clearTimeout(timer);
    $('left').textContent = '';
    if (s.status === 'succeeded' || s.status === 'authorized') {
      var held = s.status === 'authorized', back = s.return_url;
      $('done-title').textContent = held ? t.held : t.paid;
      $('done-more').textContent = held ? t.held_more : back && !embedded ? t.back : t.paid_more;
      $('done').hidden = false;
      if (d.status === 'pending') $('done').classList.add('pop');
      document.title = held ? t.held : t.paid;
      tell('paid', {status: s.status, ref_id: s.ref_id});
      if (back && !embedded && d.status === 'pending') setTimeout(function () { location.href = back; }, 2200);
      return;
    }
    $('over-title').textContent = t[s.status] || t.failed;
    show('over'); tell('over', {status: s.status});
    if (s.return_url && !embedded && d.status === 'pending') setTimeout(function () { location.href = s.return_url; }, 4000);
  }
  function apply(s) {
    if (over) return;
    if (s.status !== 'pending') { finish(s); return; }
    var a = s.attempt;
    if (a && a.status === 'waiting' && !stay) { waiting(a); return; }
    if (a && a.status === 'failed' && seen !== a.id) {
      seen = a.id; away = null; choose(s.methods); pick(a.method); note(a.reason || t.wrong);
    } else if ($('choose').hidden) {
      choose(s.methods);
    }
  }
  function poll() {
    clearTimeout(timer);
    call('').then(function (x) { if (x.ok) apply(x.j); }).catch(function () { if ($('wait').hidden) note(t.network, 'info'); })
      .finally(function () { if (!over) timer = setTimeout(poll, document.hidden ? 8000 : 2000); });
  }

  function digits(id) {
    var v = $(id).value.replace(/\D/g, '').replace(/^251/, '').replace(/^0/, '');
    if (v.length !== 9) { note(t.bad_phone); $(id).focus(); return ''; }
    return '0' + v;
  }
  function go(way, btn) {
    var body = {method: way}, wants = {bilyon: 'ph-bilyon', mpesa: 'ph-mpesa'}[way];
    if (wants && !(body.phone_number = digits(wants))) return;
    note(''); btn.disabled = true;
    var tab = embedded && !wants ? window.open('', '_blank') : null;  // before the answer, or the browser blocks it
    call(way === 'bilyon' ? '/push' : '/pay', way === 'bilyon' ? {phone_number: body.phone_number} : body).then(function (x) {
      if (!x.ok) { if (tab) tab.close(); note((x.j.error && x.j.error.message) || t.wrong); return; }
      if (way === 'bilyon') { note(t.sent, 'ok'); return; }
      stay = false; seen = '';
      var a = x.j.attempt;
      if (a.action.type === 'redirect') {
        if (!embedded) { location.href = a.action.url; return; }
        away = a.action.url;
        if (tab) { tab.opener = null; tab.location.href = away; }
      }
      waiting(a); poll();
    }).catch(function () { if (tab) tab.close(); note(t.network); })
      .finally(function () { setTimeout(function () { btn.disabled = false; }, way === 'bilyon' ? 4000 : 800); });
  }

  document.querySelectorAll('[data-go]').forEach(function (b) {
    b.addEventListener('click', function () { go(b.dataset.go, b); });
  });
  $('ways').addEventListener('submit', function (e) {
    e.preventDefault();
    var w = document.querySelector('input[name=way]:checked').value;
    go(w, document.querySelector('[data-go=' + w + ']'));
  });
  $('ways').addEventListener('change', function (e) { if (e.target.name === 'way') note(''); });
  $('other').addEventListener('click', function () { stay = true; away = null; call('').then(function (x) { choose(x.j.methods); }); });
  $('reopen').addEventListener('click', function () { window.open(away, '_blank', 'noopener'); });
  document.querySelectorAll('[data-sim]').forEach(function (b) {
    b.addEventListener('click', function () { call('/simulate', {outcome: b.dataset.sim}).then(poll); });
  });
  document.addEventListener('visibilitychange', function () { if (!document.hidden && !over) poll(); });

  $('open-app').hidden = !phoneSize; $('scan').hidden = phoneSize; $('ask').hidden = phoneSize;
  (function tick() {
    if (over) return;
    var s = Math.max(0, Math.round((Date.parse(d.expires_at) - Date.now()) / 1000)), h = Math.floor(s / 3600);
    var m = Math.floor(s / 60) % 60, two = function (n) { return String(n).padStart(2, '0'); };
    $('left').textContent = s && s < 86400 ? say(t.expires, {time: (h ? h + ':' + two(m) : m) + ':' + two(s % 60)}) : '';
    setTimeout(tick, 1000);
  })();
  if (d.status === 'pending') { apply(d.first); poll(); } else finish(d.first);
  tell('ready');
})();
