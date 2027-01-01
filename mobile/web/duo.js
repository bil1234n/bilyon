/* Two copies of the app on one table. Moving them together is what the phones feel as a touch. */
(function () {
  var stage = document.getElementById('stage'), units = {a: document.getElementById('a'), b: document.getElementById('b')};
  var air = new BroadcastChannel('bilyon-touch');
  var pos = {}, near = false, scale = 0.8, W = 416, H = 918, TOUCH = 10;
  ['a', 'b'].forEach(function (k) { units[k].querySelector('iframe').src = 'index.html?phone=' + k + '&held=1'; });

  function home() {
    scale = Math.min(1, (stage.clientHeight - 24) / H, (stage.clientWidth - 90) / (2 * W));
    var gap = Math.min(170, stage.clientWidth - 2 * W * scale - 60);
    var x = (W * scale + Math.max(gap, 24)) / 2;
    pos = {a: {x: -x, y: 0}, b: {x: x, y: 0}};
    draw();
  }
  function draw() {
    ['a', 'b'].forEach(function (k) {
      units[k].style.transform = 'translate(' + pos[k].x + 'px,' + pos[k].y + 'px) scale(' + scale + ')';
    });
    check();
  }
  // Touching means the edges meet and the phones overlap for at least a third of their length.
  function check() {
    var dx = pos.b.x - pos.a.x, gap = Math.abs(dx) - W * scale, level = Math.abs(pos.b.y - pos.a.y) < H * scale * 0.66;
    var on = gap < TOUCH && level;
    if (on !== near) {
      near = on;
      air.postMessage({k: 'near', on: on, side: dx > 0 ? {a: 'right', b: 'left'} : {a: 'left', b: 'right'}});
    }
  }
  function other(k) { return k === 'a' ? 'b' : 'a'; }
  function keepApart(k) { // phones don't pass through each other
    var o = pos[other(k)], me = pos[k], min = W * scale + 2;
    if (Math.abs(me.y - o.y) < H * scale * 0.9 && Math.abs(me.x - o.x) < min) {
      me.x = o.x + (me.x >= o.x ? min : -min);
    }
  }
  ['a', 'b'].forEach(function (k) {
    var grip = units[k].querySelector('.grip'), start = null;
    grip.addEventListener('pointerdown', function (e) {
      start = {x: e.clientX - pos[k].x, y: e.clientY - pos[k].y};
      grip.setPointerCapture(e.pointerId); units[k].classList.add('drag');
    });
    grip.addEventListener('pointermove', function (e) {
      if (start) { pos[k] = {x: e.clientX - start.x, y: e.clientY - start.y}; keepApart(k); draw(); }
    });
    function end() { start = null; units[k].classList.remove('drag'); }
    grip.addEventListener('pointerup', end); grip.addEventListener('pointercancel', end);
    grip.addEventListener('keydown', function (e) {
      var d = {ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24]}[e.key];
      if (d) { e.preventDefault(); pos[k].x += d[0]; pos[k].y += d[1]; keepApart(k); draw(); }
    });
    units[k].querySelector('input').addEventListener('change', function (e) {
      units[k].querySelector('iframe').contentWindow.postMessage({bilyon: 'airplane', on: e.target.checked}, location.origin);
    });
  });
  document.getElementById('touch').addEventListener('click', function () {
    if (near) { home(); return; }
    var c = W * scale / 2 + 1, left = pos.a.x < pos.b.x ? 'a' : 'b';
    pos[left] = {x: -c, y: 0}; pos[other(left)] = {x: c, y: 0};
    draw(); // the message goes out when the edges meet, half a second later
  });
  // "near" is announced when the slide finishes, not when it starts
  var send = air.postMessage.bind(air);
  air.postMessage = function (m) {
    var dragging = document.querySelector('.drag');
    clearTimeout(air.t); air.t = setTimeout(function () { send(m); button(); }, dragging || !m.on ? 0 : 480);
  };
  function button() { document.getElementById('touch').textContent = near ? 'Move apart' : 'Touch phones'; }
  addEventListener('resize', home);
  home();
})();
