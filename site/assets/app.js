/* Between Stations — app.js
 * Offline-first single-page reader. ES5 + Promise/fetch so it runs on old iOS Safari.
 * Data contract: see the docstring of pipeline/store.py (articles.json + one shard per edition).
 *
 * localStorage keys (all prefixed "bs."):
 *   bs.lang "zh"|"en"   bs.depth "accessible"|"detailed"   bs.theme "auto"|"light"|"dark"
 *   bs.font  body px (14–24)   bs.filter "all"|"stat"|"econ"|"llm"
 *   bs.read  {id: epochMs}     bs.fav {id: epochMs}
 *   bs.votes {id: {vote, ts, tags, note, event, synced}}   (UI state of 👍/👎 per article)
 *   bs.queue [feedback events not yet synced]
 *   bs.favq  [favorite on/off changes not yet synced]   bs.favInit "1" once older favorites were queued
 *   bs.removed {id: {on: true, ts, title, topic, date}}   (articles removed from the site on this device)
 *   bs.remq  [removal on/off changes not yet synced]
 *   bs.gh    {owner, repo, branch, path, token}   (token never leaves the device except to api.github.com)
 *   bs.lastSync ISO time of the last successful sync
 */
(function () {
  'use strict';
  if (window.__bsReady) { return; }
  window.__bsReady = true;
  if (window.__bsBootTimer) { clearTimeout(window.__bsBootTimer); }

  var TOPICS = ['stat', 'econ', 'llm'];
  var GH_API = 'https://api.github.com';
  var KEYS = {
    lang: 'bs.lang', depth: 'bs.depth', theme: 'bs.theme', font: 'bs.font', filter: 'bs.filter',
    read: 'bs.read', fav: 'bs.fav', votes: 'bs.votes', queue: 'bs.queue', gh: 'bs.gh', lastSync: 'bs.lastSync',
    favq: 'bs.favq', favInit: 'bs.favInit', extra: 'bs.extra', removed: 'bs.removed', remq: 'bs.remq'
  };
  var FONT_MIN = 14, FONT_MAX = 24, FONT_DEFAULT = 17;
  var FB_TAGS = [
    ['直觉很棒', 'Great intuition'],
    ['讲得清楚', 'Clearly explained'],
    ['很喜欢这个悖论', 'Love the paradox'],
    ['太偏技术', 'Too technical'],
    ['太浅了', 'Too shallow'],
    ['不感兴趣的领域', 'Not my field']
  ];
  var TOPIC_NAMES = {
    stat: { zh: ['统计', '统计', '统计与经典概念'], en: ['Stats', 'Statistics', 'Statistics & Classic Ideas'] },
    econ: { zh: ['经济', '经济', '经济学理论与商业金融'], en: ['Econ', 'Economics', 'Economics, Business & Finance'] },
    llm: { zh: ['AI', 'AI 前沿', 'AI 前沿与工业界工程'], en: ['AI', 'AI', 'AI Research & Engineering'] }
  };

  var I18N = {
    zh: {
      brand: '两站之间', brandSub: 'Between Stations', skip: '跳到正文', tools: '工具', filterLabel: '主题筛选',
      all: '全部', random: '随机', randomLong: '随机换一篇', sync: '同步偏好', syncShort: '同步', settings: '设置',
      themeAuto: '深浅色：跟随系统', themeLight: '深浅色：浅色', themeDark: '深浅色：深色', langSwitch: '切换语言 / Switch language',
      today: '今日精选', nArticles: '{n} 篇', sampleNote: '以下为示例文章，用来预览排版与离线功能；首次自动更新后会被每日精选替换。',
      noneInFilter: '这一天没有这个主题的文章。', prevEditions: '往期', allEditions: '全部往期 →',
      favorites: '收藏', allFavorites: '全部收藏 →', noFavorites: '还没有收藏。在文章里点 ☆ 即可收藏。',
      myFavorites: '我的收藏', olderEditions: '显示更早的往期', favSynced: '收藏已同步', favRestored: '已恢复 {n} 篇收藏',
      extraTitle: '读完了？再来一篇', extraTitleAllRead: '今天的都读完了，再来一篇？', extraAny: '随便',
      extraClassic: '经典', extraClassicIn: '经典',
      extraHelp: '现挑现写一篇，大约 10 分钟后加进今日精选。选个主题：',
      extraStarting: '正在请 GitHub 开始生成…', extraStarted: '已开始生成，大约 10 分钟。先去读别的吧，好了会提示。',
      extraRunning: '正在生成一篇{topic}文章 · 已 {m} 分钟', extraQueued: '排队中，前面还有一次运行 · 已 {m} 分钟',
      extraProgress: '查看进度 ↗', extraLoading: '已生成，正在载入…', extraReady: '新的一篇到了：',
      extraReadyToast: '新的一篇到了：{title}', extraOpen: '去看看', extraTag: '加更',
      extraFailed: '这次没生成成功', extraWhyCancelled: '（运行被取消）', extraWhyTimeout: '（等太久了）',
      extraWhyNoRun: '（GitHub 上没看到这次运行）', extraLog: '查看运行记录 ↗', extraOffline: '当前离线：有网时再来一篇',
      extraWhyUsage: '：Claude 订阅的用量额度暂时用完了，等额度重置后再试（重置时间可以在 Claude 的用量页面看到）。',
      extraWhyAuth: '：Claude 登录失效了。需要在电脑上重新运行 claude setup-token，再更新 GitHub 里的 CLAUDE_CODE_OAUTH_TOKEN。',
      extraWhyBusy: '：Claude 回应太慢或太忙，过一会儿再试。', extraWhyNoArticle: '：这次没有候选文章通过质量检查，换个主题试试。',
      extraSlow: '比平时慢（一般 6–10 分钟）。可能是 Claude 那边正忙，或订阅额度暂时用完了。可以再等等，也可以先停掉。',
      extraStop: '停止生成', extraStopping: '正在停止…', extraStopped: '已停止这次生成。', extraStopFailed: '没能停止：{msg}',
      extraNotPublished: '新文章已经写好、存进仓库了，只是发布到网站这一步碰上了 GitHub 的临时故障。可以点「重新发布」；不管它的话，网站下次更新（比如明早的日报）时也会一起发布。',
      extraRepublish: '重新发布', extraRepublishing: '正在重新发布 · 已 {m} 分钟', extraRepublishFailed: '没能重新发布：{msg}',
      extraNeedToken: '「再来一篇」要用设置里的 GitHub token（需要 Actions 权限）。',
      extraNoActions: '这个 token 还不能启动生成：在 GitHub 上编辑它，把 Permissions 里的 Actions 设为 Read and write（token 不变）；或在设置里用链接新建一个。',
      extraNoWorkflow: '找不到能「再来一篇」的工作流：请确认仓库里的 .github/workflows/daily.yml 是最新版。',
      tokenCreate: '用预选好权限的链接新建 token ↗（仓库仍要自己选）',
      archiveTitle: '往期目录', favoritesTitle: '我的收藏', emptyLibrary: '书库还是空的。等待第一次自动更新。',
      read: '已读', fav: '收藏', unfav: '取消收藏', favOn: '★ 已收藏', favOff: '☆ 收藏',
      back: '返回目录', accessible: '科普版', detailed: '进阶版', versionLabel: '阅读版本',
      fontSmaller: '缩小字号', fontLarger: '放大字号', sourceInfo: '原文信息', origTitle: '原题',
      editorNote: '主编按', modeExploit: '偏好精选', modeExplore: '随机探索',
      modeExploitHelp: '按你的阅读画像挑选', modeExploreHelp: '刻意跳出你的偏好，拓宽视野',
      modeReader: '读者指定', modeReaderHelp: '你点名要读的论文',
      readVersion: '读的版本', readVersionNote: '（可能和正式发表版略有不同）', readArxivNote: '读的是 arXiv 版（可能和正式发表版略有不同）',
      readPaper: '查看原始论文 ↗', readPost: '原文链接 ↗', related: '相关论文 ↗', openreview: 'OpenReview 审稿记录 ↗', openreviewPage: 'OpenReview 页面 ↗',
      evidenceAbstract: '本文依据摘要与元数据撰写，未读取全文。', sample: '示例', minRead: '约 {n} 分钟', etAl: ' 等',
      fbTitle: '这篇怎么样？', like: '👍 喜欢', dislike: '👎 不感兴趣', fbNotePh: '一句话反馈（可选）',
      fbChooseVote: '先选 👍 或 👎，标签和一句话会一起保存。', fbSaved: '已暂存在本机，待同步', fbSynced: '已同步到 GitHub',
      fbQueue: '本机共 {n} 条待同步', fbQueueOthers: '本机另有 {n} 条待同步', syncNow: '同步偏好', notFound: '找不到这篇文章',
      notFoundBody: '它可能已从书库移除，或离线书库还没有更新。', backHome: '回到目录', loading: '正在加载…',
      loadFailTitle: '暂时无法打开书库', offlineFirst: '首次使用需要联网打开一次，之后在地铁里也能离线阅读。',
      loadFailBody: '读取文章数据失败，请稍后重试。', retry: '重试',
      allRead: '这个主题已全部读完，从全部文章中随机抽取', allReadAll: '全部读完了！随机重温一篇',
      newArticles: '有新内容', show: '查看', updatedRefreshed: '已载入最新内容', appUpdated: '已更新，轻触刷新', reload: '刷新',
      offlineNow: '当前离线：反馈已保存在本机，出站有网后再同步',
      needSetup: '请先在设置里填写 GitHub 仓库和 Token', syncing: '正在同步…', syncOk: '已同步 {n} 条反馈',
      syncAlready: '已是最新，无需同步', err401: 'Token 无效或已过期（401）。请在设置里更新。',
      err403: '没有权限（403）：Token 需要对该仓库有 Contents 读写权限。', errRepo: '找不到仓库或分支（404），或 Token 无权访问它。请检查设置。',
      errRate: 'GitHub 接口限流，请稍后再试。', errConflict: '文件同时被修改，重试仍失败，请稍后再同步。',
      errNetwork: '网络错误，反馈仍保存在本机。', errBadJson: '仓库里的反馈文件不是合法 JSON，为避免覆盖已停止同步。',
      errNotFile: '设置的路径不是文件，请检查“文件路径”。', errGeneric: '同步失败：',
      settingsTitle: '设置', setSync: 'GitHub 同步', owner: '仓库所有者', repo: '仓库名', branch: '分支', path: '文件路径',
      token: 'Fine-grained Token', showToken: '显示', hideToken: '隐藏', clearToken: '清除',
      tokenHelp: 'Token 只保存在这台设备的浏览器里（localStorage），只会发送给 api.github.com，绝不会写进网页代码或仓库。请在 GitHub → Settings → Developer settings → Fine-grained tokens 创建：Repository access 只选这一个仓库，Permissions 开 Contents: Read and write（同步反馈和收藏）；想用「再来一篇」，再开 Actions: Read and write。',
      save: '保存', test: '测试连接', saved: '已保存', testing: '正在测试…',
      testOk: '已连接 {repo}。反馈文件{file}；写权限会在第一次同步时验证。', fileExists: '已存在', fileMissing: '尚不存在（首次同步时创建）',
      setReading: '阅读', fontSize: '正文字号', defaultDepth: '默认版本', language: '语言',
      setData: '本机数据', pendingCount: '待同步反馈', lastSync: '上次同步', never: '从未', dataUpdated: '内容更新于',
      offlineBuild: '离线版本', clearRead: '清除已读标记', clearReadConfirm: '确定清除所有已读标记吗？', readCleared: '已清除已读标记',
      close: '关闭', colophon: '两站之间 · 离线可读 · 内容更新于 {d}', colophonSample: '（当前为示例内容）',
      favAdded: '已收藏', favRemoved: '已取消收藏', unknownError: '出了点问题',
      removeBtn: '删除这篇', removeTitle: '从网站上删掉这篇？',
      removeBody: '删除后，它不会再出现在首页、往期和收藏里。同步后，下一次自动运行会把它从网站数据中彻底移除，以后也不会再选到它。',
      removeOk: '删除', cancel: '取消', removedToast: '已删除', undo: '撤销', restore: '恢复', restoredToast: '已恢复',
      removedTitle: '这篇已从网站删除', removedBody: '恢复后，它会回到首页、往期和收藏里。',
      removedGone: '它已经从网站数据中彻底移除了。', removedList: '已删除的文章（{n}）',
      remSynced: '删除已同步', remHidden: '已隐藏另一台设备删除的 {n} 篇',
      readPages: '已通读正文 {n} 页（不含参考文献和附录）', readChars: '已通读全文（约 {n} 千字）'
    },
    en: {
      brand: 'Between Stations', brandSub: '两站之间', skip: 'Skip to content', tools: 'Tools', filterLabel: 'Filter by topic',
      all: 'All', random: 'Random', randomLong: 'Random article', sync: 'Sync feedback', syncShort: 'Sync', settings: 'Settings',
      themeAuto: 'Theme: system', themeLight: 'Theme: light', themeDark: 'Theme: dark', langSwitch: 'Switch language / 切换语言',
      today: "Today's Selection", nArticles: '{n} articles', sampleNote: 'These are sample articles for previewing the layout and offline features. The first automated edition replaces them.',
      noneInFilter: 'No articles on this topic in this edition.', prevEditions: 'Previous editions', allEditions: 'All editions →',
      favorites: 'Favorites', allFavorites: 'All favorites →', noFavorites: 'No favorites yet. Tap ☆ on an article to save it.',
      myFavorites: 'My favorites', olderEditions: 'Show older editions', favSynced: 'Favorites synced', favRestored: 'Restored {n} favorites',
      extraTitle: 'Done reading? One more', extraTitleAllRead: "You've read today's edition. One more?", extraAny: 'Any',
      extraClassic: 'Classic', extraClassicIn: 'classic ',
      extraHelp: 'Picked and written on demand; it joins today\'s edition in about 10 minutes. Pick a topic:',
      extraStarting: 'Asking GitHub to start…', extraStarted: "Started. About 10 minutes; read something else, you'll get a note.",
      extraRunning: 'Writing one more {topic}article · {m} min so far', extraQueued: 'Queued behind another run · {m} min so far',
      extraProgress: 'Progress ↗', extraLoading: 'Done, loading…', extraReady: 'Your new article:',
      extraReadyToast: 'New article: {title}', extraOpen: 'Open', extraTag: 'Extra',
      extraFailed: "This one didn't work out", extraWhyCancelled: ' (the run was cancelled)', extraWhyTimeout: ' (took too long)',
      extraWhyNoRun: ' (no run showed up on GitHub)', extraLog: 'Run log ↗', extraOffline: "You're offline. Try again when you're back online.",
      extraWhyUsage: ": the Claude plan's usage limit is used up for now. Try again after it resets (Claude's usage page shows when).",
      extraWhyAuth: ': Claude sign-in failed. Run claude setup-token on a computer, then update the CLAUDE_CODE_OAUTH_TOKEN secret on GitHub.',
      extraWhyBusy: ': Claude answered too slowly or was overloaded. Try again in a while.', extraWhyNoArticle: ': no candidate passed the quality checks this time. Try another topic.',
      extraSlow: "Slower than usual (it normally takes 6–10 minutes). Claude may be busy, or the plan's usage limit may be used up for now. Wait a little longer, or stop it.",
      extraStop: 'Stop', extraStopping: 'Stopping…', extraStopped: 'Stopped.', extraStopFailed: "Couldn't stop it: {msg}",
      extraNotPublished: "The new article is written and saved, but GitHub had a hiccup putting it on the site. Tap Publish again, or leave it: the site's next update (such as tomorrow's edition) publishes it too.",
      extraRepublish: 'Publish again', extraRepublishing: 'Publishing again · {m} min so far', extraRepublishFailed: "Couldn't publish it again: {msg}",
      extraNeedToken: '“One more” uses the GitHub token from Settings (it needs the Actions permission).',
      extraNoActions: "This token can't start runs: edit it on GitHub and set Actions to Read and write (the token stays the same), or create a new one from the link in Settings.",
      extraNoWorkflow: "No workflow that can add an article: make sure .github/workflows/daily.yml in the repository is up to date.",
      tokenCreate: 'Create a token with these permissions preselected ↗ (pick the repository yourself)',
      archiveTitle: 'Archive', favoritesTitle: 'Favorites', emptyLibrary: 'The library is empty — waiting for the first automated edition.',
      read: 'Read', fav: 'Save', unfav: 'Remove from favorites', favOn: '★ Saved', favOff: '☆ Save',
      back: 'Back to contents', accessible: 'Accessible', detailed: 'Detailed', versionLabel: 'Version',
      fontSmaller: 'Smaller text', fontLarger: 'Larger text', sourceInfo: 'Source', origTitle: 'Original title',
      editorNote: "Editor's note", modeExploit: 'Picked for you', modeExplore: 'Exploration',
      modeExploitHelp: 'Chosen to match your reading profile', modeExploreHelp: 'Deliberately outside your usual taste',
      modeReader: 'Requested', modeReaderHelp: 'A paper you asked for',
      readVersion: 'version read', readVersionNote: ' (may differ slightly from the published version)', readArxivNote: 'read on arXiv (may differ slightly from the published version)',
      readPaper: 'Read Original Source ↗', readPost: 'Read Original Source ↗', related: 'Related paper ↗', openreview: 'OpenReview reviews ↗', openreviewPage: 'OpenReview page ↗',
      evidenceAbstract: 'Written from the abstract and metadata; the full text was not available.', sample: 'Sample', minRead: '{n} min read', etAl: ' et al.',
      fbTitle: 'How was this one?', like: '👍 Like', dislike: '👎 Not for me', fbNotePh: 'One-line note (optional)',
      fbChooseVote: 'Pick 👍 or 👎 first — tags and your note are saved with it.', fbSaved: 'Saved on this device — waiting to sync', fbSynced: 'Synced to GitHub',
      fbQueue: '{n} waiting to sync on this device', fbQueueOthers: '{n} more waiting to sync on this device', syncNow: 'Sync feedback', notFound: 'Article not found',
      notFoundBody: 'It may have been removed, or the offline library has not updated yet.', backHome: 'Back to contents', loading: 'Loading…',
      loadFailTitle: "Can't open the library right now", offlineFirst: 'The first visit needs a connection; after that everything works offline.',
      loadFailBody: "Couldn't load the article data. Please try again.", retry: 'Retry',
      allRead: "You've read everything in this topic — drawing from all articles", allReadAll: "You've read everything — here's one to revisit",
      newArticles: 'New articles', show: 'Show', updatedRefreshed: 'Loaded the latest articles', appUpdated: 'Updated — tap to reload', reload: 'Reload',
      offlineNow: "You're offline. Feedback stays on this device; sync when you're back online.",
      needSetup: 'Add your GitHub repository and token in Settings first', syncing: 'Syncing…', syncOk: 'Synced {n} feedback items',
      syncAlready: 'Already up to date', err401: 'Token invalid or expired (401). Update it in Settings.',
      err403: 'Permission denied (403): the token needs Contents read & write on this repository.', errRepo: 'Repository or branch not found (404), or the token cannot access it. Check Settings.',
      errRate: 'GitHub rate limit reached — try again later.', errConflict: 'The file changed at the same time; please sync again shortly.',
      errNetwork: 'Network error — your feedback is still saved here.', errBadJson: 'The feedback file in the repository is not valid JSON; sync stopped to avoid overwriting it.',
      errNotFile: 'The configured path is not a file. Check "File path".', errGeneric: 'Sync failed: ',
      settingsTitle: 'Settings', setSync: 'GitHub sync', owner: 'Owner', repo: 'Repository', branch: 'Branch', path: 'File path',
      token: 'Fine-grained token', showToken: 'Show', hideToken: 'Hide', clearToken: 'Clear',
      tokenHelp: 'The token is stored only in this browser (localStorage) and is sent only to api.github.com — never into the site code or the repository. Create it under GitHub → Settings → Developer settings → Fine-grained tokens: select only this repository and grant Contents: Read and write (feedback and favorites); for “One more”, also Actions: Read and write.',
      save: 'Save', test: 'Test connection', saved: 'Saved', testing: 'Testing…',
      testOk: 'Connected to {repo}. Feedback file {file}; write access is checked on the first sync.', fileExists: 'exists', fileMissing: 'does not exist yet (created on first sync)',
      setReading: 'Reading', fontSize: 'Text size', defaultDepth: 'Default version', language: 'Language',
      setData: 'On this device', pendingCount: 'Feedback waiting to sync', lastSync: 'Last sync', never: 'never', dataUpdated: 'Content updated',
      offlineBuild: 'Offline build', clearRead: 'Clear read marks', clearReadConfirm: 'Clear all read marks?', readCleared: 'Read marks cleared',
      close: 'Close', colophon: 'Between Stations · works offline · updated {d}', colophonSample: ' (sample content)',
      favAdded: 'Saved to favorites', favRemoved: 'Removed from favorites', unknownError: 'Something went wrong',
      removeBtn: 'Remove from site', removeTitle: 'Remove this article from the site?',
      removeBody: 'Once removed, it no longer shows on the home page, in the archive or in your favorites. After you sync, the next automatic run deletes it from the site data for good, and it will never be picked again.',
      removeOk: 'Remove', cancel: 'Cancel', removedToast: 'Removed', undo: 'Undo', restore: 'Restore', restoredToast: 'Restored',
      removedTitle: 'This article was removed from the site', removedBody: 'Restore it to bring it back to the home page, the archive and your favorites.',
      removedGone: 'It is already gone from the site data.', removedList: 'Removed articles ({n})',
      remSynced: 'Removals synced', remHidden: 'Hid {n} removed on another device',
      readPages: 'Read in full: {n} page{pl} of main text (references and appendix excluded)', readChars: 'Read in full (about {n} thousand characters)'
    }
  };

  var WD_ZH = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];
  var WD_EN = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var MON_EN = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  // ------------------------------------------------------------------ storage

  var store = (function () {
    var mem = {}, ok = false;
    try { var k = '__bs_probe'; window.localStorage.setItem(k, '1'); window.localStorage.removeItem(k); ok = true; } catch (e) { ok = false; }
    return {
      get: function (key, dflt) {
        var v = null;
        try { v = ok ? window.localStorage.getItem(key) : (mem.hasOwnProperty(key) ? mem[key] : null); } catch (e) { v = null; }
        return v == null ? dflt : v;
      },
      set: function (key, val) {
        try { if (ok) { window.localStorage.setItem(key, val); } else { mem[key] = val; } } catch (e) { mem[key] = val; }
      },
      del: function (key) { try { if (ok) { window.localStorage.removeItem(key); } } catch (e) { /* ignore */ } delete mem[key]; },
      getJSON: function (key, dflt) {
        var v = this.get(key, null);
        if (v == null) { return dflt; }
        try { var p = JSON.parse(v); return p == null ? dflt : p; } catch (e) { return dflt; }
      },
      setJSON: function (key, val) { this.set(key, JSON.stringify(val)); }
    };
  })();

  // ------------------------------------------------------------------ state

  function clampFont(n) { n = parseInt(n, 10); return n >= FONT_MIN && n <= FONT_MAX ? n : FONT_DEFAULT; }
  var S = {
    lang: store.get(KEYS.lang, 'zh') === 'en' ? 'en' : 'zh',
    depth: store.get(KEYS.depth, 'accessible') === 'detailed' ? 'detailed' : 'accessible',
    theme: (function (v) { return v === 'light' || v === 'dark' ? v : 'auto'; })(store.get(KEYS.theme, 'auto')),
    font: clampFont(store.get(KEYS.font, FONT_DEFAULT)),
    filter: (function (v) { return v === 'stat' || v === 'econ' || v === 'llm' ? v : 'all'; })(store.get(KEYS.filter, 'all')),
    index: null, raw: null, hidden: {}, byId: {}, cat: {}, shards: {}, shardLoads: {},
    route: { name: 'home' }, routeKey: null, lastList: '#/', current: null, drafts: {}, syncing: false, modal: null,
    swReg: null, warmGen: 0, build: null, archiveLimit: 0, extraBusy: false
  };
  var scrollMem = {};

  // ------------------------------------------------------------------ helpers

  function t(key, vars) {
    var s = I18N[S.lang][key];
    if (s == null) { s = I18N.zh[key]; }
    if (s == null) { s = key; }
    if (vars) { for (var k in vars) { if (vars.hasOwnProperty(k)) { s = s.split('{' + k + '}').join(String(vars[k])); } } }
    return s;
  }
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function append(el, c) {
    if (c == null || c === false) { return; }
    if (Object.prototype.toString.call(c) === '[object Array]') { for (var i = 0; i < c.length; i++) { append(el, c[i]); } return; }
    el.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
  }
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      for (var k in attrs) {
        if (!attrs.hasOwnProperty(k)) { continue; }
        var v = attrs[k];
        if (v == null || v === false) { continue; }
        if (k === 'class') { el.className = v; }
        else if (k === 'text') { el.textContent = v; }
        else if (k.slice(0, 2) === 'on' && typeof v === 'function') { el.addEventListener(k.slice(2), v); }
        else { el.setAttribute(k, v === true ? '' : String(v)); }
      }
    }
    for (var i = 2; i < arguments.length; i++) { append(el, arguments[i]); }
    return el;
  }
  function mount(node) {
    var main = $('#main');
    main.textContent = '';
    main.appendChild(node);
  }
  function idle(fn, timeout) {
    if (window.requestIdleCallback) { return window.requestIdleCallback(function () { fn(); }, { timeout: timeout || 4000 }); }
    return setTimeout(fn, 700);
  }
  function nowISO() { return new Date().toISOString(); }
  function randHex(n) {
    var out = '', c = window.crypto || window.msCrypto;
    if (c && c.getRandomValues) {
      var a = new Uint8Array(n);
      c.getRandomValues(a);
      for (var i = 0; i < a.length; i++) { out += ('0' + a[i].toString(16)).slice(-2); }
      return out;
    }
    for (var j = 0; j < n; j++) { out += ('0' + Math.floor(Math.random() * 256).toString(16)).slice(-2); }
    return out;
  }
  function safeUrl(u) { return typeof u === 'string' && /^https?:\/\/[^\s]+$/i.test(u) ? u : null; }
  function articleHref(id) { return '#/a/' + encodeURIComponent(id); }

  function parseDay(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || '');
    return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])) : null;
  }
  function fmtDateLong(s) {
    var d = parseDay(s);
    if (!d) { return s || ''; }
    if (S.lang === 'zh') { return d.getUTCFullYear() + '年' + (d.getUTCMonth() + 1) + '月' + d.getUTCDate() + '日 · ' + WD_ZH[d.getUTCDay()]; }
    return WD_EN[d.getUTCDay()] + ', ' + MON_EN[d.getUTCMonth()] + ' ' + d.getUTCDate() + ', ' + d.getUTCFullYear();
  }
  function fmtDateShort(s) {
    var d = parseDay(s);
    if (!d) { return s || ''; }
    if (S.lang === 'zh') { return (d.getUTCMonth() + 1) + '月' + d.getUTCDate() + '日'; }
    return MON_EN[d.getUTCMonth()].slice(0, 3) + ' ' + d.getUTCDate();
  }
  function fmtDateTime(iso) {
    if (!iso) { return t('never'); }
    var d = new Date(iso);
    if (isNaN(d.getTime())) { return iso; }
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function topicName(tp, level) { var n = TOPIC_NAMES[tp]; return n ? n[S.lang][level] : (tp || ''); }
  function titleOf(a) {
    if (a[S.lang] && a[S.lang].title) { return a[S.lang].title; }
    if (S.lang === 'en') { return a.title_en || a.title_zh || (a.zh && a.zh.title) || ''; }
    return a.title_zh || a.title_en || (a.en && a.en.title) || '';
  }
  function summaryOf(a) { return (a[S.lang] && a[S.lang].summary) || ''; }
  function venueShortOf(a) { var s = a.source || {}; return s.venue_short || s.venue || a.venue_short || ''; }
  function yearOf(a) { return (a.source && a.source.year) || a.year || ''; }
  // "NeurIPS 2026 · Oral": the venue, its year unless the venue already says it, and the presentation tier.
  var TIER_NAMES = { oral: 'Oral', spotlight: 'Spotlight', poster: 'Poster' };
  function tierOf(a) { var k = (a.source || {}).tier || a.tier; return TIER_NAMES.hasOwnProperty(k) ? TIER_NAMES[k] : ''; }
  function withYear(venue, year) { year = String(year || ''); return year && venue.indexOf(year) < 0 ? venue + ' ' + year : venue; }
  function venueLine(a) {
    var v = venueShortOf(a);
    if (!v) { return ''; }
    v = withYear(v, yearOf(a));
    return tierOf(a) ? v + ' · ' + tierOf(a) : v;
  }
  var MODE_KEYS = { exploit: 'modeExploit', explore: 'modeExplore', reader: 'modeReader' };
  function modeBadge(mode) {
    var k = MODE_KEYS.hasOwnProperty(mode) ? MODE_KEYS[mode] : null;
    if (!k) { return null; }
    return h('span', { class: 'mode mode-' + mode, title: t(k + 'Help') }, t(k));
  }
  function sep() { return h('span', { class: 'sep', 'aria-hidden': 'true' }, '·'); }

  // ------------------------------------------------------------------ local reading state

  function readMap() { var m = store.getJSON(KEYS.read, {}); return m && typeof m === 'object' ? m : {}; }
  function favMap() { var m = store.getJSON(KEYS.fav, {}); return m && typeof m === 'object' ? m : {}; }
  function markRead(id) { var m = readMap(); if (!m[id]) { m[id] = Date.now(); store.setJSON(KEYS.read, m); } }
  function toggleFav(id) {
    var m = favMap(), on;
    if (m[id]) { delete m[id]; on = false; } else { m[id] = Date.now(); on = true; }
    store.setJSON(KEYS.fav, m);
    queueFav(id, on);
    return on;
  }
  // Favorites travel to feedback.json as a last-writer-wins map {id: {on, ts, ...}} (see syncNow),
  // so they survive a cleared browser or a new phone.
  function getFavQueue() { var q = store.getJSON(KEYS.favq, []); return Object.prototype.toString.call(q) === '[object Array]' ? q : []; }
  function setFavQueue(q) { store.setJSON(KEYS.favq, q); updateSyncBadge(); }
  // One change of a last-writer-wins map entry (favorites, removed articles), with what the repo needs to read it.
  function entryEvent(id, on, ts) {
    var c = S.cat[id] || S.byId[id] || {};
    var title = c.title_zh || (c.zh && c.zh.title) || c.title_en || (c.en && c.en.title) || '';
    return { id: id, on: on, ts: ts || nowISO(), title: title, topic: c.topic || null, date: c.date || null };
  }
  function queueFav(id, on) {
    var q = getFavQueue().filter(function (e) { return e.id !== id; });
    q.push(entryEvent(id, on));
    setFavQueue(q);
  }
  // Favorites saved before they were synced: queue them once, so the next sync uploads them.
  function queueOldFavorites() {
    if (store.get(KEYS.favInit, null)) { return; }
    var m = favMap(), q = getFavQueue(), queued = {};
    q.forEach(function (e) { queued[e.id] = true; });
    Object.keys(m).forEach(function (id) {
      if (!queued[id]) { q.push(entryEvent(id, true, new Date(Number(m[id]) || Date.now()).toISOString())); }
    });
    store.setJSON(KEYS.favq, q);
    store.set(KEYS.favInit, '1');
  }
  // Apply the merged favorites map from feedback.json; a change still waiting to sync wins.
  function applyRemoteFavorites(favs, pending) {
    var m = favMap(), waiting = {}, restored = 0, changed = false;
    pending.forEach(function (e) { waiting[e.id] = true; });
    Object.keys(favs || {}).forEach(function (id) {
      var r = favs[id];
      if (!r || typeof r !== 'object' || waiting[id]) { return; }
      if (r.on && !m[id]) { m[id] = Date.parse(r.ts) || Date.now(); restored++; changed = true; }
      else if (!r.on && m[id]) { delete m[id]; changed = true; }
    });
    if (changed) { store.setJSON(KEYS.fav, m); }
    return restored;
  }
  // A ☆/★ toggle; every toggle for the same article on the page stays in step.
  function favToggle(id, variant) {
    var btn = h('button', { type: 'button', class: variant === 'icon' ? 'fav-btn' : 'btn fav-toggle', 'data-fav': id });
    paintFav(btn, !!favMap()[id]);
    btn.addEventListener('click', function (ev) {
      ev.stopPropagation();
      var on = toggleFav(id);
      $all('[data-fav]').forEach(function (b) { if (b.getAttribute('data-fav') === id) { paintFav(b, on); } });
      toast(on ? t('favAdded') : t('favRemoved'), { ms: 1600 });
    });
    return btn;
  }
  function paintFav(btn, on) {
    var icon = /(^|\s)fav-btn(\s|$)/.test(btn.className);
    btn.textContent = icon ? (on ? '★' : '☆') : (on ? t('favOn') : t('favOff'));
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.setAttribute('aria-label', on ? t('unfav') : t('fav'));
    btn.setAttribute('title', on ? t('unfav') : t('fav'));
  }

  // Removed articles (「删除这篇」) travel to feedback.json like favorites, as a last-writer-wins map
  // removed: {id: {on, ts, title, topic, date}} (see syncNow). Once a pipeline run sees on:true it deletes the
  // article from the site data for good, so the map can name ids that the data no longer has.
  // bs.removed holds this device's on:true entries, bs.remq the changes waiting to sync.
  function removedMap() {
    var m = store.getJSON(KEYS.removed, {});
    return m && typeof m === 'object' && Object.prototype.toString.call(m) !== '[object Array]' ? m : {};
  }
  function getRemQueue() { var q = store.getJSON(KEYS.remq, []); return Object.prototype.toString.call(q) === '[object Array]' ? q : []; }
  function setRemQueue(q) { store.setJSON(KEYS.remq, q); updateSyncBadge(); }
  function isRemoved(id) { return !!S.hidden[id]; }
  function inData(id) { return !!(S.cat[id] || S.byId[id]); }
  // An entry is worth keeping while its article is in the site data, or newer than this device's copy of it
  // (removed on another device before the data got here).
  function keepRemoved(id, date) {
    if (!S.raw || inData(id)) { return true; }
    var eds = S.raw.editions || [], latest = S.raw.latest_date || (eds[0] && eds[0].date) || '';
    return !!date && String(date) >= String(latest);
  }
  // Hide (on) or restore (off) an article on this device, and queue the change for feedback.json.
  function setRemoved(id, on) {
    var m = removedMap(), prev = m[id], q = getRemQueue(), last = prev ? Date.parse(prev.ts) || 0 : 0;
    q.forEach(function (e) { if (e.id === id) { last = Math.max(last, Date.parse(e.ts) || 0); } });
    var ev = entryEvent(id, on, new Date(Math.max(Date.now(), last + 1)).toISOString());   // newer than the last change
    if (prev && !ev.title) { ev.title = prev.title || ''; ev.topic = ev.topic || prev.topic || null; ev.date = ev.date || prev.date || null; }
    if (on) { m[id] = { on: true, ts: ev.ts, title: ev.title, topic: ev.topic, date: ev.date }; } else { delete m[id]; }
    store.setJSON(KEYS.removed, m);
    setRemQueue(q.filter(function (e) { return e.id !== id; }).concat([ev]));
    refreshVisible();
  }
  // Apply the merged removed map from feedback.json; a change still waiting to sync wins. Returns how many
  // articles it hid here, and whether anything changed.
  function applyRemoteRemoved(rems, pending) {
    var m = removedMap(), waiting = {}, hid = 0, changed = false;
    pending.forEach(function (e) { waiting[e.id] = true; });
    Object.keys(rems || {}).forEach(function (id) {
      var r = rems[id], cur = m[id];
      if (!r || typeof r !== 'object' || waiting[id]) { return; }
      if (cur && String(cur.ts || '') > String(r.ts || '')) { return; }
      if (r.on && !cur && keepRemoved(id, r.date)) {
        m[id] = { on: true, ts: String(r.ts || ''), title: r.title || '', topic: r.topic || null, date: r.date || null };
        if (inData(id)) { hid++; }
        changed = true;
      } else if (!r.on && cur) {
        delete m[id];
        changed = true;
      }
    });
    if (changed) { store.setJSON(KEYS.removed, m); refreshVisible(); }
    return { hidden: hid, changed: changed };
  }
  // Drop what this device no longer needs: synced entries whose article is gone from the site data.
  function pruneRemoved() {
    if (!S.raw) { return false; }
    var m = removedMap(), waiting = {}, changed = false;
    getRemQueue().forEach(function (e) { waiting[e.id] = true; });
    Object.keys(m).forEach(function (id) {
      var r = m[id];
      if (waiting[id]) { return; }
      if (!r || typeof r !== 'object' || !r.on || !keepRemoved(id, r.date)) { delete m[id]; changed = true; }
    });
    if (changed) { store.setJSON(KEYS.removed, m); }
    return changed;
  }
  function getQueue() { var q = store.getJSON(KEYS.queue, []); return Object.prototype.toString.call(q) === '[object Array]' ? q : []; }
  function setQueue(q) { store.setJSON(KEYS.queue, q); updateSyncBadge(); }
  function getVotes() { var v = store.getJSON(KEYS.votes, {}); return v && typeof v === 'object' ? v : {}; }
  function setVotes(v) { store.setJSON(KEYS.votes, v); }
  function ghConfig() {
    var c = store.getJSON(KEYS.gh, {}) || {};
    var guess = guessRepo();
    return {
      owner: c.owner || guess.owner || '',
      repo: c.repo || guess.repo || '',
      branch: c.branch || 'main',
      path: c.path || 'feedback.json',
      token: c.token || ''
    };
  }
  function guessRepo() {
    var host = location.hostname || '';
    var m = /^([A-Za-z0-9-]+)\.github\.io$/i.exec(host);
    if (!m) { return {}; }
    var seg = (location.pathname || '/').split('/').filter(Boolean)[0];
    return { owner: m[1], repo: seg || (m[1] + '.github.io') };
  }

  // ------------------------------------------------------------------ data

  // S.raw is articles.json as loaded; S.cat / S.byId look up every article in it by id (a removed one too, so
  // it can still be named, shown as removed and restored). S.index is what the lists iterate: S.raw without
  // the articles removed on this device (see refreshVisible).
  function setIndex(idx) {
    S.raw = idx;
    S.cat = {};
    S.byId = {};
    S.shards = {};
    S.shardLoads = {};
    var i;
    for (i = 0; i < (idx.catalog || []).length; i++) { S.cat[idx.catalog[i].id] = idx.catalog[i]; }
    for (i = 0; i < (idx.articles || []).length; i++) { S.byId[idx.articles[i].id] = idx.articles[i]; }
    for (i = 0; i < (idx.shards || []).length; i++) { S.shards[idx.shards[i].key || idx.shards[i].month] = idx.shards[i]; }
    pruneRemoved();
    refreshVisible();
  }

  // Rebuild S.index from S.raw without the removed articles: home, archive and its counts, favorites, the topic
  // filters, the random draw and 「再来一篇」 all read it. A day whose articles were all removed goes too, as it
  // will from the data once the pipeline has deleted them.
  function refreshVisible() {
    var m = removedMap(), hidden = {}, any = false;
    Object.keys(m).forEach(function (id) { if (m[id] && m[id].on) { hidden[id] = true; any = true; } });
    S.hidden = hidden;
    var raw = S.raw;
    if (!raw) { return; }
    if (!any) { S.index = raw; return; }
    var view = {}, k;
    for (k in raw) { if (raw.hasOwnProperty(k)) { view[k] = raw[k]; } }
    var keep = function (x) { return !!x && !hidden[x.id]; };
    view.catalog = (raw.catalog || []).filter(keep);
    view.articles = (raw.articles || []).filter(keep);
    view.editions = [];
    (raw.editions || []).forEach(function (e) {
      var ids = (e.ids || []).filter(function (id) { return !hidden[id]; });
      if (ids.length === (e.ids || []).length) { view.editions.push(e); return; }
      if (!ids.length) { return; }
      var c = {};
      for (var j in e) { if (e.hasOwnProperty(j)) { c[j] = e[j]; } }
      c.ids = ids;
      view.editions.push(c);
    });
    S.index = view;
  }

  function loadIndex() {
    return fetch('data/articles.json', { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { var e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
      return r.json();
    }).then(function (idx) {
      if (!idx || !idx.catalog || !idx.editions) { throw new Error('Invalid articles.json'); }
      setIndex(idx);
      return idx;
    });
  }

  function shardUrl(s) { return s.path + '?v=' + encodeURIComponent(s.v || ''); }

  function loadShard(key) {
    var s = S.shards[key];
    if (!s) { return Promise.resolve(null); }
    if (!S.shardLoads[key]) {
      S.shardLoads[key] = fetch(shardUrl(s), { credentials: 'same-origin' }).then(function (r) {
        if (!r.ok) { throw new Error('HTTP ' + r.status); }
        return r.json();
      }).then(function (data) {
        var list = (data && data.articles) || [];
        for (var i = 0; i < list.length; i++) { if (!S.byId[list[i].id]) { S.byId[list[i].id] = list[i]; } }
        return data;
      });
      S.shardLoads[key].catch(function () { delete S.shardLoads[key]; });
    }
    return S.shardLoads[key];
  }

  function getArticle(id) {
    if (S.byId[id]) { return Promise.resolve(S.byId[id]); }
    var c = S.cat[id];
    if (!c) { return Promise.resolve(null); }
    return loadShard(c.shard).then(function () { return S.byId[id] || null; });
  }

  // Fetch every shard through the service worker once, so the whole library is offline. Shards
  // already in the cache are skipped without reading them. A newer call (e.g. after DATA_UPDATED
  // brought a new index) supersedes an older pass, so shard versions from yesterday's index are
  // not requested once today's is known.
  function warmShards() {
    if (!S.index || !S.index.shards) { return; }
    if (!('serviceWorker' in navigator) || !navigator.serviceWorker.controller) { return; }
    if (navigator.onLine === false) { return; }
    var gen = ++S.warmGen;
    var list = S.index.shards.slice();
    var cached = function (url) {
      if (!window.caches || !window.caches.match) { return Promise.resolve(null); }
      return window.caches.match(new URL(url, location.href).href).catch(function () { return null; });
    };
    (function next() {
      if (gen !== S.warmGen) { return; }
      var s = list.shift();
      if (!s) { return; }
      cached(shardUrl(s)).then(function (hit) {
        if (hit) { next(); return; }
        fetch(shardUrl(s), { credentials: 'same-origin' })
          .then(function (r) { return r.ok ? r.arrayBuffer() : null; })
          .catch(function () { return null; })
          .then(function () { setTimeout(next, 120); });
      });
    })();
  }

  // ------------------------------------------------------------------ header & chrome

  function applyTheme() {
    var root = document.documentElement;
    root.setAttribute('data-theme', S.theme);
    var metas = $all('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++) {
      var light = /light/.test(metas[i].getAttribute('media') || '');
      var color = S.theme === 'dark' ? '#191817' : (S.theme === 'light' ? '#FAF9F5' : (light ? '#FAF9F5' : '#191817'));
      metas[i].setAttribute('content', color);
    }
  }
  function applyLang() {
    var root = document.documentElement;
    root.setAttribute('lang', S.lang === 'en' ? 'en' : 'zh-CN');
    root.setAttribute('data-lang', S.lang);
    document.title = S.lang === 'en' ? 'Between Stations · 两站之间' : '两站之间 · Between Stations';
  }
  function applyFont() { document.documentElement.style.setProperty('--fs', S.font + 'px'); }

  function updateHeader() {
    $all('[data-i18n]').forEach(function (el) { el.textContent = t(el.getAttribute('data-i18n')); });
    $all('[data-i18n-aria]').forEach(function (el) { el.setAttribute('aria-label', t(el.getAttribute('data-i18n-aria'))); });
    var langBtn = $('[data-action="lang"]');
    if (langBtn) {
      langBtn.setAttribute('aria-label', t('langSwitch'));
      $('.lang-zh', langBtn).className = 'lang-opt lang-zh' + (S.lang === 'zh' ? ' on' : '');
      $('.lang-en', langBtn).className = 'lang-opt lang-en' + (S.lang === 'en' ? ' on' : '');
    }
    var themeBtn = $('[data-action="theme"]');
    if (themeBtn) {
      var label = S.theme === 'dark' ? t('themeDark') : (S.theme === 'light' ? t('themeLight') : t('themeAuto'));
      themeBtn.setAttribute('aria-label', label);
      themeBtn.setAttribute('title', label);
    }
    var setBtn = $('[data-action="settings"]');
    if (setBtn) { setBtn.setAttribute('aria-label', t('settings')); setBtn.setAttribute('title', t('settings')); }
    var syncBtn = $('[data-action="sync"]');
    if (syncBtn) { syncBtn.setAttribute('aria-label', t('sync')); syncBtn.setAttribute('title', t('sync')); }
    var favLink = $('.tool-fav');
    if (favLink) { favLink.setAttribute('aria-label', t('myFavorites')); favLink.setAttribute('title', t('myFavorites')); }
    $all('.chip').forEach(function (c) {
      var f = c.getAttribute('data-filter');
      c.textContent = f === 'all' ? t('all') : topicName(f, 0);
      c.setAttribute('aria-pressed', f === S.filter ? 'true' : 'false');
    });
    updateSyncBadge();
  }

  function updateSyncBadge() {
    var n = getQueue().length + getFavQueue().length + getRemQueue().length;
    $all('[data-action="sync"] .badge').forEach(function (b) {
      b.textContent = String(n);
      if (n > 0) { b.removeAttribute('hidden'); } else { b.setAttribute('hidden', ''); }
    });
    if (S.fbRefresh) { S.fbRefresh(); }
  }

  function updateColophon() {
    var c = $('#colophon');
    if (!c || !S.index) { return; }
    var ed = S.index.editions && S.index.editions[0];
    c.textContent = '';
    c.appendChild(h('p', null, t('colophon', { d: fmtDateTime(S.index.updated_at) }) + (ed && ed.sample ? t('colophonSample') : '')));
  }

  var toastTimer = null;
  function toast(msg, opts) {
    opts = opts || {};
    var el = $('#toast');
    if (!el) { return; }
    el.textContent = '';
    el.appendChild(h('span', null, msg));
    if (opts.action && opts.onAction) {
      el.appendChild(h('button', {
        type: 'button', class: 'toast-action',
        onclick: function () { hideToast(); opts.onAction(); }
      }, opts.action));
    }
    el.removeAttribute('hidden');
    clearTimeout(toastTimer);
    var ms = opts.ms === undefined ? 3200 : opts.ms;
    if (ms > 0) { toastTimer = setTimeout(hideToast, ms); }
  }
  function hideToast() { var el = $('#toast'); if (el) { el.setAttribute('hidden', ''); } }

  // ------------------------------------------------------------------ views: lists

  function tocItem(a, rm, fm) {
    var href = articleHref(a.id), read = !!rm[a.id], fav = !!fm[a.id];
    var venue = venueShortOf(a);
    var favBtn = favToggle(a.id, 'icon');
    var meta = h('div', { class: 'toc-meta' },
      h('span', { class: 'toc-date' }, fmtDateShort(a.date)), sep(),
      h('span', { class: 'toc-topic' }, topicName(a.topic, 1)),
      venue ? [sep(), h('span', { class: 'toc-venue' }, venueLine(a))] : null,
      modeBadge(a.selection_mode),
      a.extra ? h('span', { class: 'tag-extra' }, t('extraTag')) : null,
      a.sample ? h('span', { class: 'tag-sample' }, t('sample')) : null,
      read ? h('span', { class: 'read-mark' }, '✓ ' + t('read')) : null
    );
    var lead = summaryOf(a);
    var item = h('article', { class: 'toc-item' + (read ? ' is-read' : ''), 'data-id': a.id, 'data-topic': a.topic },
      meta,
      h('h3', { class: 'toc-title' }, h('a', { href: href }, titleOf(a))),
      lead ? h('p', { class: 'toc-lead' }, lead) : null,
      favBtn
    );
    item.addEventListener('click', function (ev) {
      var tgt = ev.target;
      if (tgt && tgt.closest && tgt.closest('a,button')) { return; }
      location.hash = href;
    });
    return item;
  }

  function row(c, rm) {
    var read = !!rm[c.id];
    return h('a', { class: 'row' + (read ? ' is-read' : ''), href: articleHref(c.id), 'data-id': c.id },
      h('span', { class: 'row-topic' }, topicName(c.topic, 0)),
      h('span', { class: 'row-title' }, titleOf(c)),
      h('span', { class: 'row-venue' }, venueShortOf(c)),
      read ? h('span', { class: 'row-mark', title: t('read') }, '✓') : null
    );
  }

  function passesFilter(c) { return S.filter === 'all' || c.topic === S.filter; }

  function editionRows(ed, rm) {
    var out = [];
    for (var i = 0; i < ed.ids.length; i++) {
      var c = S.cat[ed.ids[i]];
      if (c && passesFilter(c)) { out.push(row(c, rm)); }
    }
    return out;
  }

  function viewHome() {
    var idx = S.index, ed = idx.editions && idx.editions[0];
    var wrap = h('div', { class: 'home' });
    if (!ed) {
      wrap.appendChild(h('div', { class: 'notice' }, h('h2', null, t('today')), h('p', null, t('emptyLibrary'))));
      mount(wrap);
      return;
    }
    var rm = readMap(), fm = favMap();
    var items = [];
    for (var i = 0; i < ed.ids.length; i++) {
      var a = S.byId[ed.ids[i]] || S.cat[ed.ids[i]];
      if (a) { items.push(a); }
    }
    wrap.appendChild(h('header', { class: 'page-head' },
      h('h1', { class: 'page-title' }, t('today')),
      h('p', { class: 'page-sub' }, fmtDateLong(ed.date) + ' · ' + t('nArticles', { n: items.length }))
    ));
    if (ed.sample) { wrap.appendChild(h('p', { class: 'note' }, t('sampleNote'))); }
    var allRead = items.length > 0 && items.every(function (x) { return !!rm[x.id]; });
    if (!ed.sample && allRead) { wrap.appendChild(extraBlock(true)); }

    var shown = 0;
    TOPICS.forEach(function (tp) {
      if (S.filter !== 'all' && S.filter !== tp) { return; }
      var group = items.filter(function (x) { return x.topic === tp; });
      if (!group.length) { return; }
      shown += group.length;
      wrap.appendChild(h('section', { class: 'toc-section', 'data-topic': tp, 'aria-label': topicName(tp, 2) },
        h('h2', { class: 'section-label' }, h('span', null, topicName(tp, 2)), h('span', { class: 'count' }, t('nArticles', { n: group.length }))),
        group.map(function (x) { return tocItem(x, rm, fm); })
      ));
    });
    if (!shown) { wrap.appendChild(h('p', { class: 'empty' }, t('noneInFilter'))); }

    wrap.appendChild(h('div', { class: 'cta-row' },
      h('button', { type: 'button', class: 'btn btn-primary', onclick: drawRandom }, t('randomLong'))));
    if (!ed.sample && !allRead) { wrap.appendChild(extraBlock(false)); }

    var prev = (idx.editions || []).slice(1, 3);
    if (prev.length) {
      var block = h('section', { class: 'list-block' },
        h('h2', { class: 'list-head' }, h('span', null, t('prevEditions')), h('a', { href: '#/archive' }, t('allEditions'))));
      prev.forEach(function (e) {
        var rows = editionRows(e, rm);
        if (!rows.length) { return; }
        block.appendChild(h('h3', { class: 'ed-date' }, fmtDateLong(e.date)));
        append(block, rows);
      });
      wrap.appendChild(block);
    }
    wrap.appendChild(favoritesBlock(rm, fm, 5));
    mount(wrap);
  }

  function favoriteEntries(fm) {
    var ids = Object.keys(fm).filter(function (id) { return !!S.cat[id] && !isRemoved(id); });
    ids.sort(function (x, y) { return fm[y] - fm[x]; });
    return ids.map(function (id) { return S.cat[id]; });
  }

  function favoritesBlock(rm, fm, limit) {
    var favs = favoriteEntries(fm);
    var block = h('section', { class: 'list-block' },
      h('h2', { class: 'list-head' }, h('span', null, t('favorites')),
        limit && favs.length > limit ? h('a', { href: '#/favorites' }, t('allFavorites')) : null));
    if (!favs.length) { block.appendChild(h('p', { class: 'empty' }, t('noFavorites'))); }
    append(block, (limit ? favs.slice(0, limit) : favs).map(function (c) { return row(c, rm); }));
    return block;
  }

  var ARCHIVE_PAGE = 10;  // editions per page

  function viewArchive() {
    var rm = readMap(), eds = S.index.editions || [];
    var wrap = h('div', { class: 'archive' },
      h('header', { class: 'page-head' }, h('h1', { class: 'page-title' }, t('archiveTitle')),
        h('p', { class: 'page-sub' }, t('nArticles', { n: (S.index.catalog || []).filter(passesFilter).length }))));
    var list = h('div', { class: 'archive-list' });
    var moreRow = h('div', { class: 'cta-row' });
    var more = h('button', { type: 'button', class: 'btn' }, t('olderEditions'));
    moreRow.appendChild(more);
    wrap.appendChild(list);
    wrap.appendChild(moreRow);
    var shown = 0, any = false;
    function renderUpTo(limit) {
      var end = Math.min(eds.length, limit);
      for (; shown < end; shown++) {
        var rows = editionRows(eds[shown], rm);
        if (!rows.length) { continue; }
        any = true;
        list.appendChild(h('h3', { class: 'ed-date' }, fmtDateLong(eds[shown].date)));
        append(list, rows);
      }
      if (shown >= eds.length) { moreRow.setAttribute('hidden', ''); }
    }
    more.addEventListener('click', function () {
      S.archiveLimit = shown + ARCHIVE_PAGE;
      renderUpTo(S.archiveLimit);
    });
    // Coming back from an article keeps the pages already opened (and the scroll position).
    renderUpTo(Math.max(ARCHIVE_PAGE, S.archiveLimit || 0));
    if (!any) { list.appendChild(h('p', { class: 'empty' }, t('noneInFilter'))); }
    mount(wrap);
  }

  function viewFavorites() {
    var rm = readMap(), fm = favMap();
    var wrap = h('div', { class: 'favorites' },
      h('header', { class: 'page-head' }, h('h1', { class: 'page-title' }, t('favoritesTitle'))));
    var favs = favoriteEntries(fm);
    if (!favs.length) { wrap.appendChild(h('p', { class: 'empty' }, t('noFavorites'))); }
    append(wrap, favs.map(function (c) { return row(c, rm); }));
    mount(wrap);
  }

  // ------------------------------------------------------------------ views: article

  function bodyText(a) {
    var L = S.lang, O = L === 'zh' ? 'en' : 'zh', D = S.depth, E = D === 'accessible' ? 'detailed' : 'accessible';
    return (a[L] && a[L][D]) || (a[L] && a[L][E]) || (a[O] && a[O][D]) || (a[O] && a[O][E]) || '';
  }

  function readingMinutes(a) {
    var txt = window.BSMarkdown ? window.BSMarkdown.plainText(bodyText(a)) : bodyText(a);
    if (S.lang === 'zh') {
      var cjk = (txt.match(/[㐀-鿿]/g) || []).length;
      var words = (txt.match(/[A-Za-z0-9]+/g) || []).length;
      return Math.max(1, Math.round((cjk + words * 1.5) / 420));
    }
    return Math.max(1, Math.round((txt.match(/[A-Za-z0-9’']+/g) || []).length / 230));
  }

  function renderProse(container, a) {
    container.textContent = '';
    container.setAttribute('lang', S.lang === 'en' ? 'en' : 'zh-CN');
    var src = bodyText(a);
    if (window.BSMarkdown) {
      window.BSMarkdown.render(src, container, { katex: window.katex || null });
    } else {
      container.appendChild(h('p', null, src));
    }
  }

  function fmtAuthors(list) {
    if (!list || !list.length) { return ''; }
    if (list.length > 4) { return list.slice(0, 4).join(', ') + t('etAl'); }
    return list.join(', ');
  }

  function sourceBlock(a, where) {
    var s = a.source || {};
    var box = h('section', { class: 'source source-' + where, 'aria-label': t('sourceInfo') });
    if (where === 'bottom') { box.appendChild(h('h2', { class: 'source-head' }, t('sourceInfo'))); }
    var when = '';
    if (s.kind === 'post' && /^\d{4}-\d{2}-\d{2}$/.test(s.published || '') && !/-01-01$/.test(s.published)) { when = s.published; }
    else if (s.year) { when = String(s.year); }
    var venue = s.venue || s.venue_short || '';
    box.appendChild(h('p', { class: 'source-venue' },
      h('span', { class: 'venue' }, venue),
      tierOf(a) ? h('span', { class: 'tier' }, ' · ' + tierOf(a)) : null,
      when && venue.indexOf(when) < 0 ? ' · ' + when : '',
      modeBadge(a.selection_mode)));
    if (s.authors && s.authors.length) { box.appendChild(h('p', { class: 'source-authors' }, fmtAuthors(s.authors))); }
    if (s.institutions && s.institutions.length) { box.appendChild(h('p', { class: 'source-inst' }, s.institutions.slice(0, 4).join(' · '))); }
    if (s.title) { box.appendChild(h('p', { class: 'source-title' }, h('span', { class: 'label' }, t('origTitle')), s.title)); }
    if (where === 'top') {
      var reason = S.lang === 'en' ? (a.editor_reason_en || a.editor_reason) : (a.editor_reason || a.editor_reason_en);
      if (reason) { box.appendChild(h('p', { class: 'editor-note' }, h('span', { class: 'label' }, t('editorNote')), reason)); }
    } else {
      var ids = [];
      if (s.doi) { ids.push('DOI ' + s.doi); }
      if (s.arxiv_id) { ids.push('arXiv ' + s.arxiv_id); }
      if (ids.length) { box.appendChild(h('p', { class: 'evidence' }, ids.join(' · '))); }
    }
    var url = safeUrl(a.source_url), rel = safeUrl(s.related_url);
    var actions = h('p', { class: 'source-actions' });
    if (url) {
      actions.appendChild(h('a', {
        class: 'btn btn-source', href: url, target: '_blank', rel: 'noopener noreferrer'
      }, s.kind === 'post' ? t('readPost') : t('readPaper')));
    }
    if (rel && rel !== url) {
      actions.appendChild(h('a', {
        class: 'btn', href: rel, target: '_blank', rel: 'noopener noreferrer', title: s.related_title || ''
      }, t('related')));
    }
    // AI papers' OpenReview forum (source.openreview = {url, venue, reviews, responses, decision?, accepted?}): the
    // public review when there is one, else the page of the venue that accepted the paper (when it published none).
    var rec = s.openreview && typeof s.openreview === 'object' ? s.openreview : null;
    var review = rec ? safeUrl(rec.url) : null;
    if (review && /^https:\/\/openreview\.net\//i.test(review)) {
      actions.appendChild(h('a', {
        class: 'btn btn-openreview', href: review, target: '_blank', rel: 'noopener noreferrer', title: rec.venue || ''
      }, Number(rec.reviews) > 0 || Number(rec.responses) > 0 ? t('openreview') : t('openreviewPage')));
    }
    if (where === 'top') { actions.appendChild(favToggle(a.id, 'text')); }
    if (actions.firstChild) { box.appendChild(actions); }
    var read = readNote(s.read);
    if (a.evidence === 'abstract') { box.appendChild(h('p', { class: 'evidence' }, t('evidenceAbstract'))); }
    else if (read) { box.appendChild(h('p', { class: 'evidence read-note' }, read, versionRead(a))); }
    return box;
  }

  // The copy that was read (source.read.url), when it is not the page 「阅读原文」 opens: an arXiv version, an
  // author's PDF of a paywalled paper... With a DOI that copy may not be the published version, so it says so.
  function hostOf(u) { var m = /^https?:\/\/([^\/?#]+)/i.exec(u || ''); return m ? m[1].toLowerCase().replace(/^www\./, '') : ''; }
  // A paper OpenReview shows as accepted, read from its arXiv copy, says so as well.
  function versionRead(a) {
    var s = a.source || {}, r = s.read || {}, u = safeUrl(r.url);
    var accepted = !!(s.openreview && s.openreview.accepted && s.openreview.accepted.venue);
    if (!u) { return null; }
    if (hostOf(u) === hostOf(a.source_url)) {
      return accepted && /(^|\.)arxiv\.org$/.test(hostOf(u)) ? [' · ', h('span', { class: 'read-version' }, t('readArxivNote'))] : null;
    }
    return [' · ', h('a', { class: 'read-version', href: u, target: '_blank', rel: 'noopener noreferrer' }, t('readVersion')),
      s.doi || accepted ? t('readVersionNote') : ''];
  }

  // How much of the source the writer read: source.read = {pages: int|null, chars, sections}, on articles
  // written since the full-text reader (older ones have none and show what they always did).
  function readNote(r) {
    if (!r || typeof r !== 'object') { return ''; }
    var pages = r.pages == null ? NaN : Number(r.pages), chars = Number(r.chars);
    if (isFinite(pages) && pages >= 1) { pages = Math.round(pages); return t('readPages', { n: pages, pl: pages === 1 ? '' : 's' }); }
    if (isFinite(chars) && chars > 0) { return t('readChars', { n: Math.max(1, Math.round(chars / 1000)) }); }
    return '';
  }

  function readingBar(a) {
    var seg = h('div', { class: 'seg', role: 'group', 'aria-label': t('versionLabel') },
      ['accessible', 'detailed'].map(function (d) {
        return h('button', {
          type: 'button', 'data-depth': d, 'aria-pressed': S.depth === d ? 'true' : 'false',
          onclick: function () { setDepth(d); }
        }, t(d));
      }));
    return h('div', { class: 'reading-bar' },
      h('div', { class: 'rb-left' },
        h('a', { class: 'rb-back', href: '#/', 'aria-label': t('back'), title: t('back') }, '←'),
        seg),
      h('div', { class: 'rb-right' },
        h('button', { type: 'button', class: 'mini', 'aria-label': t('langSwitch'), onclick: toggleLang }, S.lang === 'zh' ? 'EN' : '中'),
        h('button', { type: 'button', class: 'mini', 'aria-label': t('fontSmaller'), title: t('fontSmaller'), onclick: function () { setFont(S.font - 1); } }, 'A−'),
        h('button', { type: 'button', class: 'mini', 'aria-label': t('fontLarger'), title: t('fontLarger'), onclick: function () { setFont(S.font + 1); } }, 'A+'))
    );
  }

  // feedback ---------------------------------------------------------

  function pendingEventFor(id) {
    var q = getQueue();
    for (var i = q.length - 1; i >= 0; i--) { if (q[i].article_id === id) { return q[i]; } }
    return null;
  }

  function draftFor(a) {
    if (!S.drafts[a.id]) {
      var p = pendingEventFor(a.id), v = getVotes()[a.id];
      var src = p || v || {};
      S.drafts[a.id] = { tags: (src.tags || []).slice(), note: src.note || '' };
    }
    return S.drafts[a.id];
  }

  function makeEvent(a, vote, draft) {
    return {
      id: 'fb-' + Date.now().toString(36) + '-' + randHex(6),
      article_id: a.id,
      vote: vote,
      tags: draft.tags.slice(),
      note: (draft.note || '').slice(0, 120),
      ts: nowISO(),
      topic: a.topic,
      title: (a.zh && a.zh.title) || (a.en && a.en.title) || '',
      source_title: (a.source && a.source.title) || '',
      source_url: a.source_url || '',
      selection_mode: a.selection_mode || null,
      lang: S.lang,
      depth: S.depth,
      client: 'web'
    };
  }

  // Record (or replace the unsynced) feedback event for this article.
  function recordFeedback(a, vote) {
    var draft = draftFor(a);
    var ev = makeEvent(a, vote, draft);
    var q = getQueue().filter(function (e) { return e.article_id !== a.id; });
    q.push(ev);
    setQueue(q);
    var vm = getVotes();
    vm[a.id] = { vote: vote, ts: ev.ts, tags: ev.tags, note: ev.note, event: ev.id, synced: false };
    setVotes(vm);
  }

  // Tags / note changed after voting: update the unsynced event in place, or queue a new one.
  function updateFeedbackDetails(a) {
    var vm = getVotes(), rec = vm[a.id];
    if (!rec || !rec.vote) { return false; }
    var draft = draftFor(a), q = getQueue(), found = false;
    for (var i = 0; i < q.length; i++) {
      if (q[i].article_id === a.id) {
        q[i].tags = draft.tags.slice();
        q[i].note = (draft.note || '').slice(0, 120);
        q[i].ts = nowISO();
        found = true;
      }
    }
    if (found) {
      setQueue(q);
      rec.tags = draft.tags.slice();
      rec.note = draft.note;
      setVotes(vm);
    } else {
      recordFeedback(a, rec.vote);
    }
    return true;
  }

  function feedbackBlock(a) {
    var box = h('section', { class: 'feedback', 'aria-label': t('fbTitle') });
    box.appendChild(h('h2', { class: 'fb-title' }, t('fbTitle')));
    var draft = draftFor(a);
    var status = h('span', { class: 'fb-state' });
    var hint = h('p', { class: 'fb-hint', hidden: true }, t('fbChooseVote'));

    function currentVote() { var r = getVotes()[a.id]; return r ? r.vote : null; }
    function statusText() {
      var v = currentVote(), rec = getVotes()[a.id], n = getQueue().length, mine = !!pendingEventFor(a.id);
      if (v && mine) { return t('fbSaved') + ' · ' + t('fbQueue', { n: n }); }
      if (v && rec && rec.synced) { return t('fbSynced') + (n ? ' · ' + t('fbQueueOthers', { n: n }) : ''); }
      return n ? t('fbQueue', { n: n }) : '';
    }
    function paint() {
      var v = currentVote();
      $all('.vote', box).forEach(function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-vote') === v ? 'true' : 'false'); });
      $all('.fb-tag', box).forEach(function (b) { b.setAttribute('aria-pressed', draft.tags.indexOf(b.getAttribute('data-tag')) !== -1 ? 'true' : 'false'); });
      status.textContent = statusText();
      if (v) { hint.setAttribute('hidden', ''); }
    }
    function refresh() { paint(); updateSyncBadge(); }
    S.fbRefresh = function () { if (document.body.contains(box)) { paint(); } else { S.fbRefresh = null; } };

    var votes = h('div', { class: 'fb-votes' },
      h('button', { type: 'button', class: 'vote', 'data-vote': 'like', onclick: function () { recordFeedback(a, 'like'); refresh(); } }, t('like')),
      h('button', { type: 'button', class: 'vote', 'data-vote': 'dislike', onclick: function () { recordFeedback(a, 'dislike'); refresh(); } }, t('dislike')));
    box.appendChild(votes);

    var tags = h('div', { class: 'fb-tags' });
    FB_TAGS.forEach(function (pair) {
      tags.appendChild(h('button', {
        type: 'button', class: 'fb-tag', 'data-tag': pair[0],
        onclick: function () {
          var k = draft.tags.indexOf(pair[0]);
          if (k === -1) { draft.tags.push(pair[0]); } else { draft.tags.splice(k, 1); }
          if (!updateFeedbackDetails(a)) { hint.removeAttribute('hidden'); }
          refresh();
        }
      }, S.lang === 'en' ? pair[1] : pair[0]));
    });
    box.appendChild(tags);

    var noteTimer = null;
    var note = h('input', {
      type: 'text', class: 'fb-note', maxlength: '120', placeholder: t('fbNotePh'), 'aria-label': t('fbNotePh'),
      autocomplete: 'off', enterkeyhint: 'done'
    });
    note.value = draft.note || '';
    function commitNote() {
      clearTimeout(noteTimer);
      draft.note = note.value.slice(0, 120);
      if (!updateFeedbackDetails(a) && draft.note) { hint.removeAttribute('hidden'); }
      refresh();
    }
    note.addEventListener('input', function () {
      draft.note = note.value.slice(0, 120);
      clearTimeout(noteTimer);
      noteTimer = setTimeout(commitNote, 900);
    });
    note.addEventListener('change', commitNote);
    note.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { note.blur(); } });
    box.appendChild(note);
    box.appendChild(hint);

    box.appendChild(h('div', { class: 'fb-status' },
      status,
      h('button', { type: 'button', class: 'btn', onclick: syncNow }, t('syncNow'))));
    setTimeout(refresh, 0);
    return box;
  }

  function articleNav(a) {
    return h('nav', { class: 'article-nav', 'aria-label': t('tools') },
      favToggle(a.id, 'text'),
      h('button', { type: 'button', class: 'btn btn-primary', onclick: drawRandom }, t('randomLong')),
      h('a', { class: 'btn', href: '#/' }, t('back')));
  }

  // 「删除这篇」 ---------------------------------------------------

  var REMOVE_UNDO_MS = 6000;      // the 「撤销」 toast; a configured token syncs once it has gone

  function removeLine(a) {
    return h('p', { class: 'remove-line' },
      h('button', { type: 'button', class: 'btn remove-btn', onclick: function () { confirmRemove(a); } }, t('removeBtn')));
  }

  function confirmRemove(a) {
    var id = a.id;
    openConfirm({
      title: t('removeTitle'), what: titleOf(a), body: t('removeBody'), ok: t('removeOk'), cancel: t('cancel'),
      onOk: function () { removeArticle(id); }
    });
  }

  // Hide it everywhere at once, then leave it for the list it was opened from (its history entry goes too).
  function removeArticle(id) {
    setRemoved(id, true);
    toast(t('removedToast'), { action: t('undo'), ms: REMOVE_UNDO_MS, onAction: function () { restoreArticle(id); } });
    scheduleAutoSync(REMOVE_UNDO_MS + 1500);
    if (S.route.name === 'article') {
      var back = S.lastList || '#/';
      try { location.replace(back); } catch (e) { location.hash = back; }
    } else {
      rerenderLists();
    }
  }

  function restoreArticle(id) {
    setRemoved(id, false);
    toast(t('restoredToast'), { ms: 1800 });
    scheduleAutoSync(1500);
    if (S.route.name === 'article') { if (S.route.id === id) { viewArticle(id); } }
    else { rerenderLists(); }
  }

  function rerenderLists() {
    var rn = S.route && S.route.name;
    if (rn === 'home' || rn === 'archive' || rn === 'favorites') { renderRoute({ keepScroll: true, restore: false }); }
  }

  // A link to a removed article: say so; offer to restore it while the site data still has it.
  function removedNotice(id) {
    var c = S.byId[id] || S.cat[id] || null;
    return h('div', { class: 'notice notice-removed', 'data-id': id },
      h('h2', null, t('removedTitle')),
      c ? h('p', { class: 'removed-what' }, titleOf(c)) : null,
      h('p', null, c ? t('removedBody') : t('removedGone')),
      h('div', { class: 'notice-actions' },
        c ? h('button', { type: 'button', class: 'btn btn-primary restore-btn', onclick: function () { restoreArticle(id); } }, t('restore')) : null,
        h('a', { class: 'btn', href: '#/' }, t('backHome'))));
  }

  function buildArticle(a) {
    var wrap = h('article', { class: 'reader', 'data-id': a.id, lang: S.lang === 'en' ? 'en' : 'zh-CN' });
    wrap.appendChild(h('a', { class: 'back-link', href: '#/' }, '← ' + t('back')));
    wrap.appendChild(h('div', { class: 'kicker' },
      h('span', { class: 'topic-name' }, topicName(a.topic, 2)),
      h('span', { class: 'sep', 'aria-hidden': 'true' }, '·'),
      h('span', { class: 'reading-time' }, t('minRead', { n: readingMinutes(a) })),
      a.sample ? h('span', { class: 'tag-sample' }, t('sample')) : null));
    wrap.appendChild(h('h1', { class: 'reader-title' }, titleOf(a)));
    var lead = summaryOf(a);
    if (lead) { wrap.appendChild(h('p', { class: 'reader-lead' }, lead)); }
    wrap.appendChild(sourceBlock(a, 'top'));
    wrap.appendChild(readingBar(a));
    var prose = h('div', { class: 'prose', id: 'prose' });
    renderProse(prose, a);
    wrap.appendChild(prose);
    wrap.appendChild(h('div', { class: 'end-mark', 'aria-hidden': 'true' }, '· · ·'));
    wrap.appendChild(sourceBlock(a, 'bottom'));
    wrap.appendChild(feedbackBlock(a));
    wrap.appendChild(articleNav(a));
    wrap.appendChild(removeLine(a));
    return wrap;
  }

  function viewArticle(id, opts) {
    opts = opts || {};
    clearExtraIfOpened(id);
    var token = {};
    S.articleToken = token;
    if (isRemoved(id)) {      // needs no article body: works offline, and once the data has dropped it
      S.current = null;
      mount(removedNotice(id));
      if (!opts.keepView) { window.scrollTo(0, 0); }
      return;
    }
    if (!opts.keepView) { mount(h('div', { class: 'skeleton' }, t('loading'))); }
    getArticle(id).then(function (a) {
      if (S.articleToken !== token) { return; }
      if (!a) {
        S.current = null;
        mount(h('div', { class: 'notice' }, h('h2', null, t('notFound')), h('p', null, t('notFoundBody')),
          h('a', { class: 'btn btn-primary', href: '#/' }, t('backHome'))));
        return;
      }
      S.current = a;
      markRead(a.id);
      var stuck = opts.keepView ? barIsStuck() : false;
      var y = window.pageYOffset;
      mount(buildArticle(a));
      document.title = titleOf(a) + ' · ' + (S.lang === 'en' ? 'Between Stations' : '两站之间');
      if (opts.keepView) {
        if (stuck) { scrollToProse(); } else { window.scrollTo(0, y); }
      } else {
        window.scrollTo(0, 0);
      }
    }).catch(function (err) {
      if (S.articleToken !== token) { return; }
      showLoadError(err, function () { viewArticle(id); });
    });
  }

  function barIsStuck() {
    var bar = $('.reading-bar');
    if (!bar) { return false; }
    return bar.getBoundingClientRect().top <= 1 && window.pageYOffset > 40;
  }
  function scrollToProse() {
    var prose = $('#prose'), bar = $('.reading-bar');
    if (!prose) { return; }
    var top = prose.getBoundingClientRect().top + window.pageYOffset - (bar ? bar.offsetHeight : 0) - 6;
    window.scrollTo(0, Math.max(0, top));
  }

  function setDepth(d) {
    if (d !== 'accessible' && d !== 'detailed') { return; }
    var changed = d !== S.depth;
    S.depth = d;
    store.set(KEYS.depth, d);
    $all('.seg [data-depth]').forEach(function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-depth') === d ? 'true' : 'false'); });
    var prose = $('#prose');
    if (!changed || !prose || !S.current) { return; }
    var stuck = barIsStuck();
    renderProse(prose, S.current);
    var rt = $('.reading-time');
    if (rt) { rt.textContent = t('minRead', { n: readingMinutes(S.current) }); }
    if (stuck) { scrollToProse(); }
  }

  function setFont(n) {
    S.font = Math.max(FONT_MIN, Math.min(FONT_MAX, n));
    store.set(KEYS.font, String(S.font));
    applyFont();
    var v = $('.font-val');
    if (v) { v.textContent = S.font + 'px'; }
  }

  function toggleLang() {
    S.lang = S.lang === 'zh' ? 'en' : 'zh';
    store.set(KEYS.lang, S.lang);
    applyLang();
    updateHeader();
    updateColophon();
    if (S.route.name === 'article' && S.current) { viewArticle(S.current.id, { keepView: true }); }
    else { renderRoute({ restore: true }); }
  }

  function cycleTheme() {
    S.theme = S.theme === 'auto' ? 'light' : (S.theme === 'light' ? 'dark' : 'auto');
    store.set(KEYS.theme, S.theme);
    applyTheme();
    updateHeader();
    toast(S.theme === 'dark' ? t('themeDark') : (S.theme === 'light' ? t('themeLight') : t('themeAuto')), { ms: 1400 });
  }

  function setFilter(f) {
    S.filter = f;
    store.set(KEYS.filter, f);
    updateHeader();
    if (S.route.name === 'article') { location.hash = '#/'; }
    else { renderRoute({ restore: false }); }
  }

  // ------------------------------------------------------------------ random draw

  function drawRandom() {
    if (!S.index) { return; }
    var cat = S.index.catalog || [];
    var currentId = S.current && S.route.name === 'article' ? S.current.id : null;
    var rm = readMap();
    var pool = cat.filter(passesFilter);
    var unread = pool.filter(function (c) { return !rm[c.id] && c.id !== currentId; });
    var pick = null;
    if (unread.length) {
      pick = unread[Math.floor(Math.random() * unread.length)];
    } else {
      var anyUnread = cat.filter(function (c) { return !rm[c.id] && c.id !== currentId; });
      if (anyUnread.length) {
        toast(t('allRead'));
        pick = anyUnread[Math.floor(Math.random() * anyUnread.length)];
      } else {
        var others = pool.filter(function (c) { return c.id !== currentId; });
        if (!others.length) { others = cat.filter(function (c) { return c.id !== currentId; }); }
        if (others.length) {
          toast(t('allReadAll'));
          pick = others[Math.floor(Math.random() * others.length)];
        }
      }
    }
    if (pick) { location.hash = articleHref(pick.id); }
  }

  // ------------------------------------------------------------------ GitHub sync

  function b64ToUtf8(b64) {
    var bin = window.atob(String(b64 || '').replace(/\s+/g, ''));
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
    if (window.TextDecoder) { return new TextDecoder('utf-8').decode(bytes); }
    return decodeURIComponent(escape(bin));
  }
  function utf8ToB64(str) {
    if (window.TextEncoder) {
      var bytes = new TextEncoder().encode(str), bin = '';
      for (var i = 0; i < bytes.length; i += 0x8000) {
        bin += String.fromCharCode.apply(null, Array.prototype.slice.call(bytes.subarray(i, i + 0x8000)));
      }
      return window.btoa(bin);
    }
    return window.btoa(unescape(encodeURIComponent(str)));
  }
  function ghHeaders(token, accept, json) {
    var hd = { 'Authorization': 'Bearer ' + token, 'Accept': accept || 'application/vnd.github.object+json', 'X-GitHub-Api-Version': '2022-11-28' };
    if (json) { hd['Content-Type'] = 'application/json'; }
    return hd;
  }
  function repoUrl(cfg) { return GH_API + '/repos/' + encodeURIComponent(cfg.owner) + '/' + encodeURIComponent(cfg.repo); }
  function contentsUrl(cfg) {
    var p = String(cfg.path || 'feedback.json').split('/').filter(Boolean).map(encodeURIComponent).join('/');
    return repoUrl(cfg) + '/contents/' + p;
  }
  function ghError(r, code) {
    var e = new Error('GitHub HTTP ' + r.status);
    e.status = r.status;
    e.code = code || null;
    if (r.status === 403 || r.status === 429) {
      var rem = null;
      try { rem = r.headers.get('x-ratelimit-remaining'); } catch (x) { rem = null; }
      if (rem === '0' || r.status === 429) { e.code = 'rate'; }
    }
    return e;
  }
  function codedError(code) { var e = new Error(code); e.code = code; return e; }

  function parseFeedback(txt) {
    var data;
    try { data = JSON.parse(txt); } catch (e) { throw codedError('badjson'); }
    if (!data || typeof data !== 'object' || Object.prototype.toString.call(data) === '[object Array]') { throw codedError('badjson'); }
    if (Object.prototype.toString.call(data.events) !== '[object Array]') { data.events = []; }
    return data;
  }

  // Distinguish "file does not exist yet" from "repo/branch missing or no access".
  function checkRepoAndBranch(cfg) {
    return fetch(repoUrl(cfg), { headers: ghHeaders(cfg.token), cache: 'no-store' }).then(function (r) {
      if (!r.ok) { throw ghError(r, r.status === 404 ? 'repo' : null); }
      return fetch(repoUrl(cfg) + '/branches/' + encodeURIComponent(cfg.branch), { headers: ghHeaders(cfg.token), cache: 'no-store' });
    }).then(function (r) {
      if (!r.ok) { throw ghError(r, r.status === 404 ? 'repo' : null); }
      return true;
    });
  }

  function ghGetFile(cfg) {
    var url = contentsUrl(cfg) + '?ref=' + encodeURIComponent(cfg.branch);
    return fetch(url, { headers: ghHeaders(cfg.token), cache: 'no-store' }).then(function (r) {
      if (r.status === 404) { return checkRepoAndBranch(cfg).then(function () { return { sha: null, data: null }; }); }
      if (!r.ok) { throw ghError(r); }
      return r.json().then(function (j) {
        if (!j || (j.type && j.type !== 'file')) { throw codedError('notfile'); }
        if (j.encoding === 'base64' && typeof j.content === 'string' && j.content.length) {
          return { sha: j.sha, data: parseFeedback(b64ToUtf8(j.content)) };
        }
        // Files over 1 MB: the object media type omits the content — fetch the raw bytes.
        return fetch(url, { headers: ghHeaders(cfg.token, 'application/vnd.github.raw+json'), cache: 'no-store' }).then(function (r2) {
          if (!r2.ok) { throw ghError(r2); }
          return r2.text();
        }).then(function (txt) { return { sha: j.sha, data: parseFeedback(txt) }; });
      });
    });
  }

  function ghPutFile(cfg, data, sha, message) {
    var body = { message: message, content: utf8ToB64(JSON.stringify(data, null, 2) + '\n'), branch: cfg.branch };
    if (sha) { body.sha = sha; }
    return fetch(contentsUrl(cfg), {
      method: 'PUT', headers: ghHeaders(cfg.token, 'application/vnd.github+json', true), body: JSON.stringify(body), cache: 'no-store'
    }).then(function (r) {
      if (!r.ok) { throw ghError(r, r.status === 404 ? 'repo' : null); }
      return r.json();
    });
  }

  function byTs(x, y) { var a = String(x.ts || ''), b = String(y.ts || ''); return a < b ? -1 : (a > b ? 1 : 0); }

  function syncErrorMessage(e) {
    if (!e) { return t('errGeneric') + t('unknownError'); }
    if (e.code === 'rate') { return t('errRate'); }
    if (e.code === 'badjson') { return t('errBadJson'); }
    if (e.code === 'notfile') { return t('errNotFile'); }
    if (e.code === 'repo' || e.status === 404) { return t('errRepo'); }
    if (e.status === 401) { return t('err401'); }
    if (e.status === 403) { return t('err403'); }
    if (e.status === 409 || e.status === 422) { return t('errConflict'); }
    if (!e.status) { return t('errNetwork'); }
    return t('errGeneric') + 'HTTP ' + e.status;
  }

  function setSyncBusy(busy) {
    $all('[data-action="sync"]').forEach(function (b) { b.disabled = !!busy; b.setAttribute('aria-busy', busy ? 'true' : 'false'); });
  }

  // A map from feedback.json ({id: {on, ts, ...}}), or a new one when the file has none (or a broken one).
  function asMap(x) { return x && typeof x === 'object' && Object.prototype.toString.call(x) !== '[object Array]' ? x : {}; }
  // Merge queued on/off changes into such a map: last writer wins per article, other ids (another device's) stay.
  function mergeEntries(map, changes) {
    var n = 0;
    changes.forEach(function (e) {
      var cur = map[e.id];
      if (!cur || String(cur.ts || '') < String(e.ts)) {
        map[e.id] = { on: !!e.on, ts: e.ts, title: e.title || '', topic: e.topic || null, date: e.date || null };
        n++;
      }
    });
    return n;
  }

  function syncNow() { runSync(false); }

  // auto: the quiet sync that follows a removal or a restore when a token is configured. It shows no toast (the
  // 「撤销」 one may still be up) and leaves 👍/👎 feedback for 同步偏好, as its tags and note may still change.
  function runSync(auto) {
    if (S.syncing) { if (auto) { scheduleAutoSync(4000); } return; }
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { if (!auto) { toast(t('needSetup')); openSettings(); } return; }
    if (navigator.onLine === false) { if (!auto) { toast(t('offlineNow'), { ms: 5000 }); } return; }
    // Runs even with nothing queued: it then only pulls favorites and removals saved from another device.
    var q = auto ? [] : getQueue(), fq = getFavQueue(), rq = getRemQueue();
    S.syncing = true;
    setSyncBusy(true);
    if (!auto) { toast(t('syncing'), { ms: 30000 }); }
    var sent = JSON.parse(JSON.stringify(q));
    var sentById = {};
    sent.forEach(function (e) { sentById[e.id] = JSON.stringify(e); });
    var favSent = JSON.parse(JSON.stringify(fq));
    var favSentKey = {};
    favSent.forEach(function (e) { favSentKey[e.id + '|' + e.ts + '|' + e.on] = true; });
    var remSent = JSON.parse(JSON.stringify(rq));
    var remSentKey = {};
    remSent.forEach(function (e) { remSentKey[e.id + '|' + e.ts + '|' + e.on] = true; });

    function attempt(n) {
      return ghGetFile(cfg).then(function (res) {
        var data = res.data || { schema: 1, events: [] };
        var have = {};
        data.events.forEach(function (e) { if (e && e.id) { have[e.id] = true; } });
        var add = sent.filter(function (e) { return !have[e.id]; });
        var favs = asMap(data.favorites), rems = asMap(data.removed);
        var favChanged = mergeEntries(favs, favSent), remChanged = mergeEntries(rems, remSent);
        var result = { added: add.length, favChanged: favChanged, favs: favs, remChanged: remChanged, rems: rems };
        if (!add.length && !favChanged && !remChanged) { return result; }
        data.schema = data.schema || 1;
        data.events = data.events.concat(add).sort(byTs);
        if (favChanged || data.favorites) { data.favorites = favs; }
        if (remChanged || data.removed) { data.removed = rems; }
        var what = [];
        if (add.length) { what.push('+' + add.length + ' feedback'); }
        if (favChanged) { what.push(favChanged + ' favorite' + (favChanged > 1 ? 's' : '')); }
        if (remChanged) { what.push(remChanged + ' removal' + (remChanged > 1 ? 's' : '')); }
        return ghPutFile(cfg, data, res.sha, 'feedback: ' + what.join(', ') + ' from reader').then(function () { return result; });
      }).catch(function (e) {
        if (e && (e.status === 409 || e.status === 422) && n < 3) { return attempt(n + 1); }
        throw e;
      });
    }

    attempt(0).then(function (r) {
      var rest = getQueue().filter(function (e) { return sentById[e.id] !== JSON.stringify(e); });
      setQueue(rest);
      var vm = getVotes();
      for (var id in vm) {
        if (vm.hasOwnProperty(id) && vm[id] && sentById[vm[id].event] && !rest.some(function (e) { return e.id === vm[id].event; })) {
          vm[id].synced = true;
        }
      }
      setVotes(vm);
      var favRest = getFavQueue().filter(function (e) { return !favSentKey[e.id + '|' + e.ts + '|' + e.on]; });
      setFavQueue(favRest);
      var restored = applyRemoteFavorites(r.favs, favRest);
      var remRest = getRemQueue().filter(function (e) { return !remSentKey[e.id + '|' + e.ts + '|' + e.on]; });
      setRemQueue(remRest);
      var pulled = applyRemoteRemoved(r.rems, remRest);
      if (pruneRemoved()) { refreshVisible(); }
      store.set(KEYS.lastSync, nowISO());
      if (!auto) {
        var msgs = [];
        if (r.added) { msgs.push(t('syncOk', { n: r.added })); }
        if (restored) { msgs.push(t('favRestored', { n: restored })); }
        else if (r.favChanged) { msgs.push(t('favSynced')); }
        if (r.remChanged) { msgs.push(t('remSynced')); }
        if (pulled.hidden) { msgs.push(t('remHidden', { n: pulled.hidden })); }
        toast(msgs.length ? msgs.join(' · ') : t('syncAlready'));
        refreshFeedbackUI();
      }
      var rn = S.route.name;
      if ((restored && (rn === 'home' || rn === 'favorites')) || (pulled.changed && rn !== 'article')) {
        renderRoute({ keepScroll: true, restore: false });
      }
    }).catch(function (e) {
      if (!auto) { toast(syncErrorMessage(e), { ms: 7000 }); }
    }).then(function () {
      S.syncing = false;
      setSyncBusy(false);
      updateSyncBadge();
    });
  }

  // A removal or a restore syncs by itself shortly after when a token is configured. Offline it waits for the
  // 'online' event; without a token it stays queued (the badge counts it) until 同步偏好.
  var autoSyncTimer = null;
  function scheduleAutoSync(ms) {
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { return; }
    clearTimeout(autoSyncTimer);
    autoSyncTimer = setTimeout(autoSync, ms);
  }
  function autoSync() {
    autoSyncTimer = null;
    if (getRemQueue().length && navigator.onLine !== false) { runSync(true); }
  }

  function refreshFeedbackUI() {
    if (S.route.name === 'article' && S.current) {
      var old = $('.feedback');
      if (old && old.parentNode) {
        delete S.drafts[S.current.id];
        old.parentNode.replaceChild(feedbackBlock(S.current), old);
      }
    }
    updateSyncBadge();
  }

  // ------------------------------------------------------------------ settings

  function closeModal() {
    if (!S.modal) { return; }
    if (S.modal.parentNode) { S.modal.parentNode.removeChild(S.modal); }
    S.modal = null;
    document.removeEventListener('keydown', modalKeys);
    var back = S.modalReturn;
    S.modalReturn = null;
    if (back && back.focus && document.body.contains(back)) { try { back.focus(); } catch (e) { /* ignore */ } }
  }
  function modalKeys(ev) { if (ev.key === 'Escape' || ev.key === 'Esc') { closeModal(); } }
  // Show a modal card (settings, a confirmation): a tap on the scrim or Escape closes it.
  function presentModal(card, attrs, focusEl) {
    var modal = h('div', attrs, card);
    modal.addEventListener('click', function (ev) { if (ev.target === modal) { closeModal(); } });
    document.addEventListener('keydown', modalKeys);
    document.body.appendChild(modal);
    S.modal = modal;
    setTimeout(function () { try { (focusEl || card.querySelector('.modal-close')).focus(); } catch (e) { /* ignore */ } }, 30);
  }

  // o: {title, what, body, ok, cancel, onOk}. The confirming button is styled as a danger; focus starts on cancel.
  function openConfirm(o) {
    closeModal();
    S.modalReturn = document.activeElement;
    var cancel = h('button', { type: 'button', class: 'btn confirm-cancel', onclick: closeModal }, o.cancel);
    var ok = h('button', {
      type: 'button', class: 'btn btn-danger confirm-ok', onclick: function () {
        closeModal();
        try { o.onOk(); } catch (e) { if (window.console && console.warn) { console.warn('[between-stations]', e); } }
      }
    }, o.ok);
    var card = h('div', { class: 'modal-card modal-confirm' },
      h('div', { class: 'modal-head' },
        h('h2', { id: 'confirm-title' }, o.title),
        h('button', { type: 'button', class: 'modal-close', 'aria-label': t('close'), onclick: closeModal }, '×')),
      o.what ? h('p', { class: 'confirm-what' }, o.what) : null,
      h('p', { class: 'confirm-body', id: 'confirm-body' }, o.body),
      h('div', { class: 'set-actions confirm-actions' }, ok, cancel));
    presentModal(card, {
      class: 'modal', role: 'alertdialog', 'aria-modal': 'true', 'aria-labelledby': 'confirm-title', 'aria-describedby': 'confirm-body'
    }, cancel);
  }

  function field(label, input) { return h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), input); }
  function textInput(value, extra) {
    var attrs = { type: 'text', autocomplete: 'off', autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false' };
    for (var k in extra || {}) { if (extra.hasOwnProperty(k)) { attrs[k] = extra[k]; } }
    var el = h('input', attrs);
    el.value = value || '';
    return el;
  }

  function askBuild(cb) {
    if (!('serviceWorker' in navigator) || !navigator.serviceWorker.controller || !window.MessageChannel) { cb(null); return; }
    var ch = new MessageChannel(), done = false;
    ch.port1.onmessage = function (ev) { done = true; cb(ev.data && ev.data.build); };
    setTimeout(function () { if (!done) { cb(null); } }, 1500);
    try { navigator.serviceWorker.controller.postMessage({ type: 'VERSION' }, [ch.port2]); } catch (e) { cb(null); }
  }

  // ------------------------------------------------------------------ 「再来一篇」: one more article on demand
  // The saved token (it needs Actions: Read and write) starts the daily workflow with action=extra. The page
  // then follows that run and, once it has deployed, points to the article it added to the latest edition.

  var WORKFLOW_FILE = 'daily.yml';
  var EXTRA_TOPICS = ['stat', 'econ', 'llm', 'classic', 'any'];
  var EXTRA_SLOW_MIN = 15;     // usually 6-10 minutes: past this, say so and offer to stop
  // Why a run failed: codes from the workflow's "Stopped (code): ..." steps, plus the page's own.
  var EXTRA_WHY = {
    'usage-limit': 'extraWhyUsage', auth: 'extraWhyAuth', busy: 'extraWhyBusy', 'out-of-time': 'extraWhyBusy',
    'no-article': 'extraWhyNoArticle', cancelled: 'extraWhyCancelled', timeout: 'extraWhyTimeout',
    timed_out: 'extraWhyTimeout', norun: 'extraWhyNoRun'
  };
  var extraTimer = null;

  function getExtra() { var x = store.getJSON(KEYS.extra, null); return x && typeof x === 'object' && x.ts ? x : null; }
  function setExtra(x) { if (x) { store.setJSON(KEYS.extra, x); } else { store.del(KEYS.extra); } }
  function workflowUrl(cfg) { return repoUrl(cfg) + '/actions/workflows/' + WORKFLOW_FILE; }
  function ghJSON(cfg, url) {
    return fetch(url, { headers: ghHeaders(cfg.token, 'application/vnd.github+json'), cache: 'no-store' }).then(function (r) {
      if (!r.ok) { throw ghError(r); }
      return r.json();
    });
  }
  function dispatchRuns(cfg) {
    return ghJSON(cfg, workflowUrl(cfg) + '/runs?event=workflow_dispatch&per_page=10').then(function (j) {
      return j && Object.prototype.toString.call(j.workflow_runs) === '[object Array]' ? j.workflow_runs : [];
    });
  }
  // Articles written by the run this page started (the pipeline stamps extra.run with the run id). Every one that
  // arrived, removed or not: the block lists only those not removed.
  function extraArticles(x) {
    var idx = S.raw || S.index;
    if (!x || !x.run || !idx) { return []; }
    return (idx.catalog || []).filter(function (c) { return c.extra && String(c.extra.run) === String(x.run); });
  }
  function notRemoved(c) { return !isRemoved(c.id); }
  function extraTopicLabel(tp) {
    if (tp === 'classic') { return t('extraClassicIn'); }
    if (tp === 'any' || !TOPIC_NAMES[tp]) { return ''; }
    var n = topicName(tp, 0);
    if (S.lang === 'en') { return n + ' '; }
    return /^[\x20-\x7e]+$/.test(n) ? ' ' + n + ' ' : n;
  }

  function extraBlock(top) {
    var x = getExtra();
    if (x && x.state !== 'running' && Date.now() - (Date.parse(x.ts) || 0) > 36 * 3600000) { setExtra(null); x = null; }
    var box = h('section', { class: 'extra-block list-block' + (top ? ' is-top' : ''), 'aria-live': 'polite' },
      h('h2', { class: 'list-head' }, h('span', null, t(top ? 'extraTitleAllRead' : 'extraTitle'))));
    if (x && x.state === 'running') {
      var mins = Math.max(0, Math.floor((Date.now() - (Date.parse(x.ts) || Date.now())) / 60000));
      box.appendChild(h('p', { class: 'extra-status' },
        h('span', { class: 'extra-spin', 'aria-hidden': 'true' }),
        t(x.republish ? 'extraRepublishing' : (x.queued ? 'extraQueued' : 'extraRunning'), { topic: extraTopicLabel(x.topic), m: mins }),
        x.url ? [' · ', h('a', { href: x.url, target: '_blank', rel: 'noopener' }, t('extraProgress'))] : null));
      if (x.republish) { return box; }     // only the deploy runs again: a minute or so, nothing to stop
      if (!x.queued && mins >= EXTRA_SLOW_MIN) { box.appendChild(h('p', { class: 'extra-help extra-slow' }, t('extraSlow'))); }
      if (x.run) {      // one at a time: no topic buttons while it is on its way, only a way to stop it
        box.appendChild(h('div', { class: 'extra-actions' }, h('button', {
          type: 'button', class: 'btn extra-stop', disabled: S.extraBusy ? true : null, onclick: stopExtra
        }, t(S.extraBusy ? 'extraStopping' : 'extraStop'))));
      }
      return box;
    }
    if (x && x.state === 'done') {
      var got = extraArticles(x), shown = got.filter(notRemoved), rm = readMap();
      if (shown.length) {
        box.appendChild(h('p', { class: 'extra-status' }, t('extraReady')));
        shown.forEach(function (c) {
          var r = row(c, rm);
          r.addEventListener('click', function () { setExtra(null); });
          box.appendChild(r);
        });
      } else if (got.length) {      // it arrived and was removed (on another device) before it was opened
        box.appendChild(h('p', { class: 'extra-help' }, t('extraHelp')));
      } else {
        box.appendChild(h('p', { class: 'extra-status' }, h('span', { class: 'extra-spin', 'aria-hidden': 'true' }), t('extraLoading')));
      }
    } else if (x && x.state === 'failed') {
      var why = EXTRA_WHY[x.why], log = x.url ? [' · ', h('a', { href: x.url, target: '_blank', rel: 'noopener' }, t('extraLog'))] : null;
      if (x.why === 'deploy') {     // written and committed; only the site is behind
        box.appendChild(h('p', { class: 'extra-status is-error' }, t('extraNotPublished'), log));
        if (x.run) {
          box.appendChild(h('div', { class: 'extra-actions' }, h('button', {
            type: 'button', class: 'btn extra-republish', disabled: S.extraBusy ? true : null, onclick: republishExtra
          }, t('extraRepublish'))));
        }
      } else {
        box.appendChild(h('p', { class: 'extra-status is-error' },
          x.why === 'stopped' ? t('extraStopped') : t('extraFailed') + (why ? t(why) : ''), log));
      }
    } else {
      box.appendChild(h('p', { class: 'extra-help' }, t('extraHelp')));
    }
    box.appendChild(h('div', { class: 'extra-chips', role: 'group', 'aria-label': t('extraTitle') },
      EXTRA_TOPICS.map(function (tp) {
        return h('button', {
          type: 'button', class: 'chip', 'data-extra': tp, disabled: S.extraBusy ? true : null,
          onclick: function () { requestExtra(tp); }
        }, tp === 'any' ? t('extraAny') : (tp === 'classic' ? t('extraClassic') : topicName(tp, 0)));
      })));
    return box;
  }
  function renderExtraBlocks() {
    $all('.extra-block').forEach(function (old) {
      if (old.parentNode) { old.parentNode.replaceChild(extraBlock(/(^|\s)is-top(\s|$)/.test(old.className)), old); }
    });
  }

  function extraErrorMessage(e) {
    if (e && e.code === 'rate') { return t('errRate'); }
    if (e && e.status === 401) { return t('err401'); }
    if (e && e.status === 403) { return t('extraNoActions'); }
    if (e && (e.status === 404 || e.status === 422)) { return t('extraNoWorkflow'); }
    return syncErrorMessage(e);
  }

  function requestExtra(topic) {
    var cur = getExtra();
    if (S.extraBusy || (cur && cur.state === 'running')) { return; }
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { toast(t('extraNeedToken'), { ms: 6000 }); openSettings(); return; }
    if (navigator.onLine === false) { toast(t('extraOffline'), { ms: 5000 }); return; }
    S.extraBusy = true;
    renderExtraBlocks();
    toast(t('extraStarting'), { ms: 30000 });
    var since = 0;
    // Remember the newest run first: the one this request starts is the next id after it (no clock needed).
    dispatchRuns(cfg).then(function (runs) {
      runs.forEach(function (r) { if (r && r.id > since) { since = r.id; } });
      return fetch(workflowUrl(cfg) + '/dispatches', {
        method: 'POST', headers: ghHeaders(cfg.token, 'application/vnd.github+json', true), cache: 'no-store',
        body: JSON.stringify({ ref: cfg.branch, inputs: { action: 'extra', topic: topic } })
      });
    }).then(function (r) {
      if (!r.ok) { throw ghError(r); }
      setExtra({ ts: nowISO(), topic: topic, since: since, run: null, url: null, state: 'running' });
      toast(t('extraStarted'), { ms: 6000 });
      scheduleExtraPoll(6000);
    }).catch(function (e) {
      var perm = e && (e.status === 401 || e.status === 403) && e.code !== 'rate';
      toast(extraErrorMessage(e), { ms: 12000, action: perm ? t('settings') : null, onAction: openSettings });
    }).then(function () {
      S.extraBusy = false;
      renderExtraBlocks();
    });
  }

  // Cancel the run this page started (the token's Actions: Read and write covers it).
  function stopExtra() {
    var x = getExtra();
    if (!x || x.state !== 'running' || !x.run || S.extraBusy) { return; }
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { toast(t('extraNeedToken'), { ms: 6000 }); return; }
    S.extraBusy = true;
    renderExtraBlocks();
    fetch(repoUrl(cfg) + '/actions/runs/' + encodeURIComponent(x.run) + '/cancel', {
      method: 'POST', headers: ghHeaders(cfg.token, 'application/vnd.github+json'), cache: 'no-store'
    }).then(function (r) {
      if (r.status === 409) { return false; }        // it finished in the meantime: the next poll says how
      if (!r.ok) { throw ghError(r); }
      return true;
    }).then(function (cancelled) {
      var cur = getExtra();
      if (cancelled && cur && cur.ts === x.ts && cur.state === 'running') {
        cur.state = 'failed';
        cur.why = 'stopped';
        setExtra(cur);
        toast(t('extraStopped'), { ms: 4000 });
      } else {
        scheduleExtraPoll(500);
      }
    }).catch(function (e) {
      toast(t('extraStopFailed', { msg: extraErrorMessage(e) }), { ms: 10000 });
    }).then(function () {
      S.extraBusy = false;
      renderExtraBlocks();
    });
  }

  // The article is committed but the deploy failed: run that run's failed job again (Actions: Read and write
  // covers it), then follow the run's next attempt like any other.
  function republishExtra() {
    var x = getExtra();
    if (!x || x.state !== 'failed' || x.why !== 'deploy' || !x.run || S.extraBusy) { return; }
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { toast(t('extraNeedToken'), { ms: 6000 }); openSettings(); return; }
    if (navigator.onLine === false) { toast(t('extraOffline'), { ms: 5000 }); return; }
    S.extraBusy = true;
    renderExtraBlocks();
    fetch(repoUrl(cfg) + '/actions/runs/' + encodeURIComponent(x.run) + '/rerun-failed-jobs', {
      method: 'POST', headers: ghHeaders(cfg.token, 'application/vnd.github+json'), cache: 'no-store'
    }).then(function (r) {
      if (!r.ok) { throw ghError(r); }
      var cur = getExtra();
      if (!cur || cur.ts !== x.ts || cur.state !== 'failed') { return; }
      cur.state = 'running';
      cur.republish = true;
      cur.after = cur.attempt || 1;     // the attempt that failed: its result must not be read again
      cur.queued = true;
      cur.ts = nowISO();
      delete cur.why;
      setExtra(cur);
      scheduleExtraPoll(4000);
    }).catch(function (e) {
      toast(t('extraRepublishFailed', { msg: extraErrorMessage(e) }), { ms: 10000 });
    }).then(function () {
      S.extraBusy = false;
      renderExtraBlocks();
    });
  }

  // A failed run names its reason in a "Stopped (code): ..." step; a run that hit the workflow's own
  // time limit has none, so a long run counts as a timeout.
  function extraFailReason(cfg, run) {
    return ghJSON(cfg, repoUrl(cfg) + '/actions/runs/' + encodeURIComponent(run.id) + '/jobs?per_page=20').then(function (j) {
      var why = null;
      ((j && j.jobs) || []).forEach(function (job) {
        ((job && job.steps) || []).forEach(function (st) {
          var m = /^Stopped \(([a-z-]+)\)/.exec((st && st.name) || '');
          if (m && st.conclusion && st.conclusion !== 'skipped') { why = m[1]; }
        });
      });
      var took = (Date.parse(run.updated_at) || 0) - (Date.parse(run.run_started_at) || 0);
      return why || (took > 30 * 60000 ? 'timeout' : null);
    }).catch(function () { return null; });
  }

  function scheduleExtraPoll(ms) { clearTimeout(extraTimer); extraTimer = setTimeout(pollExtra, ms); }

  function pollExtra() {
    clearTimeout(extraTimer);
    var x = getExtra();
    if (!x) { return; }
    if (x.state === 'done') { if (!extraArticles(x).length) { refreshForExtra(); } return; }
    if (x.state !== 'running' || document.visibilityState === 'hidden') { return; }   // resumes when visible
    var cfg = ghConfig();
    if (!cfg.owner || !cfg.repo || !cfg.token) { return; }
    if (navigator.onLine === false) { scheduleExtraPoll(30000); return; }
    var age = Date.now() - (Date.parse(x.ts) || Date.now());
    var find = x.run
      ? ghJSON(cfg, repoUrl(cfg) + '/actions/runs/' + encodeURIComponent(x.run))
      : dispatchRuns(cfg).then(function (runs) {
        var mine = runs.filter(function (r) { return r && r.id > (x.since || 0); });
        mine.sort(function (a, b) { return a.id - b.id; });
        return mine[0] || null;
      });
    find.then(function (run) {
      var cur = getExtra();
      if (!cur || cur.ts !== x.ts || cur.state !== 'running') { return; }
      if (!run) {
        if (age > 5 * 60000) { cur.state = 'failed'; cur.why = 'norun'; setExtra(cur); renderExtraBlocks(); return; }
        scheduleExtraPoll(8000);
        return;
      }
      cur.run = run.id;
      cur.url = safeUrl(run.html_url);
      cur.queued = /^(queued|waiting|pending|requested)$/.test(run.status || '');
      // After 「重新发布」 the run gets a new attempt; until GitHub shows it, the run still reads as failed.
      if (cur.after && (run.run_attempt || 1) <= cur.after) {
        if (age > 5 * 60000) { cur.state = 'failed'; cur.why = 'deploy'; delete cur.after; delete cur.republish; }
        else { cur.queued = true; scheduleExtraPoll(5000); }
        setExtra(cur);
        renderExtraBlocks();
        return;
      }
      if (run.status === 'completed') {
        cur.attempt = run.run_attempt || 1;
        delete cur.after;
        delete cur.republish;
        if (run.conclusion === 'success') {
          cur.state = 'done';
          cur.tries = 0;
          setExtra(cur);
          renderExtraBlocks();
          refreshForExtra();
          return;
        }
        cur.state = 'failed';
        cur.why = run.conclusion || 'failure';
        setExtra(cur);
        renderExtraBlocks();
        if (run.conclusion === 'failure' || run.conclusion === 'timed_out') {
          extraFailReason(cfg, run).then(function (why) {
            var now = getExtra();
            if (why && now && now.ts === cur.ts && now.state === 'failed') { now.why = why; setExtra(now); renderExtraBlocks(); }
          });
        }
        return;
      }
      // The workflow bounds a run's time itself (and the page can stop it): this only guards a lost run.
      if (age > 6 * 3600000) { cur.state = 'failed'; cur.why = 'timeout'; }
      setExtra(cur);
      renderExtraBlocks();
      if (cur.state === 'running') { scheduleExtraPoll(20000); }
    }).catch(function (e) {
      scheduleExtraPoll(e && e.code === 'rate' ? 120000 : 30000);
    });
  }

  // The run has deployed: read articles.json past the HTTP cache. Under the service worker the first answer
  // can still be the cached copy; the revalidated one then arrives as DATA_UPDATED (see onDataUpdated).
  function refreshForExtra() {
    fetch('data/articles.json', { credentials: 'same-origin', cache: 'no-cache' }).then(function (r) {
      if (!r.ok) { throw new Error('HTTP ' + r.status); }
      return r.json();
    }).then(function (idx) {
      if (idx && idx.catalog && idx.editions && (!S.index || idx.updated_at !== S.index.updated_at)) {
        setIndex(idx);
        updateColophon();
        var rn = S.route && S.route.name;
        if (rn === 'home' || rn === 'archive' || rn === 'favorites') { renderRoute({ keepScroll: true, restore: false }); }
        idle(warmShards);
      }
    }).catch(function () { /* retried below */ }).then(function () {
      var cur = getExtra();
      if (!cur || cur.state !== 'done') { return; }
      if (extraArticles(cur).length) { announceExtra(); return; }
      cur.tries = (cur.tries || 0) + 1;
      setExtra(cur);
      if (cur.tries < 12) { scheduleExtraPoll(15000); }     // Pages can take a minute to serve the new files
    });
  }

  function announceExtra() {
    var x = getExtra();
    if (!x || x.state !== 'done' || x.announced) { return; }
    var got = extraArticles(x).filter(notRemoved);
    if (!got.length) { return; }
    x.announced = true;
    setExtra(x);
    renderExtraBlocks();
    var last = got[got.length - 1];
    toast(t('extraReadyToast', { title: titleOf(last) }), {
      action: t('extraOpen'), ms: 12000, onAction: function () { setExtra(null); location.hash = articleHref(last.id); }
    });
  }

  // An article stamped with the run's id settles it, whatever the run itself concluded: when its own deploy
  // failed (or the page gave up on it), a later deploy, a push or tomorrow's edition, still publishes it.
  function settleExtra() {
    var x = getExtra();
    if (!x || x.state !== 'failed' || !extraArticles(x).length) { return false; }
    x.state = 'done';
    delete x.why;
    setExtra(x);
    announceExtra();
    return true;
  }

  function resumeExtra() {
    var x = getExtra();
    if (!x || settleExtra()) { return; }
    if (x.state === 'running' || (x.state === 'done' && !extraArticles(x).length)) { scheduleExtraPoll(1500); }
    else { announceExtra(); }
  }

  // Opening the new article from anywhere ends the 「再来一篇」 notice.
  function clearExtraIfOpened(id) {
    var x = getExtra();
    if (x && x.state === 'done' && extraArticles(x).some(function (c) { return c.id === id; })) { setExtra(null); }
  }

  function tokenNewUrl(owner) {
    var q = ['name=' + encodeURIComponent('Between Stations reader'),
      'description=' + encodeURIComponent('Sync feedback and favorites; start one more article'),
      'expires_in=366', 'contents=write', 'actions=write'];
    if (owner) { q.push('target_name=' + encodeURIComponent(owner)); }
    return 'https://github.com/settings/personal-access-tokens/new?' + q.join('&');
  }

  function openSettings() {
    closeModal();
    S.modalReturn = document.activeElement;
    var cfg = ghConfig(), stored = store.getJSON(KEYS.gh, {}) || {};
    var owner = textInput(cfg.owner, { placeholder: 'your-name' });
    var repo = textInput(cfg.repo, { placeholder: 'between-stations' });
    var branch = textInput(cfg.branch, { placeholder: 'main' });
    var path = textInput(cfg.path, { placeholder: 'feedback.json' });
    var token = textInput(stored.token || '', { type: 'password', placeholder: 'github_pat_…', autocomplete: 'off' });
    var status = h('p', { class: 'set-status', role: 'status', 'aria-live': 'polite' });
    var showBtn = h('button', { type: 'button', class: 'mini' }, t('showToken'));
    showBtn.addEventListener('click', function () {
      var hidden = token.getAttribute('type') === 'password';
      token.setAttribute('type', hidden ? 'text' : 'password');
      showBtn.textContent = hidden ? t('hideToken') : t('showToken');
    });
    var clearBtn = h('button', { type: 'button', class: 'mini' }, t('clearToken'));
    clearBtn.addEventListener('click', function () {
      token.value = '';
      var c = store.getJSON(KEYS.gh, {}) || {};
      delete c.token;
      store.setJSON(KEYS.gh, c);
      status.textContent = t('saved');
    });

    function collect() {
      return {
        owner: owner.value.replace(/^\s+|\s+$/g, ''),
        repo: repo.value.replace(/^\s+|\s+$/g, '').replace(/\.git$/, ''),
        branch: branch.value.replace(/^\s+|\s+$/g, '') || 'main',
        path: path.value.replace(/^\s+|\s+$/g, '').replace(/^\/+/, '') || 'feedback.json',
        token: token.value.replace(/^\s+|\s+$/g, '')
      };
    }
    function save() { store.setJSON(KEYS.gh, collect()); status.textContent = t('saved'); }
    function test() {
      save();
      var c = collect();
      if (!c.owner || !c.repo || !c.token) { status.textContent = t('needSetup'); return; }
      if (navigator.onLine === false) { status.textContent = t('offlineNow'); return; }
      status.textContent = t('testing');
      ghGetFile(c).then(function (res) {
        status.textContent = t('testOk', { repo: c.owner + '/' + c.repo, file: res.sha ? t('fileExists') : t('fileMissing') });
      }).catch(function (e) { status.textContent = syncErrorMessage(e); });
    }

    var fontVal = h('span', { class: 'val font-val' }, S.font + 'px');
    var depthSeg = h('div', { class: 'seg', role: 'group', 'aria-label': t('defaultDepth') },
      ['accessible', 'detailed'].map(function (d) {
        return h('button', {
          type: 'button', 'data-depth': d, 'aria-pressed': S.depth === d ? 'true' : 'false',
          onclick: function () { setDepth(d); }
        }, t(d));
      }));
    var langSeg = h('div', { class: 'seg', role: 'group', 'aria-label': t('language') },
      h('button', { type: 'button', 'aria-pressed': S.lang === 'zh' ? 'true' : 'false', onclick: function () { if (S.lang !== 'zh') { toggleLang(); openSettings(); } } }, '中文'),
      h('button', { type: 'button', 'aria-pressed': S.lang === 'en' ? 'true' : 'false', onclick: function () { if (S.lang !== 'en') { toggleLang(); openSettings(); } } }, 'English'));
    var buildVal = h('span', { class: 'val' }, '—');
    askBuild(function (b) { buildVal.textContent = b || '—'; });

    var card = h('div', { class: 'modal-card' },
      h('div', { class: 'modal-head' },
        h('h2', { id: 'set-title' }, t('settingsTitle')),
        h('button', { type: 'button', class: 'modal-close', 'aria-label': t('close'), onclick: closeModal }, '×')),
      h('section', { class: 'set-section' },
        h('h3', null, t('setSync')),
        h('div', { class: 'field-row' }, field(t('owner'), owner), field(t('repo'), repo)),
        h('div', { class: 'field-row' }, field(t('branch'), branch), field(t('path'), path)),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('token')),
          h('span', { class: 'token-row' }, token, showBtn, clearBtn)),
        h('p', { class: 'set-help' }, t('tokenHelp')),
        h('p', { class: 'set-help' }, h('a', { href: tokenNewUrl(cfg.owner), target: '_blank', rel: 'noopener' }, t('tokenCreate'))),
        status,
        h('div', { class: 'set-actions' },
          h('button', { type: 'button', class: 'btn btn-primary', onclick: save }, t('save')),
          h('button', { type: 'button', class: 'btn', onclick: test }, t('test')),
          h('button', { type: 'button', class: 'btn', onclick: function () { save(); closeModal(); syncNow(); } }, t('syncNow')))),
      h('section', { class: 'set-section' },
        h('h3', null, t('setReading')),
        h('div', { class: 'set-line' }, h('span', null, t('fontSize')),
          h('span', null,
            h('button', { type: 'button', class: 'mini', 'aria-label': t('fontSmaller'), onclick: function () { setFont(S.font - 1); } }, 'A−'),
            ' ', fontVal, ' ',
            h('button', { type: 'button', class: 'mini', 'aria-label': t('fontLarger'), onclick: function () { setFont(S.font + 1); } }, 'A+'))),
        h('div', { class: 'set-line' }, h('span', null, t('defaultDepth')), depthSeg),
        h('div', { class: 'set-line' }, h('span', null, t('language')), langSeg)),
      h('section', { class: 'set-section' },
        h('h3', null, t('setData')),
        h('div', { class: 'set-line' }, h('span', null, t('pendingCount')), h('span', { class: 'val' }, String(getQueue().length))),
        h('div', { class: 'set-line' }, h('span', null, t('lastSync')), h('span', { class: 'val' }, fmtDateTime(store.get(KEYS.lastSync, '')))),
        h('div', { class: 'set-line' }, h('span', null, t('dataUpdated')), h('span', { class: 'val' }, S.index ? fmtDateTime(S.index.updated_at) : '—')),
        h('div', { class: 'set-line' }, h('span', null, t('offlineBuild')), buildVal),
        h('div', { class: 'set-actions' },
          h('button', {
            type: 'button', class: 'btn btn-danger', onclick: function () {
              if (window.confirm(t('clearReadConfirm'))) { store.del(KEYS.read); toast(t('readCleared')); renderRoute({ restore: true }); }
            }
          }, t('clearRead')))),
      removedSection()
    );
    presentModal(card, { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'set-title' });
  }

  // 「已删除的文章（N）」: the removed articles the site data still has, newest removal first, each with 「恢复」.
  function removedSection() {
    var m = removedMap();
    var ids = Object.keys(m).filter(function (id) { return m[id] && m[id].on && inData(id); });
    if (!ids.length) { return null; }
    ids.sort(function (x, y) { var a = String(m[x].ts || ''), b = String(m[y].ts || ''); return a < b ? 1 : (a > b ? -1 : 0); });
    var sec = h('section', { class: 'set-section set-removed' }, h('h3', null, t('removedList', { n: ids.length })));
    ids.forEach(function (id) {
      var c = S.cat[id] || S.byId[id];
      sec.appendChild(h('div', { class: 'removed-row', 'data-id': id },
        h('span', { class: 'removed-title' }, titleOf(c) || m[id].title || id),
        h('span', { class: 'removed-date' }, fmtDateShort(c.date || m[id].date)),
        h('button', {
          type: 'button', class: 'mini', onclick: function () {
            restoreArticle(id);
            var fresh = removedSection();
            if (sec.parentNode) { if (fresh) { sec.parentNode.replaceChild(fresh, sec); } else { sec.parentNode.removeChild(sec); } }
          }
        }, t('restore'))));
    });
    return sec;
  }

  // ------------------------------------------------------------------ routing

  function parseRoute() {
    var hash = location.hash || '#/', m;
    if ((m = /^#\/a\/([^?#]+)/.exec(hash))) {
      var id;
      try { id = decodeURIComponent(m[1]); } catch (e) { id = m[1]; }
      return { name: 'article', id: id };
    }
    if (/^#\/archive/.test(hash)) { return { name: 'archive' }; }
    if (/^#\/favou?rites/.test(hash)) { return { name: 'favorites' }; }
    return { name: 'home' };
  }

  function renderRoute(opts) {
    opts = opts || {};
    var r = parseRoute();
    S.route = r;
    S.routeKey = r.name === 'article' ? null : (location.hash || '#/');
    var favLink = $('.tool-fav');
    if (favLink) {
      if (r.name === 'favorites') { favLink.setAttribute('aria-current', 'page'); } else { favLink.removeAttribute('aria-current'); }
    }
    if (r.name !== 'article') {
      S.current = null;
      S.lastList = location.hash || '#/';
      document.title = S.lang === 'en' ? 'Between Stations · 两站之间' : '两站之间 · Between Stations';
    }
    if (!S.index) { return; }
    try {
      if (r.name === 'article') { viewArticle(r.id); return; }
      if (r.name === 'archive') { viewArchive(); }
      else if (r.name === 'favorites') { viewFavorites(); }
      else { viewHome(); }
      var key = location.hash || '#/';
      if (opts.restore !== false && scrollMem[key] != null) { window.scrollTo(0, scrollMem[key]); }
      else if (!opts.keepScroll) { window.scrollTo(0, 0); }
    } catch (err) {
      showLoadError(err, function () { renderRoute(); });
    }
  }

  function onHashChange() {
    if (S.routeKey) { scrollMem[S.routeKey] = window.pageYOffset; }
    closeModal();
    renderRoute({ restore: true });
  }

  // ------------------------------------------------------------------ errors

  function showLoadError(err, retry) {
    var offline = navigator.onLine === false || (err && err.name === 'TypeError');
    mount(h('div', { class: 'notice' },
      h('h2', null, t('loadFailTitle')),
      h('p', null, offline ? t('offlineFirst') : t('loadFailBody')),
      err && err.message && !offline ? h('p', { class: 'evidence' }, String(err.message).slice(0, 160)) : null,
      h('button', { type: 'button', class: 'btn btn-primary', onclick: function () { (retry || boot)(); } }, t('retry'))));
  }

  // ------------------------------------------------------------------ service worker

  function onDataUpdated() {
    loadIndex().then(function () {
      updateColophon();
      var r = S.route && S.route.name;
      if (r === 'home' || r === 'archive' || r === 'favorites') {
        renderRoute({ keepScroll: true, restore: false });
        toast(t('updatedRefreshed'), { ms: 2200 });
      } else {
        toast(t('newArticles'), { action: t('show'), onAction: function () { location.hash = '#/'; }, ms: 8000 });
      }
      if (!settleExtra()) { announceExtra(); }
      idle(warmShards);
    }).catch(function () { /* keep showing what we have */ });
  }

  function registerSW() {
    if (!('serviceWorker' in navigator)) { return; }
    var hadController = !!navigator.serviceWorker.controller;
    navigator.serviceWorker.addEventListener('message', function (ev) {
      var d = ev.data || {};
      if (d.type === 'DATA_UPDATED') { onDataUpdated(); }
    });
    navigator.serviceWorker.addEventListener('controllerchange', function () {
      if (hadController) {
        toast(t('appUpdated'), { action: t('reload'), onAction: function () { window.location.reload(); }, ms: 0 });
      }
      hadController = true;
      idle(warmShards);
    });
    function reg() {
      navigator.serviceWorker.register('sw.js', { updateViaCache: 'none' }).then(function (r) {
        S.swReg = r;
      }).catch(function () { /* offline-first still works from HTTP cache */ });
    }
    if (document.readyState === 'complete') { reg(); } else { window.addEventListener('load', reg); }
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible' && S.swReg && navigator.onLine !== false) {
        try { S.swReg.update(); } catch (e) { /* ignore */ }
      }
    });
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible') { var x = getExtra(); if (x && x.state === 'running') { scheduleExtraPoll(800); } }
    });
  }

  // ------------------------------------------------------------------ boot

  function bindChrome() {
    document.addEventListener('click', function (ev) {
      var el = ev.target && ev.target.closest ? ev.target.closest('[data-action],[data-filter]') : null;
      if (!el || (S.modal && S.modal.contains(el))) { return; }
      var f = el.getAttribute('data-filter');
      if (f) { setFilter(f); return; }
      var act = el.getAttribute('data-action');
      if (act === 'lang') { toggleLang(); }
      else if (act === 'theme') { cycleTheme(); }
      else if (act === 'sync') { syncNow(); }
      else if (act === 'settings') { openSettings(); }
      else if (act === 'random') { drawRandom(); }
    });
    var skip = $('.skip');
    if (skip) {
      skip.addEventListener('click', function (ev) { ev.preventDefault(); var m = $('#main'); if (m) { m.focus(); } });
    }
    window.addEventListener('hashchange', onHashChange);
    window.addEventListener('online', updateSyncBadge);
    window.addEventListener('online', function () { if (getRemQueue().length) { scheduleAutoSync(2500); } });
    if (window.matchMedia) {
      var mq = window.matchMedia('(prefers-color-scheme: dark)');
      var onScheme = function () { if (S.theme === 'auto') { applyTheme(); } };
      if (mq.addEventListener) { mq.addEventListener('change', onScheme); } else if (mq.addListener) { mq.addListener(onScheme); }
    }
  }

  function boot() {
    mount(h('div', { class: 'skeleton' }, t('loading')));
    loadIndex().then(function () {
      queueOldFavorites();
      updateColophon();
      renderRoute({ restore: true });
      resumeExtra();
      if (getRemQueue().length) { scheduleAutoSync(4000); }     // a removal made offline, or just before closing
      idle(warmShards);
    }).catch(function (err) {
      showLoadError(err, boot);
    });
  }

  try {
    if ('scrollRestoration' in history) { history.scrollRestoration = 'manual'; }
  } catch (e) { /* ignore */ }

  applyTheme();
  applyLang();
  applyFont();
  updateHeader();
  bindChrome();
  registerSW();
  boot();

  window.addEventListener('unhandledrejection', function (ev) {
    if (window.console && console.warn) { console.warn('[between-stations]', ev && ev.reason); }
  });

  // Small hook for tests and debugging (no secrets exposed).
  window.BetweenStations = {
    state: function () {
      return { lang: S.lang, depth: S.depth, theme: S.theme, filter: S.filter, route: S.route, queue: getQueue().length,
        favQueue: getFavQueue().length, removedQueue: getRemQueue().length };
    },
    sync: syncNow,
    random: drawRandom,
    pollExtra: pollExtra
  };
})();
