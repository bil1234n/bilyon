/* Money somebody sent as a link. The part after # is the key to the money: it opens the app, and is sent to our server
   once, in the body of a request, to show who it's from. It never appears in an address the server sees or logs. */
(function () {
  'use strict';
  var d = JSON.parse(document.getElementById('page').textContent), key = location.hash.slice(1);
  var $ = function (id) { return document.getElementById(id); };
  function gone() { $('get').hidden = true; $('gone').hidden = false; }
  if (key.length < 16) { gone(); return; }
  $('open').href = 'bilyon://claim/' + d.id + '#' + encodeURIComponent(key);
  fetch('/v1/public/links/' + d.id, {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({secret: key})}).then(function (r) { return r.ok ? r.json() : null; }).then(function (s) {
    if (!s) { gone(); return; }
    var whole = Math.floor(s.amount / 100);
    $('who').textContent = d.words.sent_you.replace('{shop}', s.from);
    $('whole').textContent = whole.toLocaleString('en-US'); $('cents').textContent = '.' + String(s.amount % 100).padStart(2, '0');
    if (s.currency !== 'ETB') $('sum').firstElementChild.textContent = s.currency;
    $('sum').hidden = false; $('memo').textContent = s.memo || '';
    $('until').textContent = d.words.until.replace('{time}', new Date(s.expires_at).toLocaleString(document.documentElement.lang === 'am' ? 'am-ET' : 'en-GB',
      {weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit'}));
  }).catch(function () {});
})();
