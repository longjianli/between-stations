#!/usr/bin/env node
/*
 * End-to-end test of the reader (Playwright + Chromium), served under a sub-path
 * (/between-stations/) exactly like a GitHub Pages project site.
 *
 *   node tests/e2e_offline.js              # run the checks
 *   node tests/e2e_offline.js --screens    # also write README screenshots to docs/screenshots/
 *
 * Phases
 *   A  online: home groups the latest edition by topic, filter chips, article view,
 *      depth + language switches, KaTeX rendered, service worker caches shell + data.
 *   C  GitHub sync against a mocked api.github.com (create file, then merge with a 409 retry).
 *   D  daily update on a scratch copy of the site: a changed articles.json is picked up by the
 *      service worker (stale-while-revalidate → DATA_UPDATED → home re-renders), a new shard
 *      version replaces the old one, and a new BUILD of sw.js offers "updated — tap to reload".
 *   E  archive paging.   F  「再来一篇」 against a mocked GitHub Actions API.
 *   G  「删除这篇」: confirm, undo, hidden everywhere, the removed map synced to feedback.json (mocked), links
 *      to a removed article, the settings list; the 「已通读正文」 line from source.read.
 *   H  an AI paper OpenReview shows as accepted: 「ICML 2025 · Oral」, 「OpenReview 页面」, the arXiv-copy note.
 *   S  screenshots (optional).
 *   B  offline (server killed + context offline): reload home and article, math + fonts,
 *      random draw skips read articles, feedback queues locally, archive, dark mode.
 */
'use strict';
const { chromium } = require('playwright');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const net = require('net');

const ROOT = path.resolve(__dirname, '..');
const SITE = path.join(ROOT, 'site');
const SHOTS = path.join(ROOT, 'docs', 'screenshots');
const WANT_SHOTS = process.argv.includes('--screens');
const MOUNT = 'between-stations';

// The checks run against the seven sample articles, not whatever real editions site/data holds:
// a scratch copy of the site gets its data/ from samples/ (scripts/build_samples.py --out).
function buildFixture() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-fixture-'));
  const site = path.join(dir, 'site');
  const realData = path.join(SITE, 'data');
  fs.cpSync(SITE, site, { recursive: true, dereference: true, preserveTimestamps: true,
    filter: (src) => src !== realData && src.indexOf(realData + path.sep) !== 0 });
  const r = spawnSync('python3', [path.join(ROOT, 'scripts', 'build_samples.py'), '--out', site], { cwd: ROOT, encoding: 'utf8' });
  if (r.status !== 0) { throw new Error('build_samples.py --out failed: ' + r.stdout + r.stderr); }
  return { dir, site, index: JSON.parse(fs.readFileSync(path.join(site, 'data', 'articles.json'), 'utf8')) };
}
const FIXTURE = buildFixture();
const SHARD = FIXTURE.index.shards[0].path;                       // data/archive/<edition date>.json
const SHARD_PAT = SHARD.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\?v=';

let passed = 0;
const failures = [];
function check(cond, msg) {
  if (cond) { passed++; console.log('  ok   ' + msg); }
  else { failures.push(msg); console.log('  FAIL ' + msg); }
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => { const p = srv.address().port; srv.close(() => resolve(p)); });
    srv.on('error', reject);
  });
}

async function startServer() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-serve-'));
  fs.symlinkSync(FIXTURE.site, path.join(dir, MOUNT));
  const port = await freePort();
  const proc = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', dir], { stdio: 'ignore' });
  const base = `http://127.0.0.1:${port}/${MOUNT}/`;
  for (let i = 0; i < 50; i++) {
    try { const r = await fetch(base); if (r.ok) break; } catch (e) { /* not yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  return { proc, base, dir };
}

function watchConsole(page, sink) {
  page.on('console', (m) => { if (m.type() === 'error') sink.push('console: ' + m.text()); });
  page.on('pageerror', (e) => sink.push('pageerror: ' + e.message));
}

async function textOf(page, sel) { return (await page.locator(sel).first().innerText()).trim(); }

// Poll an async page function until it returns something truthy. (page.waitForFunction does not
// await an async predicate: the returned Promise is truthy, so it would stop after one try.)
// Resolves to the truthy value, or to the last falsy value once the timeout has passed.
async function pollPage(page, fn, arg, timeout = 15000) {
  const end = Date.now() + timeout;
  let v;
  do {
    v = await page.evaluate(fn, arg);
    if (v) return v;
    await new Promise((r) => setTimeout(r, 100));
  } while (Date.now() < end);
  return v;
}

async function phaseA(browser, base) {
  console.log('\nA. online');
  const errors = [];
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  watchConsole(page, errors);
  await page.goto(base);
  await page.waitForSelector('.toc-item', { timeout: 15000 });

  const sections = await page.$$eval('.toc-section', (els) => els.map((e) => [e.getAttribute('data-topic'), e.querySelectorAll('.toc-item').length]));
  check(JSON.stringify(sections) === JSON.stringify([['stat', 2], ['econ', 2], ['llm', 3]]), 'home shows 7 cards grouped stat(2) → econ(2) → llm(3): ' + JSON.stringify(sections));
  check((await page.locator('.page-title').innerText()).indexOf('今日精选') !== -1, 'home heading is 今日精选');
  check(await page.locator('.note').count() === 1, 'sample-edition note is shown');
  const meta = await textOf(page, '.toc-item .toc-meta');
  check(/统计/.test(meta) && /JRSS-B/.test(meta), 'card meta has topic + venue: ' + meta.replace(/\s+/g, ' '));
  check(await page.locator('.toc-item .mode').count() === 7, 'every card shows its selection mode');
  check(await page.locator('.extra-block').count() === 0, 'no 「再来一篇」 on the sample edition');

  // service worker: controller, shell + data caches
  await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller, null, { timeout: 15000 });
  check(true, 'service worker controls the page');
  const dataCached = await pollPage(page, async (pat) => {
    const c = await caches.open('bs-data-v1');
    const keys = (await c.keys()).map((k) => k.url);
    return keys.some((u) => new RegExp(pat).test(u)) && keys.some((u) => /\/data\/articles\.json$/.test(u));
  }, SHARD_PAT);
  check(dataCached, 'articles.json and the edition shard (' + SHARD + ') are in the data cache');
  const shell = await page.evaluate(async () => {
    const names = await caches.keys();
    const s = names.find((n) => n.indexOf('bs-shell-') === 0);
    const keys = s ? (await (await caches.open(s)).keys()).map((k) => k.url) : [];
    return { name: s, count: keys.length, fonts: keys.filter((u) => /\.woff2$/.test(u)).length };
  });
  check(shell.count >= 30 && shell.fonts === 20, `shell cache ${shell.name}: ${shell.count} files incl. ${shell.fonts} KaTeX fonts`);

  // topic filter
  await page.click('.chip[data-filter="llm"]');
  const llmOnly = await page.$$eval('.toc-section', (els) => els.map((e) => e.getAttribute('data-topic')));
  check(JSON.stringify(llmOnly) === '["llm"]' && await page.locator('.toc-item').count() === 3, 'filter chip AI shows only the 3 llm cards');
  await page.click('.chip[data-filter="all"]');
  check(await page.locator('.toc-item').count() === 7, 'filter 全部 restores 7 cards');

  // article view
  const firstTitle = await textOf(page, '.toc-item .toc-title a');
  await page.click('.toc-item .toc-title a');
  await page.waitForSelector('.reader-title');
  check((await textOf(page, '.reader-title')) === firstTitle, 'article opens with the card title');
  const src = page.locator('.source-top .btn-source');
  check(await src.count() === 1 && /^https:\/\//.test(await src.getAttribute('href')) && (await src.getAttribute('target')) === '_blank', 'top "查看原始论文 ↗" button links to the real source');
  check(await page.locator('.source-bottom .btn-source').count() === 1, 'bottom source button present');
  check(/偏好精选|随机探索/.test(await textOf(page, '.source-top')), 'top source block shows the selection mode');

  // favorites: header entry, the top and bottom toggles stay in step, 我的收藏 lists the article
  check(await page.locator('.masthead a.tool-fav[href="#/favorites"]').count() === 1, 'header has a ★ link to 我的收藏');
  const favTop = page.locator('.source-top .fav-toggle');
  check(await favTop.count() === 1 && (await favTop.innerText()).indexOf('☆') === 0, 'top of the article offers ☆ 收藏');
  await favTop.click();
  check((await favTop.innerText()).indexOf('★') === 0 && (await textOf(page, '.article-nav .fav-toggle')).indexOf('★') === 0,
    'top ☆ saves the article and the bottom button follows');
  const favId = await page.getAttribute('.reader', 'data-id');
  const favq = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.favq') || '[]'));
  check(favq.length === 1 && favq[0].id === favId && favq[0].on === true && !!favq[0].title, 'the favorite is queued for sync, with its title');
  check(await page.locator('.masthead [data-action="sync"] .badge').innerText() === '1', 'sync badge counts the queued favorite');
  await page.click('.masthead a.tool-fav');
  await page.waitForSelector('.favorites .row');
  check(await page.locator('.favorites .row').count() === 1 && (await page.getAttribute('.favorites .row', 'data-id')) === favId,
    '我的收藏 lists the saved article');
  check(await page.getAttribute('.masthead a.tool-fav', 'aria-current') === 'page', 'header ★ is marked current on 我的收藏');
  await page.goBack();
  await page.waitForSelector('.reader-title');

  await page.click('.seg [data-depth="detailed"]');
  await page.waitForSelector('.prose .katex');
  const det = await page.evaluate(() => ({
    katex: document.querySelectorAll('.prose .katex').length,
    errors: document.querySelectorAll('.prose .katex-error').length,
    display: document.querySelectorAll('.prose .math-block .katex-display').length,
    raw: /\$\$|\$\\/.test(document.querySelector('.prose').innerText.replace(/[\s\S]*?/, '')),
    heads: Array.prototype.map.call(document.querySelectorAll('.prose h2'), (e) => e.textContent),
    pressed: document.querySelector('.seg [data-depth="detailed"]').getAttribute('aria-pressed')
  }));
  check(det.katex > 5 && det.errors === 0 && det.display >= 1, `detailed version renders KaTeX (${det.katex} formulas, ${det.display} display, ${det.errors} errors)`);
  check(!det.raw, 'no raw $$ / $\\ left in the rendered text');
  check(det.heads.join('|') === '一、研究设定与核心痛点|二、核心机制与关键细节|三、实证结果或关键案例|四、核心假设、边界与延伸', 'detailed zh has the four fixed headings');
  check(det.pressed === 'true', 'segmented switch marks 进阶版 as pressed');
  check(await page.evaluate(() => localStorage.getItem('bs.depth')) === 'detailed', 'depth preference persisted');

  await page.click('.masthead [data-action="lang"]');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  const en = await page.evaluate(() => ({
    title: document.querySelector('.reader-title').textContent,
    heads: Array.prototype.map.call(document.querySelectorAll('.prose h2'), (e) => e.textContent),
    seg: document.querySelector('.seg [data-depth="accessible"]').textContent,
    katex: document.querySelectorAll('.prose .katex').length,
    btn: document.querySelector('.source-top .btn-source').textContent
  }));
  check(/^[\x20-\x7E’‘“”—–]+$/.test(en.title), 'EN switch shows the English title: ' + en.title);
  check(en.heads[0] === '1. Setup and Core Question' && en.katex > 5, 'EN detailed keeps depth and renders math');
  check(en.seg === 'Accessible' && /Read Original Source/.test(en.btn), 'EN UI labels (Accessible / Read Original Source ↗)');
  await page.click('.reading-bar .mini');            // 中/EN toggle inside the reading bar
  await page.waitForFunction(() => document.documentElement.lang === 'zh-CN');
  await page.click('.seg [data-depth="accessible"]');
  check(await page.locator('.prose .katex').count() === 0 && (await page.locator('.prose h2').count()) >= 3, 'accessible version: story sections, no formulas');

  // font size
  const fs0 = await page.evaluate(() => getComputedStyle(document.querySelector('.prose')).fontSize);
  await page.click('.reading-bar .mini >> nth=2');
  const fs1 = await page.evaluate(() => getComputedStyle(document.querySelector('.prose')).fontSize);
  check(fs0 === '17px' && fs1 === '18px', `A+ enlarges body text (${fs0} → ${fs1})`);
  await page.click('.reading-bar .mini >> nth=1');

  check(errors.length === 0, 'no console errors online' + (errors.length ? ': ' + errors.join(' | ') : ''));
  return { ctx, page, errors, firstId: await page.evaluate(() => (location.hash.match(/#\/a\/(.+)$/) || [])[1]) };
}

async function phaseC(browser, base) {
  console.log('\nC. GitHub sync (mocked api.github.com)');
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);
  const calls = [];
  let fileContent = null, fileSha = null, putCount = 0, failNextPut = false;
  await ctx.route('https://api.github.com/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    calls.push(req.method() + ' ' + url.pathname + url.search + ' auth=' + (req.headers()['authorization'] || ''));
    const json = (status, obj) => route.fulfill({ status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(obj) });
    if (req.method() === 'GET' && url.pathname === '/repos/me/reader/contents/feedback.json') {
      if (!fileContent) return json(404, { message: 'Not Found' });
      return json(200, { type: 'file', encoding: 'base64', sha: fileSha, content: Buffer.from(fileContent, 'utf8').toString('base64').replace(/(.{60})/g, '$1\n') });
    }
    if (req.method() === 'GET' && url.pathname === '/repos/me/reader') return json(200, { full_name: 'me/reader' });
    if (req.method() === 'GET' && url.pathname === '/repos/me/reader/branches/main') return json(200, { name: 'main' });
    if (req.method() === 'PUT' && url.pathname === '/repos/me/reader/contents/feedback.json') {
      const body = JSON.parse(req.postData());
      if (failNextPut) { failNextPut = false; return json(409, { message: 'sha mismatch' }); }
      if (fileSha && body.sha !== fileSha) return json(409, { message: 'sha mismatch' });
      if (!fileSha && body.sha) return json(422, { message: 'sha given for new file' });
      putCount++;
      fileContent = Buffer.from(body.content, 'base64').toString('utf8');
      fileSha = 'sha' + putCount;
      return json(putCount === 1 ? 201 : 200, { content: { sha: fileSha } });
    }
    return json(404, { message: 'unexpected ' + req.method() + ' ' + url.pathname });
  });

  await page.goto(base);
  await page.waitForSelector('.toc-item');
  await page.evaluate(() => localStorage.setItem('bs.gh', JSON.stringify({ owner: 'me', repo: 'reader', branch: 'main', path: 'feedback.json', token: 'github_pat_TESTTOKEN' })));
  const ids = await page.$$eval('.toc-item', (els) => els.map((e) => e.getAttribute('data-id')));

  // first event: like + a tag + note → file is created
  await page.goto(base + '#/a/' + ids[0]);
  await page.waitForSelector('.feedback');
  await page.click('.fb-tag[data-tag="直觉很棒"]');
  await page.click('.vote[data-vote="like"]');
  await page.fill('.fb-note', '想看更多这种');
  await page.locator('.fb-note').press('Enter');
  const q1 = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.queue') || '[]'));
  check(q1.length === 1 && q1[0].vote === 'like' && q1[0].tags[0] === '直觉很棒' && q1[0].note === '想看更多这种', 'vote + tag + note queued as one event');
  check(await page.locator('.masthead [data-action="sync"] .badge').innerText() === '1', 'header badge shows 1 pending');
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /已同步 1 条/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  const f1 = JSON.parse(fileContent);
  check(f1.schema === 1 && f1.events.length === 1 && f1.events[0].article_id === ids[0], 'feedback.json created with 1 event');
  const ev = f1.events[0];
  const keys = ['id', 'article_id', 'vote', 'tags', 'note', 'ts', 'topic', 'title', 'source_title', 'source_url', 'selection_mode', 'lang', 'depth', 'client'];
  check(keys.every((k) => k in ev), 'event has every contract field');
  check(/\n$/.test(fileContent) && /^\{\n  "schema"/.test(fileContent), 'file written as pretty JSON with trailing newline');
  check(await page.evaluate(() => JSON.parse(localStorage.getItem('bs.queue') || '[]').length) === 0, 'queue cleared after sync');
  check(calls.every((c) => /auth=Bearer github_pat_TESTTOKEN$/.test(c)), 'every API call carries the Bearer token');
  check(calls.some((c) => /^GET \/repos\/me\/reader\/contents\/feedback\.json\?ref=main/.test(c)), 'contents GET uses ?ref=<branch>');

  // second event + forced 409 on the first PUT → refetch and merge
  await page.goto(base + '#/a/' + ids[4]);
  await page.waitForSelector('.feedback');
  await page.click('.vote[data-vote="dislike"]');
  await page.click('.vote[data-vote="like"]');       // replaces the unsynced dislike
  const q2 = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.queue') || '[]'));
  check(q2.length === 1 && q2[0].vote === 'like', 'a newer vote replaces the unsynced one');
  failNextPut = true;
  await page.click('.feedback .fb-status .btn');
  await page.waitForFunction(() => /已同步 1 条/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  const f2 = JSON.parse(fileContent);
  check(f2.events.length === 2 && f2.events[0].ts <= f2.events[1].ts, 'second sync merged into existing file after a 409 retry');
  check(calls.filter((c) => /^PUT/.test(c)).length === 3, 'PUT attempted 3 times in total (1 + 409 + retry)');

  // favorites go to feedback.json as a last-writer-wins map
  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item');
  await page.click('.toc-item[data-id="' + ids[2] + '"] .fav-btn');
  check(await page.locator('.masthead [data-action="sync"] .badge').innerText() === '1', 'a card ☆ queues one favorite change');
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /收藏已同步/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  const f3 = JSON.parse(fileContent);
  check(f3.favorites && f3.favorites[ids[2]] && f3.favorites[ids[2]].on === true && !!f3.favorites[ids[2]].title && f3.events.length === 2,
    'favorite written to feedback.json (favorites map) next to the 2 events');
  check(await page.evaluate(() => JSON.parse(localStorage.getItem('bs.favq') || '[]').length) === 0, 'favorite queue cleared after sync');

  // a new phone: no local favorites, nothing queued → sync restores them from feedback.json
  await page.evaluate(() => { localStorage.removeItem('bs.fav'); localStorage.removeItem('bs.favq'); });
  await page.goto(base + '#/favorites');
  await page.waitForSelector('.favorites .empty');
  const putsBefore = putCount;
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /已恢复 1 篇收藏/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  await page.waitForSelector('.favorites .row');
  check((await page.getAttribute('.favorites .row', 'data-id')) === ids[2] && putCount === putsBefore,
    'sync on a fresh device restores the favorite without writing anything');

  // removing it syncs as on:false
  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item');
  await page.click('.toc-item[data-id="' + ids[2] + '"] .fav-btn');
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /收藏已同步/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  check(JSON.parse(fileContent).favorites[ids[2]].on === false, 'removing a favorite syncs as on:false');

  // sync with nothing pending only pulls
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /已是最新/.test(document.getElementById('toast').textContent), null, { timeout: 8000 });
  check(true, 'sync with nothing pending says everything is up to date');

  // settings modal: token stored locally, never rendered in clear by default
  await page.click('.masthead [data-action="settings"]');
  await page.waitForSelector('.modal-card');
  check(await page.locator('.modal-card input[type="password"]').count() === 1, 'token field is a password input');
  await page.click('.modal-close');
  check(await page.locator('.modal').count() === 0, 'settings modal closes');

  const consoleDump = errors.join('\n');
  check(consoleDump.indexOf('TESTTOKEN') === -1, 'token never printed to the console');
  // Chromium logs every non-2xx fetch ("Failed to load resource"); the mocked 404 (file not yet
  // created) and 409 (conflict) are expected here, so only app-level errors count.
  const appErrors = errors.filter((e) => !/Failed to load resource: the server responded with a status of (404|409)/.test(e));
  check(appErrors.length === 0, 'no app errors during sync' + (appErrors.length ? ': ' + appErrors.join(' | ') : ''));
  await ctx.close();
}

async function screenshots(browser, base) {
  console.log('\nS. screenshots → docs/screenshots/');
  fs.mkdirSync(SHOTS, { recursive: true });
  const mk = async (opts, setup) => {
    const ctx = await browser.newContext(Object.assign({ deviceScaleFactor: 2, serviceWorkers: 'block' }, opts));
    await ctx.addInitScript(setup);
    return ctx;
  };
  // 1) phone, light, home
  let ctx = await mk({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, colorScheme: 'light' },
    () => { localStorage.setItem('bs.theme', 'light'); localStorage.setItem('bs.lang', 'zh'); });
  let page = await ctx.newPage();
  await page.goto(base);
  await page.waitForSelector('.toc-item');
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(SHOTS, 'home-mobile-light.png') });
  await ctx.close();

  // 2) phone, dark, detailed article with math
  ctx = await mk({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, colorScheme: 'dark' },
    () => { localStorage.setItem('bs.theme', 'dark'); localStorage.setItem('bs.depth', 'detailed'); localStorage.setItem('bs.lang', 'zh'); });
  page = await ctx.newPage();
  await page.goto(base + '#/a/sample-stat-fdr');
  await page.waitForSelector('.prose .katex');
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => {
    const h = document.querySelectorAll('.prose h2')[1];
    window.scrollTo(0, h.getBoundingClientRect().top + window.pageYOffset - 70);
  });
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(SHOTS, 'article-mobile-dark.png') });
  await ctx.close();

  // 3) desktop, light, English detailed article
  ctx = await mk({ viewport: { width: 1280, height: 860 }, colorScheme: 'light' },
    () => { localStorage.setItem('bs.theme', 'light'); localStorage.setItem('bs.depth', 'detailed'); localStorage.setItem('bs.lang', 'en'); });
  page = await ctx.newPage();
  await page.goto(base + '#/a/sample-econ-persuasion');
  await page.waitForSelector('.prose .katex');
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(SHOTS, 'article-desktop-light-en.png') });
  await ctx.close();
  for (const f of fs.readdirSync(SHOTS)) { console.log('  wrote ' + f + ' (' + fs.statSync(path.join(SHOTS, f)).size + ' B)'); }
}

async function startCopyServer() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-copy-'));
  // Keep the original mtimes: http.server's Last-Modified has 1 s granularity, so a copy and a
  // rewrite in the same second would be answered with 304 and the update would never show.
  fs.cpSync(FIXTURE.site, path.join(dir, MOUNT), { recursive: true, dereference: true, preserveTimestamps: true });
  const port = await freePort();
  const proc = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', dir], { stdio: 'ignore' });
  const base = `http://127.0.0.1:${port}/${MOUNT}/`;
  for (let i = 0; i < 50; i++) {
    try { const r = await fetch(base); if (r.ok) break; } catch (e) { /* not yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  return { proc, base, dir, site: path.join(dir, MOUNT) };
}

async function phaseD(browser) {
  console.log('\nD. daily update (scratch copy of the site)');
  const srv = await startCopyServer();
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);
  try {
    await page.goto(srv.base);
    await page.waitForSelector('.toc-item');
    await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller, null, { timeout: 15000 });
    const warmed = await pollPage(page, async (pat) => {
      const keys = (await (await caches.open('bs-data-v1')).keys()).map((k) => k.url);
      return keys.some((u) => new RegExp(pat).test(u));
    }, SHARD_PAT);
    check(warmed, 'first visit caches the current shard');

    // Publish "tomorrow's" data: new title in articles.json and a new shard version.
    const idxPath = path.join(srv.site, 'data', 'articles.json');
    const shardPath = path.join(srv.site, SHARD);
    const idx = JSON.parse(fs.readFileSync(idxPath, 'utf8'));
    const shard = JSON.parse(fs.readFileSync(shardPath, 'utf8'));
    const NEW_TITLE = '更新后的标题：数据已刷新';
    idx.articles[0].zh.title = NEW_TITLE;
    idx.catalog[0].title_zh = NEW_TITLE;
    shard.articles[0].zh.title = NEW_TITLE;
    const shardText = JSON.stringify(shard);
    const oldV = idx.shards[0].v;
    idx.shards[0].v = 'v' + Date.now().toString(16);
    idx.updated_at = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    fs.writeFileSync(shardPath, shardText);
    fs.writeFileSync(idxPath, JSON.stringify(idx));

    // Next visit: SWR serves the cached copy first, then the worker notices the change.
    await page.reload();
    await page.waitForSelector('.toc-item');
    await page.waitForFunction((t) => document.querySelector('.toc-item .toc-title').textContent === t, NEW_TITLE, { timeout: 15000 });
    check(true, 'changed articles.json reaches the home page via DATA_UPDATED (no manual refresh)');
    const shardKeys = await pollPage(page, async ([v, pat]) => {
      const keys = (await (await caches.open('bs-data-v1')).keys()).map((k) => k.url);
      const list = keys.filter((u) => new RegExp(pat).test(u));
      return list.length === 1 && list[0].indexOf('v=' + v) !== -1 ? list : null;
    }, [idx.shards[0].v, SHARD_PAT]);
    check(!!shardKeys, `new shard version cached, old one (${oldV}) pruned`);
    const shardText2 = await page.evaluate(async ([shard, v]) => {
      const r = await fetch(shard + '?v=' + v);
      return (await r.json()).articles[0].zh.title;
    }, [SHARD, idx.shards[0].v]);
    check(shardText2 === NEW_TITLE, 'shard served from cache has the new content');
    // A page still holding yesterday's index asks for the old version: it is answered, but must
    // neither be stored nor prune today's version.
    await page.evaluate(([shard, v]) => fetch(shard + '?v=' + v).then((r) => r.text()), [SHARD, oldV]);
    const afterStale = await page.evaluate(async (shard) => (await (await caches.open('bs-data-v1')).keys())
      .map((k) => k.url).filter((u) => u.indexOf(shard) !== -1), SHARD);
    check(afterStale.length === 1 && afterStale[0].indexOf('v=' + idx.shards[0].v) !== -1,
      "a stale request for yesterday's shard version does not replace today's: " + afterStale.map((u) => u.replace(/^.*\?/, '?')).join(', '));

    // New app shell: bump BUILD in sw.js → new worker installs, page offers a reload.
    const swPath = path.join(srv.site, 'sw.js');
    fs.writeFileSync(swPath, fs.readFileSync(swPath, 'utf8').replace(/const BUILD = "[^"]*";/, 'const BUILD = "e2e-next";'));
    await page.evaluate(() => navigator.serviceWorker.getRegistration().then((r) => r && r.update()));
    await page.waitForFunction(() => /已更新|Updated/.test(document.getElementById('toast').textContent), null, { timeout: 15000 });
    check(true, 'new sw.js BUILD activates and shows "已更新，轻触刷新"');
    // controllerchange fires before the new worker's activate handler runs (spec: Activate step 9
    // precedes the activate event), so wait for the cleanup rather than checking at once.
    const shellCaches = await pollPage(page, async () => {
      const shell = (await caches.keys()).filter((c) => c.indexOf('bs-shell-') === 0);
      return shell.length === 1 && shell[0] === 'bs-shell-e2e-next' ? shell : null;
    }, null, 10000);
    check(!!shellCaches, 'old shell cache deleted on activate' + (shellCaches ? ': ' + shellCaches.join(', ') : ''));
    check(errors.length === 0, 'no console errors during updates' + (errors.length ? ': ' + errors.join(' | ') : ''));
  } finally {
    await ctx.close();
    try { srv.proc.kill('SIGTERM'); } catch (e) { /* ignore */ }
    try { fs.rmSync(srv.dir, { recursive: true, force: true }); } catch (e) { /* ignore */ }
  }
}

async function phaseB(a, server) {
  console.log('\nB. offline (server stopped + context offline)');
  const { ctx, page, errors } = a;
  server.proc.kill('SIGTERM');
  await new Promise((r) => setTimeout(r, 300));
  await ctx.setOffline(true);
  errors.length = 0;

  await page.goto(server.base + '#/');
  await page.waitForSelector('.toc-item', { timeout: 10000 });
  check(await page.locator('.toc-item').count() === 7, 'offline reload: home renders all 7 cards');
  const bodyLen = await page.evaluate(() => document.body.innerText.length);
  check(bodyLen > 400, 'offline reload: no white screen (' + bodyLen + ' chars of text)');

  await page.goto(server.base + '#/a/sample-llm-collapse');
  await page.waitForSelector('.reader-title', { timeout: 10000 });
  await page.click('.seg [data-depth="detailed"]');
  await page.waitForSelector('.prose .katex', { timeout: 10000 });
  const m = await page.evaluate(async () => {
    await document.fonts.ready;
    const loaded = [];
    document.fonts.forEach((f) => { if (/KaTeX/.test(f.family) && f.status === 'loaded') loaded.push(f.family.replace(/"/g, '')); });
    return {
      katex: document.querySelectorAll('.prose .katex').length,
      errors: document.querySelectorAll('.prose .katex-error').length,
      fonts: Array.from(new Set(loaded))
    };
  });
  check(m.katex > 5 && m.errors === 0, `offline article renders math (${m.katex} formulas, ${m.errors} errors)`);
  check(m.fonts.indexOf('KaTeX_Main') !== -1 && m.fonts.indexOf('KaTeX_Math') !== -1, 'offline KaTeX fonts loaded from cache: ' + m.fonts.join(', '));

  await page.click('.masthead [data-action="lang"]');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  check(await page.locator('.prose .katex').count() > 5, 'offline language switch keeps math');
  await page.click('.masthead [data-action="lang"]');

  // random draw skips read articles
  const before = await page.evaluate(() => Object.keys(JSON.parse(localStorage.getItem('bs.read') || '{}')));
  await page.click('.masthead [data-action="random"]');
  await page.waitForFunction((prev) => {
    const m = location.hash.match(/^#\/a\/(.+)$/);
    return m && prev.indexOf(decodeURIComponent(m[1])) === -1 && document.querySelector('.reader-title');
  }, before, { timeout: 5000 });
  const drawn = await page.evaluate(() => decodeURIComponent(location.hash.slice(4)));
  check(before.indexOf(drawn) === -1, `offline random draw picks an unread article (${drawn}; ${before.length} already read)`);
  for (let i = 0; i < 8; i++) { await page.click('.masthead [data-action="random"]'); await page.waitForTimeout(120); }
  const readAll = await page.evaluate(() => Object.keys(JSON.parse(localStorage.getItem('bs.read') || '{}')).length);
  check(readAll === 7, 'repeated random draws walk through every article (' + readAll + '/7 read)');

  // feedback while offline
  await page.evaluate(() => localStorage.removeItem('bs.queue'));
  await page.goto(server.base + '#/a/sample-econ-lemons');
  await page.waitForSelector('.feedback');
  await page.click('.vote[data-vote="dislike"]');
  await page.click('.fb-tag[data-tag="太偏技术"]');
  const q = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.queue') || '[]'));
  check(q.length === 1 && q[0].vote === 'dislike' && q[0].tags.indexOf('太偏技术') !== -1, 'offline 👎 + tag stored in the local queue');
  check(await page.locator('.masthead [data-action="sync"] .badge').innerText() === '2', 'offline: sync badge shows 2 (the 👎 and the favorite from phase A)');
  await page.evaluate(() => localStorage.setItem('bs.gh', JSON.stringify({ owner: 'me', repo: 'reader', token: 'x' })));
  await page.click('.masthead [data-action="sync"]');
  await page.waitForFunction(() => /离线/.test(document.getElementById('toast').textContent), null, { timeout: 4000 });
  check(true, 'offline sync explains that feedback stays on the device');

  await page.goto(server.base + '#/archive');
  await page.waitForSelector('.row');
  check(await page.locator('.row').count() === 7, 'offline archive lists 7 rows');
  check(await page.locator('.archive .cta-row[hidden]').count() === 1, 'one edition: no "older editions" button');

  await page.goto(server.base + '#/favorites');
  await page.waitForSelector('.favorites .row');
  check(await page.locator('.favorites .row').count() === 1, 'offline: 我的收藏 lists the favorite');

  // dark mode
  await page.goto(server.base + '#/');
  await page.waitForSelector('.toc-item');
  for (let i = 0; i < 3 && (await page.evaluate(() => document.documentElement.getAttribute('data-theme'))) !== 'dark'; i++) {
    await page.click('.masthead [data-action="theme"]');
  }
  const dark = await page.evaluate(() => ({ theme: document.documentElement.getAttribute('data-theme'), bg: getComputedStyle(document.body).backgroundColor, fg: getComputedStyle(document.body).color }));
  check(dark.theme === 'dark' && dark.bg === 'rgb(25, 24, 23)' && dark.fg === 'rgb(236, 234, 228)', `dark mode colours (${dark.bg} / ${dark.fg})`);

  // 「删除这篇」 needs no network: hidden at once, queued for the next sync
  await page.goto(server.base + '#/a/sample-llm-superposition');
  await page.waitForSelector('.reader .remove-btn');
  await page.click('.reader .remove-btn');
  await page.click('.modal-confirm .confirm-ok');
  await page.waitForFunction(() => document.querySelector('.home .toc-item') && !document.querySelector('.toc-item[data-id="sample-llm-superposition"]'));
  check(await page.locator('.toc-item').count() === 6 && await page.locator('.masthead [data-action="sync"] .badge').innerText() === '3',
    'offline: 删除这篇 hides the article at once and queues the change (badge 3)');

  check(errors.filter((e) => !/net::ERR_INTERNET_DISCONNECTED|Failed to load resource/.test(e)).length === 0,
    'no console errors offline' + (errors.length ? ': ' + errors.join(' | ') : ''));
  await ctx.close();
}

// E. archive paging: 25 editions (the sample edition + 24 synthetic catalog-only ones)
async function phaseE(browser, base) {
  console.log('\nE. archive paging (25 editions)');
  const idx = JSON.parse(JSON.stringify(FIXTURE.index));
  const day0 = Date.parse(idx.editions[0].date + 'T12:00:00Z');
  for (let i = 1; i <= 24; i++) {
    const date = new Date(day0 - i * 86400000).toISOString().slice(0, 10);
    const id = 'synthetic-' + date;
    idx.editions.push({ date, ids: [id], sample: true });
    idx.catalog.push({ id, date, topic: 'stat', selection_mode: 'explore', kind: 'paper', venue_short: 'Test',
      year: 2026, title_zh: '合成往期 ' + date, title_en: 'Synthetic edition ' + date, shard: date });
  }
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  await ctx.route(/\/data\/articles\.json(\?.*)?$/, (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(idx) }));
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);

  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item');
  check(await page.locator('.home .ed-date').count() === 2, 'home lists only the 2 previous editions (rest under 全部往期)');

  await page.goto(base + '#/archive');
  await page.waitForSelector('.archive .row');
  const more = page.locator('.archive .cta-row .btn');
  check(await page.locator('.archive .ed-date').count() === 10 && await more.isVisible() && /显示更早的往期/.test(await more.innerText()),
    'archive opens with the newest 10 editions and a 显示更早的往期 button');
  await more.click();
  check(await page.locator('.archive .ed-date').count() === 20, 'the button shows 10 more editions');

  await page.click('.archive .row[data-id="' + FIXTURE.index.editions[0].ids[0] + '"]');
  await page.waitForSelector('.reader-title');
  await page.goBack();
  await page.waitForSelector('.archive .row');
  check(await page.locator('.archive .ed-date').count() === 20, 'back from an article: the editions already opened stay open');

  await more.click();
  check(await page.locator('.archive .ed-date').count() === 25 && await page.locator('.archive .cta-row[hidden]').count() === 1,
    'all 25 editions listed, the button hides at the end');
  check(await page.locator('.archive .row').count() === 7 + 24, 'every article of every edition is listed (31 rows)');
  check(errors.length === 0, 'no console errors while paging' + (errors.length ? ': ' + errors.join(' | ') : ''));
  await ctx.close();
}

// F. 「再来一篇」: dispatch the workflow, follow the run, show the article it added (GitHub API mocked)
async function phaseF(browser, base) {
  console.log('\nF. 再来一篇 (mocked GitHub Actions API)');
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);

  // the sample edition presented as a real one; after the run, one more llm article
  const idx0 = JSON.parse(JSON.stringify(FIXTURE.index));
  idx0.editions.forEach((e) => { e.sample = false; });
  idx0.catalog.forEach((c) => { delete c.sample; });
  idx0.articles.forEach((a) => { delete a.sample; });
  const base0 = idx0.articles.find((a) => a.topic === 'llm');
  const extra = JSON.parse(JSON.stringify(base0));
  extra.id = base0.id + '-extra';
  extra.zh.title = '加更测试文章';
  extra.en.title = 'Extra test article';
  extra.extra = { at: '2026-12-04T20:00:00Z', run: '9002' };
  const idx1 = JSON.parse(JSON.stringify(idx0));
  idx1.updated_at = '2026-12-04T20:05:00Z';
  idx1.editions[0].ids.push(extra.id);
  idx1.articles.push(extra);
  idx1.catalog.push(Object.assign({}, idx0.catalog.find((c) => c.id === base0.id),
    { id: extra.id, title_zh: extra.zh.title, title_en: extra.en.title, extra: extra.extra }));
  const withExtra = (idx, suffix, run, zh, en) => {
    const out = JSON.parse(JSON.stringify(idx));
    const a = JSON.parse(JSON.stringify(base0));
    Object.assign(a, { id: base0.id + suffix, extra: { at: '2026-12-04T21:00:00Z', run: run } });
    a.zh.title = zh;
    a.en.title = en;
    out.updated_at = new Date(Date.parse(idx.updated_at) + 60000).toISOString().replace(/\.\d{3}Z$/, 'Z');
    out.editions[0].ids.push(a.id);
    out.articles.push(a);
    out.catalog.push(Object.assign({}, idx0.catalog.find((c) => c.id === base0.id), { id: a.id, title_zh: zh, title_en: en, extra: a.extra }));
    return out;
  };
  let served = idx0;
  await ctx.route(/\/data\/articles\.json(\?.*)?$/, (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(served) }));

  const runs = [{ id: 9001, status: 'completed', conclusion: 'success', event: 'workflow_dispatch', html_url: 'https://github.com/me/reader/actions/runs/9001' }];
  let runsStatus = 200, dispatches = [];
  const calls = [], cancels = [], reruns = [], runGets = {}, jobsFor = {};
  await ctx.route('https://api.github.com/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    calls.push(req.method() + ' ' + url.pathname + url.search + ' auth=' + (req.headers()['authorization'] || ''));
    const hdr = { 'access-control-allow-origin': '*' };
    const json = (status, obj) => route.fulfill({ status, contentType: 'application/json', headers: hdr, body: JSON.stringify(obj) });
    if (req.method() === 'GET' && url.pathname === '/repos/me/reader/actions/workflows/daily.yml/runs') {
      if (runsStatus !== 200) return json(runsStatus, { message: 'Resource not accessible by personal access token' });
      return json(200, { total_count: runs.length, workflow_runs: runs.slice().reverse() });
    }
    if (req.method() === 'POST' && url.pathname === '/repos/me/reader/actions/workflows/daily.yml/dispatches') {
      dispatches.push(JSON.parse(req.postData()));
      return route.fulfill({ status: 204, headers: hdr, body: '' });
    }
    const m = /^\/repos\/me\/reader\/actions\/runs\/(\d+)$/.exec(url.pathname);
    if (req.method() === 'GET' && m) {
      const run = runs.find((r) => String(r.id) === m[1]);
      runGets[m[1]] = (runGets[m[1]] || 0) + 1;
      return run ? json(200, run) : json(404, { message: 'Not Found' });
    }
    const mj = /^\/repos\/me\/reader\/actions\/runs\/(\d+)\/jobs$/.exec(url.pathname);
    if (req.method() === 'GET' && mj) {
      return json(200, { total_count: 1, jobs: [{ id: 1, name: "Generate today's edition", steps: jobsFor[mj[1]] || [] }] });
    }
    const mc = /^\/repos\/me\/reader\/actions\/runs\/(\d+)\/cancel$/.exec(url.pathname);
    if (req.method() === 'POST' && mc) {
      cancels.push(Number(mc[1]));
      const run = runs.find((r) => String(r.id) === mc[1]);
      if (!run || run.status === 'completed') return json(409, { message: 'Cannot cancel a workflow run that is completed.' });
      Object.assign(run, { status: 'completed', conclusion: 'cancelled' });
      return json(202, {});
    }
    const mr = /^\/repos\/me\/reader\/actions\/runs\/(\d+)\/rerun-failed-jobs$/.exec(url.pathname);
    if (req.method() === 'POST' && mr) {      // the test moves the run to its next attempt itself
      reruns.push(Number(mr[1]));
      const run = runs.find((r) => String(r.id) === mr[1]);
      if (!run || run.status !== 'completed') return json(403, { message: 'This workflow run cannot be rerun' });
      return json(201, {});
    }
    return json(404, { message: 'unexpected ' + req.method() + ' ' + url.pathname });
  });
  const toastHas = (re) => page.waitForFunction((src) => new RegExp(src).test(document.getElementById('toast').textContent), re.source, { timeout: 8000 });

  await page.goto(base);
  await page.waitForSelector('.toc-item');
  await page.evaluate(() => localStorage.setItem('bs.gh', JSON.stringify({ owner: 'me', repo: 'reader', branch: 'main', path: 'feedback.json', token: 'github_pat_TESTTOKEN' })));
  const chips = await page.$$eval('.extra-block .extra-chips .chip', (els) => els.map((e) => e.getAttribute('data-extra') + ':' + e.textContent));
  check(JSON.stringify(chips) === '["stat:统计","econ:经济","llm:AI","classic:经典","any:随便"]' && await page.locator('.extra-block.is-top').count() === 0,
    'home ends with 「读完了？再来一篇」 and five buttons (统计 经济 AI 经典 随便): ' + chips.join(' '));

  // a token without the Actions permission: explained, nothing dispatched
  runsStatus = 403;
  await page.click('.extra-block .chip[data-extra="llm"]');
  await toastHas(/Actions 设为 Read and write/);
  check(dispatches.length === 0 && await page.evaluate(() => localStorage.getItem('bs.extra')) === null,
    'no Actions permission (403): the toast says how to add it, nothing is started');

  // dispatch → follow the run → the new article appears
  runsStatus = 200;
  await page.click('.extra-block .chip[data-extra="llm"]');
  await toastHas(/已开始生成/);
  check(dispatches.length === 1 && JSON.stringify(dispatches[0]) === '{"ref":"main","inputs":{"action":"extra","topic":"llm"}}',
    'dispatches daily.yml on main with action=extra, topic=llm');
  check(calls.every((c) => /auth=Bearer github_pat_TESTTOKEN$/.test(c)), 'every Actions API call carries the Bearer token');
  const st1 = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.extra')));
  check(st1 && st1.state === 'running' && st1.since === 9001 && st1.topic === 'llm', 'request remembered (running, newest earlier run 9001)');
  check(/正在生成一篇 AI 文章/.test(await textOf(page, '.extra-block .extra-status')) && await page.locator('.extra-block .chip').count() === 0,
    'block shows 「正在生成一篇 AI 文章」 and hides the buttons');

  runs.push({ id: 9002, status: 'in_progress', conclusion: null, event: 'workflow_dispatch', html_url: 'https://github.com/me/reader/actions/runs/9002' });
  await page.evaluate(() => window.BetweenStations.pollExtra());
  await page.waitForSelector('.extra-block a[href="https://github.com/me/reader/actions/runs/9002"]');
  check((await page.evaluate(() => JSON.parse(localStorage.getItem('bs.extra')).run)) === 9002, 'finds its run (the first id after 9001) and links 查看进度');
  check(await page.locator('.extra-block .extra-stop').count() === 1 && await page.locator('.extra-block .extra-slow').count() === 0,
    'while it runs: a 「停止生成」 button, no slowness notice in the first minutes');

  Object.assign(runs[1], { status: 'completed', conclusion: 'success' });
  served = idx1;
  await page.evaluate(() => window.BetweenStations.pollExtra());
  await toastHas(/新的一篇到了：加更测试文章/);
  await page.waitForSelector('.extra-block .row[data-id="' + extra.id + '"]');
  check(await page.locator('.toc-item').count() === 8, 'after the run: today\'s edition has 8 cards');
  check((await textOf(page, '.toc-item[data-id="' + extra.id + '"] .tag-extra')) === '加更', 'the new card is tagged 加更');
  await page.click('#toast .toast-action');
  await page.waitForSelector('.reader-title');
  check((await textOf(page, '.reader-title')) === '加更测试文章' && await page.evaluate(() => localStorage.getItem('bs.extra')) === null,
    '「去看看」 opens the new article and clears the notice');
  await page.goto(base + '#/');
  await page.waitForSelector('.extra-block .chip');
  check(/现挑现写/.test(await textOf(page, '.extra-block .extra-help')), 'back home: the block is ready for another one');

  // a failed run: reason + run log link, buttons back
  await page.click('.extra-block .chip[data-extra="any"]');
  await toastHas(/已开始生成/);
  check(dispatches.length === 2 && dispatches[1].inputs.topic === 'any', 'second request: topic any');
  check(/正在生成一篇文章/.test(await textOf(page, '.extra-block .extra-status')), 'topic any: 「正在生成一篇文章」');
  runs.push({ id: 9003, status: 'completed', conclusion: 'failure', event: 'workflow_dispatch', html_url: 'https://github.com/me/reader/actions/runs/9003',
    run_started_at: '2026-12-04T20:00:00Z', updated_at: '2026-12-04T20:03:00Z' });
  jobsFor['9003'] = [{ name: 'Run the pipeline', status: 'completed', conclusion: 'failure' },
    { name: "Stopped (usage-limit): the Claude plan's usage limit is used up for now", status: 'completed', conclusion: 'failure' },
    { name: 'Stopped (auth): Claude sign-in failed, renew CLAUDE_CODE_OAUTH_TOKEN', status: 'completed', conclusion: 'skipped' }];
  await page.evaluate(() => window.BetweenStations.pollExtra());
  await page.waitForSelector('.extra-block .extra-status.is-error');
  await page.waitForFunction(() => /额度/.test(document.querySelector('.extra-block .extra-status').textContent), null, { timeout: 8000 });
  check(/这次没生成成功：Claude 订阅的用量额度暂时用完了/.test(await textOf(page, '.extra-block .extra-status')) &&
    await page.locator('.extra-block a[href="https://github.com/me/reader/actions/runs/9003"]').count() === 1 &&
    await page.locator('.extra-block .chip').count() === 5,
    'a failed run: names the reason from its 「Stopped (usage-limit)」 step, links the run log, offers the buttons again');

  // a slow run: after 15 minutes a notice; 「停止生成」 cancels it through the API
  await page.click('.extra-block .chip[data-extra="stat"]');
  await toastHas(/已开始生成/);
  runs.push({ id: 9004, status: 'in_progress', conclusion: null, event: 'workflow_dispatch', html_url: 'https://github.com/me/reader/actions/runs/9004' });
  await page.evaluate(() => {
    const x = JSON.parse(localStorage.getItem('bs.extra'));
    x.ts = new Date(Date.now() - 20 * 60000).toISOString();
    localStorage.setItem('bs.extra', JSON.stringify(x));
    window.BetweenStations.pollExtra();
  });
  await page.waitForSelector('.extra-block .extra-slow');
  check(/已 20 分钟/.test(await textOf(page, '.extra-block .extra-status')) && /比平时慢/.test(await textOf(page, '.extra-block .extra-slow')),
    'after 20 minutes: 「已 20 分钟」 and the 「比平时慢」 notice');
  await page.click('.extra-block .extra-stop');
  await toastHas(/已停止这次生成/);
  await page.waitForSelector('.extra-block .chip');
  check(JSON.stringify(cancels) === '[9004]' && /已停止这次生成/.test(await textOf(page, '.extra-block .extra-status')) &&
    await page.locator('.extra-block .chip').count() === 5 && await page.locator('.extra-block .extra-stop').count() === 0,
    '「停止生成」 cancels run 9004 (POST …/runs/9004/cancel), says so and offers the buttons again');

  // written but not published: the deploy job failed. 「重新发布」 re-runs it and follows the run's next attempt.
  const idx2 = withExtra(idx1, '-extra5', '9005', '重新发布测试文章', 'Republish test article');
  await page.click('.extra-block .chip[data-extra="econ"]');
  await toastHas(/已开始生成/);
  const run5 = { id: 9005, status: 'completed', conclusion: 'failure', run_attempt: 1, event: 'workflow_dispatch',
    html_url: 'https://github.com/me/reader/actions/runs/9005', run_started_at: '2026-12-04T21:00:00Z', updated_at: '2026-12-04T21:04:00Z' };
  runs.push(run5);
  jobsFor['9005'] = [{ name: 'Run the pipeline', status: 'completed', conclusion: 'success' },
    { name: "Stopped (usage-limit): the Claude plan's usage limit is used up for now", status: 'completed', conclusion: 'skipped' },
    { name: 'Stopped (deploy): publishing to GitHub Pages failed, the new files are saved in the repository', status: 'completed', conclusion: 'failure' }];
  await page.evaluate(() => window.BetweenStations.pollExtra());
  await page.waitForSelector('.extra-block .extra-republish');
  const notPub = await textOf(page, '.extra-block .extra-status');
  check(/新文章已经写好、存进仓库了/.test(notPub) && !/没生成成功/.test(notPub) &&
    await page.locator('.extra-block a[href="https://github.com/me/reader/actions/runs/9005"]').count() === 1 &&
    await page.locator('.extra-block .chip').count() === 5,
    'deploy failed: says the article is written and only the site is behind (not 「没生成成功」), offers 「重新发布」');
  await page.click('.extra-block .extra-republish');
  await page.waitForFunction(() => /正在重新发布/.test(document.querySelector('.extra-block .extra-status').textContent), null, { timeout: 8000 });
  check(JSON.stringify(reruns) === '[9005]' && await page.locator('.extra-block .chip').count() === 0 &&
    await page.locator('.extra-block .extra-stop').count() === 0,
    '「重新发布」 POSTs …/runs/9005/rerun-failed-jobs and shows 「正在重新发布」');
  // GitHub has not shown the new attempt yet: the old failure must not be read again
  const gets5 = runGets['9005'] || 0;
  await page.evaluate(() => window.BetweenStations.pollExtra());
  for (let i = 0; i < 100 && (runGets['9005'] || 0) === gets5; i++) await new Promise((r) => setTimeout(r, 50));
  await new Promise((r) => setTimeout(r, 300));
  const st5 = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.extra')));
  check(st5.state === 'running' && st5.republish === true && st5.after === 1 && /正在重新发布/.test(await textOf(page, '.extra-block .extra-status')),
    'until the run shows attempt 2, it stays 「正在重新发布」 (attempt 1 still reads as failed)');
  Object.assign(run5, { status: 'completed', conclusion: 'success', run_attempt: 2, updated_at: '2026-12-04T21:06:00Z' });
  served = idx2;
  await page.evaluate(() => window.BetweenStations.pollExtra());
  await toastHas(/新的一篇到了：重新发布测试文章/);
  await page.waitForSelector('.extra-block .row[data-id="' + base0.id + '-extra5"]');
  const st5b = await page.evaluate(() => JSON.parse(localStorage.getItem('bs.extra')));
  check(st5b.state === 'done' && st5b.attempt === 2 && !('after' in st5b) && !('republish' in st5b),
    'attempt 2 deploys: the article is announced and listed');

  // a run that ended as failed, whose article a later deploy published: shown as arrived on the next open
  served = withExtra(idx2, '-extra6', '9006', '补发测试文章', 'Late test article');
  await page.evaluate(() => localStorage.setItem('bs.extra', JSON.stringify({ ts: new Date().toISOString(), topic: 'stat', since: 9005,
    run: 9006, url: 'https://github.com/me/reader/actions/runs/9006', state: 'failed', why: 'failure' })));
  await page.reload();
  await toastHas(/新的一篇到了：补发测试文章/);
  await page.waitForSelector('.extra-block .row[data-id="' + base0.id + '-extra6"]');
  check((await page.evaluate(() => JSON.parse(localStorage.getItem('bs.extra')).state)) === 'done' && !/没生成成功/.test(await textOf(page, '.extra-block')),
    'a failed run whose article showed up anyway (a later deploy) turns into 「新的一篇到了」');

  // everything read: the block moves to the top of 今日精选
  await page.evaluate((ids) => { const m = {}; ids.forEach((id) => { m[id] = Date.now(); }); localStorage.setItem('bs.read', JSON.stringify(m)); }, served.editions[0].ids);
  await page.reload();
  await page.waitForSelector('.extra-block.is-top');
  check(/今天的都读完了/.test(await textOf(page, '.extra-block.is-top .list-head')), 'all read: 「今天的都读完了，再来一篇？」 sits at the top');

  // settings: token link with the two permissions preselected
  await page.click('.masthead [data-action="settings"]');
  await page.waitForSelector('.modal-card');
  const href = await page.getAttribute('.modal-card a[href^="https://github.com/settings/personal-access-tokens/new"]', 'href');
  check(/contents=write/.test(href) && /actions=write/.test(href) && /target_name=me/.test(href), 'settings links a new-token page with Contents + Actions write preselected');
  await page.click('.modal-close');

  check(errors.join('\n').indexOf('TESTTOKEN') === -1, 'token never printed to the console');
  const appErrors = errors.filter((e) => !/Failed to load resource: the server responded with a status of (403|404)/.test(e));
  check(appErrors.length === 0, 'no app errors' + (appErrors.length ? ': ' + appErrors.join(' | ') : ''));
  await ctx.close();
}

// G. 「删除这篇」: remove an article from the reader (confirm, undo, hidden everywhere), the removed map in
//    feedback.json (GitHub API mocked: manual sync, another device's removal, the quiet auto-sync), links to a
//    removed article, the settings list; and the 「已通读正文」 line from source.read (scratch copy of the data).
async function phaseG(browser, base) {
  console.log('\nG. 删除这篇 + source.read (mocked api.github.com)');
  const idx = JSON.parse(JSON.stringify(FIXTURE.index));
  const DAY = idx.editions[0].date;
  const PAGES_ID = 'sample-econ-persuasion', CHARS_ID = 'sample-llm-collapse', ABSTRACT_ID = 'sample-stat-fdr';
  idx.articles.find((a) => a.id === PAGES_ID).source.read = { pages: 12, chars: 61234, sections: 7 };
  idx.articles.find((a) => a.id === CHARS_ID).source.read = { pages: null, chars: 45210, sections: 5, url: 'https://arxiv.org/html/2305.17493' };
  // a paper the reader asked for (run_daily --add), read from a copy on another host than its 「阅读原文」 page
  const READER_ID = 'sample-llm-superposition';
  const readerArt = idx.articles.find((a) => a.id === READER_ID);
  readerArt.selection_mode = 'reader';
  readerArt.source.read = { pages: 30, chars: 90000, sections: 12, url: 'https://arxiv.org/html/2209.10652' };
  // ... with a public review on OpenReview (source.openreview: the forum link, shown as a button)
  readerArt.source.openreview = { url: 'https://openreview.net/forum?id=DhZoJjdjzK', venue: 'ICLR 2027 Conference Submission', reviews: 0, responses: 8 };
  // a link to anywhere else is never shown as the OpenReview button
  idx.articles.find((a) => a.id === CHARS_ID).source.openreview = { url: 'https://evil.example/forum?id=x', venue: 'x' };
  idx.catalog.find((c) => c.id === READER_ID).selection_mode = 'reader';
  const X = 'sample-stat-propensity', Y = 'sample-llm-horizon', Z = 'sample-econ-lemons', OTHER_GONE = 'other-device-gone';
  const titleX = idx.articles.find((a) => a.id === X).zh.title;

  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  await ctx.route(/\/data\/articles\.json(\?.*)?$/, (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(idx) }));
  // feedback.json already holds another device's vote and an old removal of an article the data no longer has
  let fileContent = JSON.stringify({
    schema: 1,
    events: [{ id: 'fb-other-device', article_id: Y, vote: 'like', tags: [], note: '', ts: '2026-12-01T08:00:00.000Z' }],
    removed: { [OTHER_GONE]: { on: true, ts: '2026-11-02T09:00:00.000Z', title: '早就删掉的一篇', topic: 'stat', date: '2026-11-01' } }
  }, null, 2) + '\n';
  let fileSha = 'g0', putCount = 0;
  const calls = [], putMessages = [];
  await ctx.route('https://api.github.com/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    calls.push(req.method() + ' ' + url.pathname + ' auth=' + (req.headers()['authorization'] || ''));
    const json = (status, obj) => route.fulfill({ status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(obj) })
      .catch(() => { /* context closed meanwhile */ });
    if (req.method() === 'GET' && url.pathname === '/repos/me/reader/contents/feedback.json') {
      return json(200, { type: 'file', encoding: 'base64', sha: fileSha, content: Buffer.from(fileContent, 'utf8').toString('base64').replace(/(.{60})/g, '$1\n') });
    }
    if (req.method() === 'PUT' && url.pathname === '/repos/me/reader/contents/feedback.json') {
      const body = JSON.parse(req.postData());
      if (body.sha !== fileSha) return json(409, { message: 'sha mismatch' });
      putCount++;
      fileContent = Buffer.from(body.content, 'base64').toString('utf8');
      fileSha = 'g' + putCount;
      putMessages.push(body.message);
      return json(200, { content: { sha: fileSha } });
    }
    return json(404, { message: 'unexpected ' + req.method() + ' ' + url.pathname });
  });
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);
  const remote = () => JSON.parse(fileContent);
  const ls = (key, dflt) => page.evaluate(([k, d]) => JSON.parse(localStorage.getItem(k) || d), [key, dflt]);
  const homeIds = () => page.$$eval('.toc-item', (els) => els.map((e) => e.getAttribute('data-id')));
  const badge = () => page.evaluate(() => { const b = document.querySelector('.masthead [data-action="sync"] .badge'); return b.hidden ? '' : b.textContent; });
  const toastHas = (re) => page.waitForFunction((src) => new RegExp(src).test(document.getElementById('toast').textContent), re.source, { timeout: 8000 });
  const waitFor = async (fn, timeout) => {
    const end = Date.now() + timeout;
    let v;
    do { v = fn(); if (v) return v; await new Promise((r) => setTimeout(r, 100)); } while (Date.now() < end);
    return v;
  };

  // --- no token yet: everything stays on this device
  await page.goto(base);
  await page.waitForSelector('.toc-item');
  await page.click('.toc-item[data-id="' + X + '"] .fav-btn');
  await page.goto(base + '#/archive');
  await page.waitForSelector('.archive .row');
  await page.click('.archive .row[data-id="' + X + '"]');
  await page.waitForSelector('.reader-title');
  const rmBtn = page.locator('.reader .remove-line .remove-btn');
  check(await rmBtn.count() === 1 && (await rmBtn.innerText()) === '删除这篇' &&
    await page.evaluate(() => document.querySelector('.article-nav').nextElementSibling.classList.contains('remove-line')),
    'the article ends with 「删除这篇」, right under the ☆ 收藏 · 随机 · 返回 row');
  await rmBtn.click();
  await page.waitForSelector('.modal-confirm');
  const dlg = await page.evaluate(() => ({
    role: document.querySelector('.modal').getAttribute('role'),
    title: document.querySelector('.modal-confirm h2').textContent,
    what: document.querySelector('.modal-confirm .confirm-what').textContent,
    body: document.querySelector('.modal-confirm .confirm-body').textContent,
    buttons: Array.prototype.map.call(document.querySelectorAll('.modal-confirm .confirm-actions .btn'), (b) => b.textContent + (/btn-danger/.test(b.className) ? '(danger)' : ''))
  }));
  check(dlg.role === 'alertdialog' && dlg.title === '从网站上删掉这篇？' && dlg.what === titleX &&
    dlg.body === '删除后，它不会再出现在首页、往期和收藏里。同步后，下一次自动运行会把它从网站数据中彻底移除，以后也不会再选到它。' &&
    JSON.stringify(dlg.buttons) === '["删除(danger)","取消"]', 'confirm dialog: 「从网站上删掉这篇？」, the article title, the explanation, 删除 (danger) and 取消');
  await page.click('.modal-confirm .confirm-cancel');
  check(await page.locator('.modal').count() === 0 && await page.locator('.reader-title').count() === 1 && !(await ls('bs.removed', '{}'))[X],
    '取消 closes the dialog and keeps the article');

  await rmBtn.click();
  await page.click('.modal-confirm .confirm-ok');
  await page.waitForFunction(() => location.hash === '#/archive' && document.querySelector('.archive .row'));
  check(await page.locator('.archive .row[data-id="' + X + '"]').count() === 0 && /^6 篇/.test(await textOf(page, '.archive .page-sub')),
    '删除 hides it at once and goes back to 往期, where it was opened (6 篇 left)');
  check(/^已删除/.test(await textOf(page, '#toast')) && (await textOf(page, '#toast .toast-action')) === '撤销', 'toast 「已删除」 with 「撤销」');
  const rem1 = await ls('bs.removed', '{}'), q1 = await ls('bs.remq', '[]');
  check(rem1[X] && rem1[X].on === true && /^\d{4}-\d\d-\d\dT[\d:.]+Z$/.test(rem1[X].ts) && rem1[X].title === titleX && rem1[X].topic === 'stat' &&
    rem1[X].date === DAY && q1.length === 1 && q1[0].id === X && q1[0].on === true && q1[0].ts === rem1[X].ts,
    'bs.removed holds {on, ts, title, topic, date}; bs.remq queues the change');
  await page.click('#toast .toast-action');
  await page.waitForSelector('.archive .row[data-id="' + X + '"]');
  const q2 = await ls('bs.remq', '[]');
  check(/^7 篇/.test(await textOf(page, '.archive .page-sub')) && !(await ls('bs.removed', '{}'))[X] &&
    q2.length === 1 && q2[0].on === false && q2[0].ts > q1[0].ts, '「撤销」 restores it at once; the queued change turns into on:false with a newer ts');

  // remove it again, this time from 今日精选: gone from every list
  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item');
  await page.click('.toc-item[data-id="' + X + '"] .toc-title a');
  await page.waitForSelector('.reader .remove-btn');
  await page.click('.reader .remove-btn');
  await page.click('.modal-confirm .confirm-ok');
  await page.waitForFunction(() => location.hash === '#/' && document.querySelector('.home .toc-item'));
  const ids2 = await homeIds();
  check(ids2.length === 6 && ids2.indexOf(X) === -1 && /6 篇/.test(await textOf(page, '.home .page-sub')) &&
    (await textOf(page, '.toc-section[data-topic="stat"] .count')) === '1 篇', 'back on 今日精选: 6 cards, counts leave it out (统计 1 篇)');
  check(await page.locator('.home .list-block .row[data-id="' + X + '"]').count() === 0 && await page.locator('.home .list-block .empty').count() === 1,
    'the favorites block on 今日精选 leaves it out');
  await page.click('.chip[data-filter="stat"]');
  check(JSON.stringify(await homeIds()) === JSON.stringify([ABSTRACT_ID]), 'filter 统计 shows only the other stat card');
  await page.click('.chip[data-filter="all"]');
  await page.goto(base + '#/archive');
  await page.waitForSelector('.archive .row');
  check(await page.locator('.archive .row').count() === 6 && await page.locator('.archive .row[data-id="' + X + '"]').count() === 0 &&
    /^6 篇/.test(await textOf(page, '.archive .page-sub')), '往期: 6 rows, 6 篇');
  await page.goto(base + '#/favorites');
  await page.waitForSelector('.favorites .empty');
  check(await page.locator('.favorites .row').count() === 0 && !!(await ls('bs.fav', '{}'))[X], '我的收藏 leaves it out (it stays a favorite underneath)');
  const drawn = await page.evaluate(() => {
    const out = [];
    for (let i = 0; i < 25; i++) { window.BetweenStations.random(); out.push(decodeURIComponent(location.hash.replace(/^#\/a\//, ''))); }
    return out;
  });
  check(drawn.length === 25 && drawn.indexOf(X) === -1 && drawn.every((id) => ids2.indexOf(id) !== -1), 'random draws never pick it (25 draws)');
  await page.waitForSelector('.reader-title');
  check(await badge() === '2' && calls.length === 0, 'no token: the removal waits on this device, the badge counts it (favorite + removal = 2), nothing is sent');

  // --- with a token: 同步偏好 writes the removed map
  await page.evaluate(() => localStorage.setItem('bs.gh', JSON.stringify({ owner: 'me', repo: 'reader', branch: 'main', path: 'feedback.json', token: 'github_pat_TESTTOKEN' })));
  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item');
  const tsX = (await ls('bs.removed', '{}'))[X].ts;
  await page.click('.masthead [data-action="sync"]');
  await toastHas(/删除已同步/);
  const f1 = remote();
  check(putCount === 1 && JSON.stringify(f1.removed[X]) === JSON.stringify({ on: true, ts: tsX, title: titleX, topic: 'stat', date: DAY }),
    'sync writes removed[id] = {on: true, ts, title, topic, date} to feedback.json: ' + JSON.stringify(f1.removed[X]));
  check(f1.removed[OTHER_GONE] && f1.removed[OTHER_GONE].on === true && f1.events.length === 1 && f1.favorites[X].on === true && /1 removal/.test(putMessages[0]),
    "another device's removal and vote are kept, the favorite goes along (" + putMessages[0] + ')');
  check((await ls('bs.remq', '[]')).length === 0 && (await ls('bs.favq', '[]')).length === 0 && await badge() === '', 'pending changes cleared after sync');
  check(!(await ls('bs.removed', '{}'))[OTHER_GONE], 'a remote entry for an article the data no longer has is not copied here');
  check(calls.every((c) => /auth=Bearer github_pat_TESTTOKEN$/.test(c)), 'every API call carries the Bearer token');

  // --- a reload keeps it hidden; synced entries whose article left the data are pruned
  await page.evaluate((day) => {
    const m = JSON.parse(localStorage.getItem('bs.removed'));
    m['gone-old'] = { on: true, ts: '2026-11-21T10:00:00.000Z', title: '早已从数据删除', topic: 'econ', date: '2026-11-20' };
    m['gone-today'] = { on: true, ts: new Date().toISOString(), title: '数据里已经没有了', topic: 'llm', date: day };
    localStorage.setItem('bs.removed', JSON.stringify(m));
  }, DAY);
  await page.reload();
  await page.waitForSelector('.toc-item');
  const ids4 = await homeIds(), rem4 = await ls('bs.removed', '{}');
  check(ids4.length === 6 && ids4.indexOf(X) === -1, 'after a reload it stays hidden');
  check(rem4[X] && !rem4['gone-old'] && !!rem4['gone-today'],
    'synced entries whose article has left the data are pruned (one dated the latest edition stays until the data catches up)');

  // --- another device removed Y: hidden here after a sync, nothing written back
  const fy = remote();
  fy.removed[Y] = { on: true, ts: new Date().toISOString(), title: '另一台设备删的', topic: 'llm', date: DAY };
  fileContent = JSON.stringify(fy, null, 2) + '\n';
  fileSha = 'other-device';
  const putsY = putCount;
  await page.click('.masthead [data-action="sync"]');
  await toastHas(/已隐藏另一台设备删除的 1 篇/);
  await page.waitForFunction((y) => !document.querySelector('.toc-item[data-id="' + y + '"]'), Y);
  check((await homeIds()).length === 5 && putCount === putsY && (await ls('bs.removed', '{}'))[Y].on === true,
    "a removal from another device hides that article after sync (5 cards, nothing written back)");

  // --- a link to a removed article: a notice with 「恢复」, no white screen
  await page.goto(base + '#/a/' + X);
  await page.waitForSelector('.notice-removed');
  const n6 = await page.evaluate(() => ({
    h: document.querySelector('.notice-removed h2').textContent,
    what: (document.querySelector('.notice-removed .removed-what') || {}).textContent,
    restore: (document.querySelector('.notice-removed .restore-btn') || {}).textContent,
    len: document.body.innerText.length
  }));
  check(n6.h === '这篇已从网站删除' && n6.what === titleX && n6.restore === '恢复' && n6.len > 100,
    'a link to a removed article: 「这篇已从网站删除」 with 「恢复」 (' + n6.len + ' chars, no white screen)');
  await page.click('.notice-removed .restore-btn');
  await page.waitForSelector('.reader-title');
  check((await textOf(page, '.reader-title')) === titleX && !(await ls('bs.removed', '{}'))[X], '「恢复」 brings the article back');
  const back = await waitFor(() => { const r = remote().removed[X]; return r && r.on === false ? r : null; }, 8000);
  check(!!back && back.ts > tsX && putCount === putsY + 1, 'with a token the restore syncs by itself: removed[id] becomes on:false with a newer ts');
  await page.waitForFunction(() => JSON.parse(localStorage.getItem('bs.remq') || '[]').length === 0);
  await page.goto(base + '#/a/gone-today');
  await page.waitForSelector('.notice-removed');
  check(/已经从网站数据中彻底移除/.test(await textOf(page, '.notice-removed')) && await page.locator('.notice-removed .restore-btn').count() === 0,
    'a removed article the data no longer has: says it is gone from the site data, nothing to restore');

  // --- with a token, a removal syncs by itself once the 「撤销」 toast is gone, without a toast of its own
  await page.goto(base + '#/a/' + Z);
  await page.waitForSelector('.reader .remove-btn');
  await page.evaluate(() => {
    const el = document.getElementById('toast');
    window.__toasts = [];
    new MutationObserver(() => window.__toasts.push(el.hidden ? '' : el.textContent)).observe(el, { childList: true, subtree: true, attributes: true });
  });
  const putsZ = putCount;
  await page.click('.reader .remove-btn');
  await page.click('.modal-confirm .confirm-ok');
  await page.waitForSelector('.toc-item');
  check(await badge() === '1' && putCount === putsZ, 'right after the removal: pending (badge 1), nothing sent while 「撤销」 is offered');
  const zPut = await waitFor(() => (putCount > putsZ ? remote().removed[Z] : null), 15000);
  await page.waitForFunction(() => document.querySelector('.masthead [data-action="sync"] .badge').hidden);
  const toasts = await page.evaluate(() => window.__toasts);
  check(zPut && zPut.on === true && (await ls('bs.remq', '[]')).length === 0 && toasts.length > 0 && toasts.every((x) => !/同步/.test(x)),
    'then it syncs by itself (removed[id].on === true, nothing pending) without a toast of its own');

  // --- settings: 「已删除的文章（N）」 lists what the data still has, each with 「恢复」
  await page.click('.masthead [data-action="settings"]');
  await page.waitForSelector('.modal-card .set-removed');
  const s7 = await page.evaluate(() => ({
    head: document.querySelector('.set-removed h3').textContent,
    rows: Array.prototype.map.call(document.querySelectorAll('.set-removed .removed-row'), (r) =>
      [r.getAttribute('data-id'), r.querySelector('.removed-title').textContent, r.querySelector('.removed-date').textContent, r.querySelector('button').textContent])
  }));
  check(s7.head === '已删除的文章（2）' && s7.rows.length === 2 && s7.rows[0][0] === Z && s7.rows[1][0] === Y &&
    s7.rows.every((r) => r[1] && /^\d+月\d+日$/.test(r[2]) && r[3] === '恢复'),
    'settings list 「已删除的文章（2）」: title + date + 恢复, newest first (an id the data lacks is not listed): ' + JSON.stringify(s7.rows.map((r) => r[0] + ' ' + r[2])));
  await page.click('.set-removed .removed-row[data-id="' + Y + '"] button');
  check(await page.locator('.set-removed .removed-row').count() === 1 && (await textOf(page, '.set-removed h3')) === '已删除的文章（1）',
    '「恢复」 in the list takes it off the list');
  await page.click('.modal-close');
  await page.waitForSelector('.toc-item[data-id="' + Y + '"]');
  const yBack = await waitFor(() => { const r = remote().removed[Y]; return r && r.on === false ? r : null; }, 8000);
  check(!!yBack && (await homeIds()).length === 6, 'and it is back on 今日精选; the restore syncs as on:false');

  // --- source.read: how much of the source the writer read
  await page.goto(base + '#/a/' + PAGES_ID);
  await page.waitForSelector('.reader-title');
  const r8 = await page.evaluate(() => Array.prototype.map.call(document.querySelectorAll('.source .read-note'), (e) => e.closest('.source').className + ':' + e.textContent));
  check(JSON.stringify(r8) === JSON.stringify(['source source-top:已通读正文 12 页（不含参考文献和附录）', 'source source-bottom:已通读正文 12 页（不含参考文献和附录）']),
    'source.read with pages: 「已通读正文 12 页（不含参考文献和附录）」 in the source blocks');
  await page.click('.reading-bar .mini');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  check((await textOf(page, '.source-top .read-note')) === 'Read in full: 12 pages of main text (references and appendix excluded)' &&
    (await textOf(page, '.reader .remove-btn')) === 'Remove from site', 'EN: "Read in full: 12 pages of main text (references and appendix excluded)", "Remove from site"');
  await page.click('.reading-bar .mini');
  await page.waitForFunction(() => document.documentElement.lang === 'zh-CN');
  await page.goto(base + '#/a/' + CHARS_ID);
  await page.waitForSelector('.reader-title');
  check((await textOf(page, '.source-top .read-note')) === '已通读全文（约 45 千字） · 读的版本（可能和正式发表版略有不同）',
    'pages null: 「已通读全文（约 45 千字）」 (chars / 1000, rounded)');
  check(await page.getAttribute('.source-top .read-version', 'href') === 'https://arxiv.org/html/2305.17493' &&
    await page.getAttribute('.source-top .read-version', 'target') === '_blank',
    'read from another host than the DOI page: a 「读的版本」 link to that copy, noting it may differ from the published version');
  check(await page.locator('.btn-openreview').count() === 0, 'an OpenReview link that is not on openreview.net is not shown');
  await page.goto(base + '#/a/' + READER_ID);
  await page.waitForSelector('.reader-title');
  check((await textOf(page, '.source-top .read-note')) === '已通读正文 30 页（不含参考文献和附录） · 读的版本' &&
    (await textOf(page, '.source-top .mode')) === '读者指定',
    'a paper the reader asked for: 「读者指定」 badge; 「读的版本」 without the note when there is no DOI');
  check(await page.locator('.source-top .btn-openreview').count() === 1 && await page.locator('.source-bottom .btn-openreview').count() === 1 &&
    (await textOf(page, '.source-top .btn-openreview')) === 'OpenReview 审稿记录 ↗' &&
    await page.getAttribute('.source-top .btn-openreview', 'href') === 'https://openreview.net/forum?id=DhZoJjdjzK' &&
    await page.getAttribute('.source-top .btn-openreview', 'rel') === 'noopener noreferrer',
    'source.openreview: an 「OpenReview 审稿记录 ↗」 button to the forum, in both source blocks');
  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item[data-id="' + READER_ID + '"]');
  check((await textOf(page, '.toc-item[data-id="' + READER_ID + '"] .mode')) === '读者指定', 'and the same badge on its card');
  await page.goto(base + '#/a/' + ABSTRACT_ID);
  await page.waitForSelector('.reader-title');
  check(await page.locator('.read-note').count() === 0 && /本文依据摘要与元数据撰写，未读取全文/.test(await textOf(page, '.source-top')),
    'an older article without source.read keeps the abstract-only notice');

  check(errors.join('\n').indexOf('TESTTOKEN') === -1, 'token never printed to the console');
  const appErrors = errors.filter((e) => !/Failed to load resource: the server responded with a status of (404|409)/.test(e));
  check(appErrors.length === 0, 'no app errors' + (appErrors.length ? ': ' + appErrors.join(' | ') : ''));
  await ctx.close();
}

// H. AI papers OpenReview shows as accepted (source.tier, source.openreview.accepted; catalog tier): the venue and
//    its tier on the card and in the source block (the year once), 「OpenReview 页面」 when the venue published no
//    reviews, and the note that the copy read was arXiv's (scratch copy of the data).
async function phaseH(browser, base) {
  console.log('\nH. accepted AI papers: venue · tier, OpenReview page, arXiv copy');
  const idx = JSON.parse(JSON.stringify(FIXTURE.index));
  const ACC = 'sample-llm-collapse';
  const art = idx.articles.find((a) => a.id === ACC);
  art.source_url = 'https://arxiv.org/abs/2305.17493';
  Object.assign(art.source, {
    venue: 'ICML 2025', venue_short: 'ICML 2025', year: 2025, tier: 'oral', doi: null,
    read: { pages: 24, chars: 80000, sections: 9, url: 'https://arxiv.org/pdf/2305.17493' },
    openreview: { url: 'https://openreview.net/forum?id=Icml1', venue: 'ICML 2025 oral', reviews: 0, responses: 0,
      accepted: { venue: 'ICML 2025', tier: 'oral' } }
  });
  Object.assign(idx.catalog.find((c) => c.id === ACC), { venue_short: 'ICML 2025', year: 2025, tier: 'oral' });
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  await ctx.route(/\/data\/articles\.json(\?.*)?$/, (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(idx) }));
  const page = await ctx.newPage();
  const errors = [];
  watchConsole(page, errors);

  await page.goto(base + '#/');
  await page.waitForSelector('.toc-item[data-id="' + ACC + '"]');
  check((await textOf(page, '.toc-item[data-id="' + ACC + '"] .toc-venue')) === 'ICML 2025 · Oral',
    'card: 「ICML 2025 · Oral」 (the year once, then the tier)');
  await page.goto(base + '#/archive');
  await page.waitForSelector('.archive .row');
  check((await page.locator('.archive .row[data-id="' + ACC + '"] .row-venue').textContent()) === 'ICML 2025',
    'the archive row (from the catalog): ICML 2025, not arXiv');
  await page.goto(base + '#/a/' + ACC);
  await page.waitForSelector('.reader-title');
  const line = await textOf(page, '.source-top .source-venue');
  check(/^ICML 2025 · Oral/.test(line) && !/2025 · 2025|Oral · 2025/.test(line), 'source block: 「ICML 2025 · Oral」, not followed by the year again: ' + line);
  check((await textOf(page, '.source-top .btn-openreview')) === 'OpenReview 页面 ↗' &&
    await page.getAttribute('.source-top .btn-openreview', 'href') === 'https://openreview.net/forum?id=Icml1',
    'no public review: an 「OpenReview 页面 ↗」 button to the accepted paper\'s forum');
  check((await textOf(page, '.source-top .read-note')) === '已通读正文 24 页（不含参考文献和附录） · 读的是 arXiv 版（可能和正式发表版略有不同）' &&
    await page.locator('.source-top a.read-version').count() === 0,
    'read from arXiv, the page 「阅读原文」 opens: the note says the copy was arXiv\'s (no second link)');
  await page.click('.reading-bar .mini');
  await page.waitForFunction(() => document.documentElement.lang === 'en');
  check((await textOf(page, '.source-top .btn-openreview')) === 'OpenReview page ↗' &&
    /· read on arXiv \(may differ slightly from the published version\)$/.test(await textOf(page, '.source-top .read-note')),
    'EN: "OpenReview page ↗", "read on arXiv (may differ slightly from the published version)"');
  await page.click('.reading-bar .mini');
  await page.waitForFunction(() => document.documentElement.lang === 'zh-CN');

  const appErrors = errors.filter((e) => !/Failed to load resource: the server responded with a status of (404|409)/.test(e));
  check(appErrors.length === 0, 'no app errors' + (appErrors.length ? ': ' + appErrors.join(' | ') : ''));
  await ctx.close();
}

(async () => {
  const server = await startServer();
  console.log('serving ' + server.base);
  const browser = await chromium.launch();
  try {
    const a = await phaseA(browser, server.base);
    await phaseC(browser, server.base);
    await phaseD(browser);
    await phaseE(browser, server.base);
    await phaseF(browser, server.base);
    await phaseG(browser, server.base);
    await phaseH(browser, server.base);
    if (WANT_SHOTS) { await screenshots(browser, server.base); }
    await phaseB(a, server);
  } catch (e) {
    failures.push('exception: ' + (e && e.stack || e));
    console.log(e);
  } finally {
    await browser.close();
    try { server.proc.kill('SIGTERM'); } catch (e) { /* already stopped */ }
    try { fs.rmSync(server.dir, { recursive: true, force: true }); } catch (e) { /* ignore */ }
    try { fs.rmSync(FIXTURE.dir, { recursive: true, force: true }); } catch (e) { /* ignore */ }
  }
  console.log(`\n${failures.length ? 'FAILED' : 'OK'}: ${passed} passed, ${failures.length} failed`);
  if (failures.length) { failures.forEach((f) => console.log(' - ' + f)); process.exit(1); }
})();
