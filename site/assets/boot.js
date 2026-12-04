/* Between Stations — boot.js
 * Runs synchronously in <head>: applies the saved language, theme and font size before the
 * first paint, and arms a watchdog so a failed app start never leaves a blank page. ES5 only. */
(function () {
  'use strict';
  var d = document.documentElement;

  function get(k) {
    try { return window.localStorage.getItem(k); } catch (e) { return null; }
  }

  var lang = get('bs.lang') === 'en' ? 'en' : 'zh';
  d.setAttribute('lang', lang === 'en' ? 'en' : 'zh-CN');
  d.setAttribute('data-lang', lang);

  var theme = get('bs.theme');
  if (theme !== 'light' && theme !== 'dark') { theme = 'auto'; }
  d.setAttribute('data-theme', theme);

  var fs = parseInt(get('bs.font'), 10);
  if (fs >= 14 && fs <= 24) { d.style.setProperty('--fs', fs + 'px'); }

  function showBootProblem(detail) {
    if (window.__bsReady) { return; }
    var main = document.getElementById('main');
    if (!main) { return; }
    var en = lang === 'en';
    main.textContent = '';
    var box = document.createElement('div');
    box.className = 'notice';
    var h = document.createElement('h2');
    h.textContent = en ? 'The reader could not start' : '阅读器没能启动';
    var p = document.createElement('p');
    p.textContent = en
      ? 'Please reload. If this keeps happening, open the site once while online so the offline copy can update.'
      : '请刷新重试；如果反复出现，请在有网络时打开一次，让离线副本完成更新。';
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-primary';
    b.textContent = en ? 'Reload' : '刷新';
    b.addEventListener('click', function () { window.location.reload(); });
    box.appendChild(h);
    box.appendChild(p);
    if (detail) {
      var s = document.createElement('p');
      s.className = 'evidence';
      s.textContent = String(detail).slice(0, 200);
      box.appendChild(s);
    }
    box.appendChild(b);
    main.appendChild(box);
  }

  window.__bsBootProblem = showBootProblem;
  window.__bsBootTimer = setTimeout(function () { showBootProblem(''); }, 12000);
  window.addEventListener('error', function (ev) {
    if (window.__bsReady) { return; }
    // Errors from our own scripts before the app is ready: show the recovery message soon.
    var src = (ev && ev.filename) || '';
    if (src && src.indexOf(window.location.origin) !== 0) { return; }
    var msg = ev && ev.message ? ev.message : '';
    setTimeout(function () { showBootProblem(msg); }, 1500);
  });
})();
