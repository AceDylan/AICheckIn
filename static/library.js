/* 收藏库扩展：稍后看、阅读、多选整理、回收站、标签、体检、在线监测、订阅、搜索直达、归类规则、书签文件。
 *
 * 在页面主脚本之前加载，只往外露一个 HubLib；页面那边一律写 globalThis.HubLib?.xxx()，这个文件没取到时
 * 收藏库照常能用，只是没有这些功能。反过来，这里用到的 $ / STATE / toast / linkApi 等都是主脚本里的，调用时才去取。
 *
 * 数据：STATE.library（/api/configs 带来，接口：hub_library.py）。没解锁时它只有 { locked: true }，
 * 这时 ready() 为假，所有入口都不出现。
 * 安全：正文、订阅标题、标签都是别人写的字，一律 escapeHtml；网址先过 safeUrl。
 */
globalThis.HubLib = (() => {
  'use strict';
  const S = () => STATE.library || { locked: true };
  const list = (name) => (Array.isArray(S()[name]) ? S()[name] : []);
  const e = (text) => escapeHtml(text);
  const extra = (id) => (S().extras || {})[id] || {};
  const noteText = (id) => extra(id).note || '';
  const findLink = (id) => {
    for (const g of libGroups()) for (const l of g.links || []) if (l.id === id) return { g, l };
    return null;
  };
  const allLinks = () => libGroups().flatMap(g => (g.links || []).map(l => ({ g, l })));
  // 能不能用：数据到了、有编辑权限、没锁着。library.json 读坏时也算能用——工具窗口里会说清楚怎么恢复。
  function ready() { return STATE_LOADED && canEdit() && !libraryLocked() && S().locked === false; }
  function hostKey(url) { return siteHost(url).toLowerCase(); }

  // 所有写操作走这里：成功后 linkApi 已经把 STATE 换成最新的；失败弹出原因，返回 null。
  async function call(url, method, body) {
    let data;
    try { data = await linkApi(url, method, body); }
    catch (err) { toast('网络错误：' + err.message, 'err'); return null; }
    if (!data || !data.ok) { toast((data && data.error) || '操作失败', 'err'); return null; }
    return data;
  }
  // 重画跟着数据走的地方。阅读窗口、工具窗口开着时也一并更新。
  function redraw() {
    renderLibrary();
    if (!$('toolModal').classList.contains('show')) return;
    if (TOOL.data.items) TOOL.data.items = readRows();   // 规则 / 直达填到一半时别处触发重画：先把框里的字收回来
    renderTool();
  }
  // 整块重画会把焦点弄丢。清单里按完一颗按钮（看完了、删除），焦点落到同一位置那一条的同一颗按钮上，键盘能接着往下处理。
  function keepFocus(box, rowSelector, button, draw) {
    const a = document.activeElement, row = a && box.contains(a) ? a.closest(rowSelector) : null;
    const at = row ? [...box.querySelectorAll(rowSelector)].indexOf(row) : -1, name = row && button(a);
    draw();
    if (at < 0) return;
    const rows = box.querySelectorAll(rowSelector), next = rows[Math.min(at, rows.length - 1)];
    const target = next && ([...next.querySelectorAll('button, a')].find(b => button(b) === name) || next.querySelector('button, a'));
    if (target) target.focus({ preventScroll: true });
  }

  // ===== 稍后看 =====
  const LATER = { tab: 'unread', hits: [], hitsFor: '', timer: 0 };
  const unread = () => list('later').filter(i => !i.read_at);
  const laterTitle = (i) => i.title || siteHost(i.url);
  const laterItem = (id) => list('later').find(i => i.id === id);
  const minutesText = (n) => (n ? `约 ${n} 分钟` : '');

  async function addLater(url, title) {
    if (!guardAdmin()) return false;
    const data = await call('/api/later', 'POST', { url, title: title || '' });
    if (!data) return false;
    redraw();
    toastAction(data.again ? '已经在稍后看里了，挪到了最前面' : '已放进稍后看', '去看看', () => { switchView('bookmarks'); openLibPage('@later'); }, 5000);
    // 标题和正文是服务端随后去取的：过几秒悄悄对一次，不用自己刷新。
    if (!data.again) setTimeout(() => { if (LIB.page === '@later' && !document.querySelector('.modal-mask.show')) loadConfigs({ quiet: true }); }, 6000);
    return true;
  }
  function laterLink(lid) { const hit = findLink(lid); if (hit) addLater(hit.l.url, hit.l.name); }

  async function setRead(id, read) {
    if (!await call('/api/later/' + id, 'PUT', { read })) return;
    redraw();
    if (READER.laterId === id) paintReaderFoot();
  }
  async function removeLater(id) {
    if (!guardAdmin()) return;
    await undoableDelete(() => {
      const items = list('later'), at = items.findIndex(i => i.id === id);
      if (at < 0) return null;
      const item = items[at], back = () => { list('later').splice(Math.min(at, list('later').length), 0, item); renderLibrary(); };
      return {
        message: `已从稍后看删除「${laterTitle(item).slice(0, 30)}」`,
        removeLocal: () => { items.splice(at, 1); renderLibrary(); },
        restoreLocal: back,
        commit: (keepalive) => sendDelete('/api/later/' + id, keepalive),
        after: (ok) => { if (!ok) back(); },
      };
    });
  }
  // 收进分组：打开「添加网址」预填好，保存后这一条从稍后看里拿走，存下的正文跟过去（见 saveLinkExtra）。
  function keepLater(id) {
    const item = laterItem(id);
    if (!item) return;
    closeReader();
    if (openLinkModal((libGroups()[0] || {}).id, null, 'single') === false) return;
    $('lk_url').value = item.url;
    $('lk_name').value = laterTitle(item).slice(0, 60);
    $('lk_desc').value = item.desc || '';
    FORM.promote = id;
    refreshDupHint();
    focusDialogField($('linkModal'), $('lk_group'), true);
  }
  function openLater(id) {
    const item = laterItem(id);
    if (!item) return;
    if (item.has_text) openReader({ id, laterId: id, url: item.url, title: laterTitle(item) });
    else openUrl(item.url);
  }

  function laterRowHtml(i, snippet) {
    const id = e(i.id), title = e(laterTitle(i));
    const facts = [e(siteHost(i.url)), i.has_text ? minutesText(i.minutes) || '存有正文' : '', `<span title="${e(i.added_at)}">${agoText(i.added_at)}放进来</span>`].filter(Boolean).join(' · ');
    return `<article class="later-row${i.read_at ? ' is-read' : ''}" data-later-id="${id}" style="--hue:${hueOf(siteHost(i.url))}">
      <button type="button" class="later-check" data-later-act="read" aria-pressed="${!!i.read_at}" title="${i.read_at ? '标回没看' : '看完了'}" aria-label="${i.read_at ? '标回没看' : '看完了'}：${title}">${icon('tick')}</button>
      <button type="button" class="later-main" data-later-act="open" title="${i.has_text ? '读存下来的正文' : '打开原网页'}">
        ${siteAvatarHtml(laterTitle(i), i.url, 'link-avatar')}
        <span class="later-text"><span class="later-title">${title}</span><span class="later-sub">${facts}</span>${
          snippet || i.desc ? `<span class="later-desc">${e(snippet || i.desc)}</span>` : ''}</span>
      </button>
      <span class="later-tools">
        <a class="icon-btn" href="${e(safeUrl(i.url) || '#')}" ${linkTargetAttrs()} title="打开原网页" aria-label="打开原网页：${title}">${icon('link')}</a>
        <button type="button" class="icon-btn" data-later-act="keep" title="收进分组" aria-label="收进分组：${title}">${icon('folder')}</button>
        <button type="button" class="icon-btn danger" data-later-act="delete" title="删除" aria-label="删除：${title}">${icon('trash')}</button>
      </span>
    </article>`;
  }
  function textHitHtml(h) {
    return `<article class="later-row is-hit" data-text-id="${e(h.id)}" style="--hue:${hueOf(siteHost(h.url))}">
      <button type="button" class="later-main" data-later-act="hit" title="读存下来的正文">${siteAvatarHtml(h.title, h.url, 'link-avatar')}
        <span class="later-text"><span class="later-title">${e(h.title || siteHost(h.url))}</span><span class="later-sub">${e(siteHost(h.url))} · 收藏里存的正文</span><span class="later-desc">${e(h.snippet)}</span></span></button></article>`;
  }
  function renderLater() { keepFocus($('laterList'), '.later-row', b => b.dataset.laterAct || 'link', drawLater); }
  function drawLater() {
    const query = ($('bmSearch').value || '').trim(), low = query.toLowerCase();
    const items = list('later'), read = items.filter(i => i.read_at).length;
    $('laterTabs').querySelectorAll('[data-later-tab]').forEach(b => {
      const on = !query && b.dataset.laterTab === LATER.tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-checked', String(on));
      b.textContent = b.dataset.laterTab === 'unread' ? `没看的 ${items.length - read}` : `看过的 ${read}`;
    });
    $('laterClear').hidden = !read || LATER.tab !== 'read' || !!query;
    let shown = items.filter(i => (LATER.tab === 'read') === !!i.read_at), extraHits = '';
    if (query) {
      const { words } = searchTerms(low), hits = LATER.hitsFor === query ? LATER.hits : [];
      const byText = new Map(hits.map(h => [h.id, h.snippet]));
      shown = items.filter(i => { const t = `${laterTitle(i)} ${i.url} ${i.desc}`.toLowerCase(); return byText.has(i.id) || words.every(w => t.includes(w)); });
      extraHits = hits.filter(h => !laterItem(h.id)).map(textHitHtml).join('');
      if (LATER.hitsFor !== query) searchSaved(query);
      $('bmVisibleCount').textContent = `${shown.length + (extraHits ? hits.filter(h => !laterItem(h.id)).length : 0)} 条`;
      $('laterList').innerHTML = shown.map(i => laterRowHtml(i, byText.get(i.id))).join('') + extraHits;
    } else {
      $('bmVisibleCount').textContent = `${items.length} 条`;
      $('laterList').innerHTML = shown.map(i => laterRowHtml(i)).join('');
    }
    if (shown.length || extraHits) hideEmpty($('laterEmpty'));
    else if (query) showEmpty($('laterEmpty'), { icon: 'search', title: '没有找到', text: '标题、网址和存下的正文里都没有这几个字。' });
    else if (LATER.tab === 'read') showEmpty($('laterEmpty'), { icon: 'later', title: '还没有看过的', text: '点一条左边的勾，或者读完正文后点「看完了」。' });
    else showEmpty($('laterEmpty'), { icon: 'later', title: items.length ? '都看完了' : '先放着，晚点再看', text: '网址可以在上面粘贴，也可以从手机的「分享」菜单、搜索框、任意收藏的「···」菜单放进来。' });
    pumpFavicons();
  }
  function searchSaved(query) {
    clearTimeout(LATER.timer);
    LATER.timer = setTimeout(async () => {
      const resp = await fetch('/api/pages/search?q=' + encodeURIComponent(query), { headers: adminHeaders() }).then(r => r.json()).catch(() => null);
      if (($('bmSearch').value || '').trim() !== query) return;
      LATER.hits = (resp && resp.hits) || [];
      LATER.hitsFor = query;
      if (LIB.page === '@later') renderLater();
    }, 300);
  }
  function searchTexts(query) {
    switchView('bookmarks');
    openLibPage('@later');
    $('bmSearch').value = query;
    renderLater();
  }
  function hasTexts() { return ready() && (list('texts').length > 0 || list('later').some(i => i.has_text)); }

  // ===== 阅读 =====
  const READER = { id: '', laterId: '', url: '', title: '', busy: false };
  const READER_SIZES = ['s', 'm', 'l', 'xl'];
  function readerSize() { return readPref('bh_reader', READER_SIZES, 'm'); }
  function stepReaderSize(step) {
    const at = READER_SIZES.indexOf(readerSize()), next = READER_SIZES[Math.max(0, Math.min(READER_SIZES.length - 1, at + step))];
    writePref('bh_reader', next);
    paintReaderSize();
  }
  function paintReaderSize() {
    const size = readerSize();
    $('readerModal').dataset.size = size;
    $('readerSmaller').disabled = size === READER_SIZES[0];
    $('readerBigger').disabled = size === READER_SIZES[READER_SIZES.length - 1];
  }
  // 纯文字 → 页面：每一段都转义，段内的换行变成 <br>；连着的列表项收进同一个 <ul>。
  function blocksHtml(blocks) {
    const out = [];
    let inList = false;
    for (const b of Array.isArray(blocks) ? blocks : []) {
      const text = e(b && b.x);
      if (!text) continue;
      const item = b.t === 'li';
      if (item !== inList) { out.push(item ? '<ul>' : '</ul>'); inList = item; }
      out.push(item ? `<li>${text.replace(/\n/g, '<br>')}</li>` : b.t === 'h2' ? `<h2>${text}</h2>` : b.t === 'h3' ? `<h3>${text}</h3>`
        : b.t === 'pre' ? `<pre>${text}</pre>` : b.t === 'quote' ? `<blockquote>${text.replace(/\n/g, '<br>')}</blockquote>` : `<p>${text.replace(/\n/g, '<br>')}</p>`);
    }
    if (inList) out.push('</ul>');
    return out.join('');
  }
  function paintReader(page) {
    $('readerTitle').textContent = page.title || READER.title;
    $('readerMeta').textContent = [page.byline, page.published, minutesText(page.minutes), page.saved_at ? `${agoText(page.saved_at)}存下` : ''].filter(Boolean).join(' · ');
    $('readerText').innerHTML = blocksHtml(page.blocks);
    $('readerRefetch').hidden = false;
  }
  function paintReaderFoot(failed) {
    const item = READER.laterId && laterItem(READER.laterId);
    $('readerFoot').innerHTML = `<a class="btn ghost sm" href="${e(safeUrl(READER.url) || '#')}" ${linkTargetAttrs()}>打开原网页</a>${
      failed && safeUrl(READER.url) ? `<a class="btn ghost sm" href="${e(archiveUrl(READER.url))}" ${linkTargetAttrs()}>看网页存档</a>` : ''}<span class="spacer"></span>`
      + (item ? `<button type="button" class="btn ghost sm" data-reader-act="keep">收进分组</button><button type="button" class="btn sm" data-reader-act="read">${item.read_at ? '标回没看' : '看完了'}</button>` : '');
  }
  function readerMessage(text, busy) {
    $('readerTitle').textContent = READER.title;
    $('readerMeta').textContent = '';
    $('readerText').innerHTML = `<p class="reader-state">${busy ? '<span class="spinner" aria-hidden="true"></span> ' : ''}${e(text)}</p>`;
  }
  async function openReader(o) {
    if (!guardAdmin()) return;
    Object.assign(READER, { id: o.id, laterId: o.laterId || '', url: o.url, title: o.title || siteHost(o.url) });
    $('readerSrc').textContent = siteHost(o.url);
    $('readerRefetch').hidden = true;
    paintReaderSize();
    paintReaderFoot();
    readerMessage('正在打开…', true);
    $('readerModal').classList.add('show');
    $('readerScroll').scrollTop = 0;
    $('readerScroll').focus({ preventScroll: true });
    const data = await fetch('/api/pages/' + encodeURIComponent(o.id), { headers: adminHeaders() }).then(r => r.json()).catch(() => null);
    if (READER.id !== o.id) return;
    if (data && data.ok) paintReader(data.page);
    else if (data && data.missing) captureReader();
    else readerMessage((data && data.error) || '连不上服务器，稍后再试。');
  }
  // 还没存过正文的：现在去取。取不到就说原因，原网页的按钮一直在下面。
  async function captureReader() {
    if (READER.busy) return;
    const id = READER.id;
    READER.busy = true;
    $('readerRefetch').disabled = true;
    readerMessage('正在取正文…', true);
    try {
      const data = await linkApi('/api/pages/' + encodeURIComponent(id), 'POST').catch(() => null);
      if (READER.id !== id) return;
      if (data && data.ok) { paintReader(data.page); paintReaderFoot(); renderLibrary(); }
      else { readerMessage(((data && data.error) || '连不上服务器') + '。可以打开原网页看。'); paintReaderFoot(true); $('readerRefetch').hidden = false; }
    } finally { READER.busy = false; $('readerRefetch').disabled = false; }
  }
  function closeReader() { READER.id = ''; $('readerModal').classList.remove('show'); }
  function readLink(lid) { const hit = findLink(lid); if (hit) openReader({ id: lid, url: hit.l.url, title: hit.l.name }); }

  // ===== 卡片上的标记和菜单项 =====
  const WATCH_WORD = { up: '在线', down: '掉线', '': '还没问过' };
  function watchOf(id) { return (S().watch || {})[id]; }
  function watchTitle(w) {
    return [WATCH_WORD[w.state] || WATCH_WORD[''], w.state === 'up' && w.ms ? `${w.ms} 毫秒` : '', w.state === 'down' && w.code ? `HTTP ${w.code}` : '',
      w.since ? `从 ${w.since.slice(5, 16)} 起` : '', w.at ? `${agoText(w.at)}问的` : ''].filter(Boolean).join(' · ');
  }
  function cardMark(l) {
    const w = watchOf(l.id);
    return w ? `<span class="watch-dot is-${e(w.state || 'unknown')}" role="img" aria-label="${e(WATCH_WORD[w.state] || WATCH_WORD[''])}" title="${e(watchTitle(w))}"></span>` : '';
  }
  function tileMark(l) {
    const w = watchOf(l.id);
    return w && w.state === 'down' ? `<span class="tile-metric is-error" title="${e(watchTitle(w))}"><span class="tile-metric-dot"></span>掉线</span>` : '';
  }
  function cardNote(l) {
    const note = noteText(l.id);
    return note ? `<div class="link-note" title="${e(note)}">${icon('note')}<span>${e(note)}</span></div>` : '';
  }
  function altMenu(l) { return safeUrl(extra(l.id).alt_url) ? `<button onclick="HubLib.openAlt('${e(l.id)}')">打开备用地址</button>` : ''; }
  function openAlt(id) { openUrl(extra(id).alt_url); }
  // 打不开的网址去互联网档案馆找存档：2/ 开头的地址会跳到最近的一份。
  function archiveUrl(url) { return 'https://web.archive.org/web/2/' + url; }
  function openArchive(id) { const hit = findLink(id); if (hit) openUrl(archiveUrl(hit.l.url)); }
  function linkMenu(l) {
    if (!ready()) return '';
    const id = e(l.id);
    return `${altMenu(l)}${linkCheckState(l) ? `<button onclick="HubLib.openArchive('${id}')">看网页存档</button>` : ''}
              <button onclick="HubLib.readLink('${id}')">${list('texts').includes(l.id) ? '读存下的正文' : '读正文并存下'}</button>
              <button onclick="HubLib.laterLink('${id}')">放进稍后看</button>
              <button onclick="HubLib.toggleWatch('${id}')">${watchOf(l.id) ? '停止在线监测' : '监测在线状态'}</button>
              <div class="sep"></div>`;
  }
  async function toggleWatch(id) {
    if (!guardAdmin()) return;
    const on = !watchOf(id);
    if (!await call(`/api/links/${id}/watch`, 'PUT', { on })) return;
    redraw();
    toast(on ? '开始监测，每 5 分钟问一次，掉线会在首页提醒' : '已停止监测', 'ok');
    if (on) setTimeout(() => loadConfigs({ quiet: true }), 5000);   // 第一次的结果
  }
  function noticeHtml() {
    if (!ready()) return '';
    const down = Object.keys(S().watch || {}).filter(id => watchOf(id).state === 'down').map(findLink).filter(Boolean);
    if (!down.length) return '';
    return `<button type="button" class="alert-chip is-error" data-home-watch title="点开看什么时候掉的">${icon('offline')}${down.length === 1 ? `${e(down[0].l.name)} 掉线了` : `${down.length} 个服务掉线`}</button>`;
  }

  // ===== 「添加网址」里的建议、备注、备用地址 =====
  const FORM = { promote: '', touched: false, desc: '', url: '' };
  function fillLinkForm(l) {
    Object.assign(FORM, { promote: '', touched: false, desc: '', url: '', autoTags: '' });
    const x = l ? extra(l.id) : {};
    $('lk_note').value = x.note || '';
    $('lk_alt').value = x.alt_url || '';
    for (const id of ['lk_note', 'lk_alt']) $(id).disabled = !ready();
    $('lk_suggest').hidden = true;
  }
  async function saveLinkExtra(lid) {
    if (!lid || !ready()) return;
    const note = $('lk_note').value.trim(), alt = normalizeUrlInput($('lk_alt').value), was = extra(lid);
    if (note !== (was.note || '') || alt !== (was.alt_url || '')) await call(`/api/links/${lid}/extra`, 'PUT', { note, alt_url: alt });
    const from = FORM.promote;
    FORM.promote = '';
    if (from && laterItem(from)) await call(`/api/later/${from}?kept=${encodeURIComponent(lid)}`, 'DELETE');
  }
  // 归类规则：域名（含子域名）或「域名/路径开头」。几条都对得上时写得最细的那条算数。
  function matchRule(url) {
    let u;
    try { u = new URL(url); } catch (_) { return null; }
    const host = u.hostname.toLowerCase().replace(/^www\./, '') + (u.port ? ':' + u.port : ''), path = u.pathname.toLowerCase();
    return list('rules').filter(r => {
      const m = String(r.match || '').toLowerCase().replace(/^\*\./, ''), cut = m.indexOf('/');
      const h = cut < 0 ? m : m.slice(0, cut), p = cut < 0 ? '' : m.slice(cut);
      return (host === h || host.endsWith('.' + h)) && (!p || path === p || path.startsWith(p + '/'));
    }).sort((a, b) => b.match.length - a.match.length)[0] || null;
  }
  const splitTags = (text) => String(text || '').split(/[,，;；]/).map(t => t.trim()).filter(Boolean);
  function mostUsed(values) {
    const counts = new Map();
    for (const v of values) {                // AI 和 ai 算同一个，写法用先见到的
      const key = String(v).toLowerCase(), was = counts.get(key) || { v, n: 0 };
      was.n++;
      counts.set(key, was);
    }
    return [...counts.values()].sort((a, b) => b.n - a.n).map(x => x.v);
  }
  // 同一个网站以前放在哪个分组、用过哪些标签：直接拿来当建议。规则命中的（自己写的）直接填上，其余点一下才用。
  function suggest(desc) {
    const box = $('lk_suggest');
    if (typeof desc === 'string') FORM.desc = desc;
    const url = looksLikeUrl(normalizeUrlInput($('lk_url').value));
    if (!ready() || !url || linkEdit.lid || linkEdit.mode === 'bulk') { box.hidden = true; return; }
    if (FORM.url && FORM.url !== url && typeof desc !== 'string') FORM.desc = '';
    const fresh = FORM.url !== url;
    FORM.url = url;
    const rule = matchRule(url), group = $('lk_group'), tags = $('lk_tags'), parts = [];
    if (rule && fresh) {
      // 站在某个分组里点的添加，就是想放这个分组：规则只当建议。
      if (findGroup(rule.group) && !FORM.touched && !findGroup(LIB.page)) group.value = rule.group;
      if (rule.tags.length && (!tags.value.trim() || tags.value === FORM.autoTags)) { tags.value = FORM.autoTags = rule.tags.join(', '); $('lk_more').open = true; }
    }
    const peers = allLinks().filter(({ l }) => hostKey(l.url) === hostKey(url));
    const target = (rule && findGroup(rule.group)) || findGroup(mostUsed(peers.map(p => p.g.id))[0]);
    if (target && target.id !== group.value) parts.push(`<button type="button" data-suggest-group="${e(target.id)}">放进「${e(target.name)}」</button>`);
    const have = new Set(splitTags(tags.value).map(t => t.toLowerCase()));
    for (const t of mostUsed((rule ? rule.tags : []).concat(peers.flatMap(p => p.l.tags || []))).filter(t => !have.has(t.toLowerCase())).slice(0, 5)) {
      parts.push(`<button type="button" data-suggest-tag="${e(t)}">＃${e(t)}</button>`);
    }
    if (FORM.desc && !$('lk_desc').value.trim()) parts.push(`<button type="button" class="is-desc" data-suggest-desc title="${e(FORM.desc)}">用网页描述：${e(FORM.desc)}</button>`);
    box.hidden = !parts.length;
    box.innerHTML = parts.length ? `<span>${peers.length ? '这个网站收过' : '建议'}</span>` + parts.join('') : '';
  }
  function onSuggestClick(ev) {
    const b = ev.target.closest('button');
    if (!b) return;
    if (b.dataset.suggestGroup) { $('lk_group').value = b.dataset.suggestGroup; FORM.touched = true; }
    else if (b.dataset.suggestTag) { const now = splitTags($('lk_tags').value); $('lk_tags').value = now.concat(b.dataset.suggestTag).join(', '); $('lk_more').open = true; }
    else if (b.dataset.suggestDesc !== undefined) { $('lk_desc').value = FORM.desc.slice(0, 160); $('lk_more').open = true; }
    suggest();
  }

  // ===== 搜索直达 =====
  // 「关键词 + 空格 + 要搜的」才算；只打关键词不算，免得抢了正常搜索。
  function keywordRow(text) {
    const m = /^(\S{1,12})\s+(\S.*)$/.exec(String(text || '').trim());
    const hit = m && ready() && list('keywords').find(k => k.key === m[1].toLowerCase());
    return hit && safeUrl(hit.url) ? { type: 'jump', name: hit.name, url: hit.url, query: m[2] } : null;
  }

  // ===== 多选整理 =====
  const PICK = { on: false, page: '', ids: new Set(), last: '', tagging: false };
  function onGroupPage() { return ready() && currentViewName() === 'bookmarks' && !!findGroup(LIB.page); }
  function syncGroupTools() {
    if (PICK.on && (PICK.page !== LIB.page || !onGroupPage())) stopPick();
    const g = findGroup(LIB.page), show = ready() && !!g && (g.links || []).length > 1;
    $('pickStart').hidden = !show;
    $('groupSort').hidden = !show;
    document.querySelectorAll('#libMore [data-needs-links]').forEach(b => { b.hidden = !show; });
    $('pickStart').textContent = PICK.on ? '退出多选' : '多选';
    $('pickStart').setAttribute('aria-pressed', String(PICK.on));
  }
  function startPick(id) {
    if (!guardAdmin() || !findGroup(LIB.page)) return;
    if (LIB.organizing) LIB.organizing = '';
    Object.assign(PICK, { on: true, page: LIB.page, ids: new Set(id ? [id] : []), last: id || '', tagging: false });
    renderLinks();
    syncGroupTools();
  }
  function stopPick() {
    if (!PICK.on) return;
    Object.assign(PICK, { on: false, page: '', last: '', tagging: false });
    PICK.ids.clear();
    $('pickBar').hidden = true;
    document.body.classList.remove('is-picking');
    if (findGroup(LIB.page)) renderLinks();
    syncGroupTools();
  }
  const pickCards = () => Array.from($('linkList').querySelectorAll('[data-link-id]'));
  function paintPicks() {
    document.body.classList.toggle('is-picking', PICK.on);
    $('pickBar').hidden = !PICK.on;
    if (!PICK.on) return;
    const alive = new Set(((findGroup(PICK.page) || {}).links || []).map(l => l.id));
    if (!alive.size) return stopPick();   // 移空、删空了就没什么好选的了
    for (const id of [...PICK.ids]) if (!alive.has(id)) PICK.ids.delete(id);
    for (const card of pickCards()) {
      const on = PICK.ids.has(card.dataset.linkId), face = card.querySelector('.link-main, .tile-link');
      card.classList.toggle('is-picked', on);
      if (face) { face.setAttribute('role', 'checkbox'); face.setAttribute('aria-checked', String(on)); }
    }
    paintPickBar();
  }
  function paintPickBar() {
    const n = PICK.ids.size, none = n ? '' : ' disabled', focused = $('pickBar').contains(document.activeElement) ? document.activeElement.dataset.pick : '';
    const others = libGroups().filter(g => g.id !== PICK.page);
    const picked = ((findGroup(PICK.page) || {}).links || []).filter(l => PICK.ids.has(l.id)), allHome = n > 0 && picked.every(l => l.show_on_home);
    const cards = pickCards(), all = cards.length > 0 && cards.every(c => PICK.ids.has(c.dataset.linkId));
    $('pickBar').innerHTML = PICK.tagging
      ? `<form class="pick-tags" data-pick-form><label class="sr-only" for="pickTags">给选中的 ${n} 条加标签</label><input class="input" id="pickTags" autocomplete="off" placeholder="要加的标签，逗号隔开；前面写 - 表示去掉" maxlength="160"><button type="submit" class="btn sm">好</button><button type="button" class="btn ghost sm" data-pick="untag">返回</button></form>`
      : `<b class="pick-count" aria-live="polite">${n ? `选中 ${n} 条` : '点一下要选的网址'}</b>
        <span class="pick-acts"><button type="button" class="btn ghost sm" data-pick="all">${all ? '全不选' : '全选'}</button>
        ${others.length ? `<select class="input" id="pickMove" aria-label="移动到"${none}><option value="">移动到…</option>${others.map(g => `<option value="${e(g.id)}">${e(g.name)}</option>`).join('')}</select>` : ''}
        <button type="button" class="btn ghost sm" data-pick="tag"${none}>标签</button>
        <button type="button" class="btn ghost sm" data-pick="home"${none}>${allHome ? '从首页移除' : '放上首页'}</button>
        <button type="button" class="btn ghost sm" data-pick="open"${none}>全部打开</button>
        <button type="button" class="btn ghost sm" data-pick="copy"${none}>复制网址</button>
        <button type="button" class="btn danger sm" data-pick="delete"${none}>删除</button></span>
        <button type="button" class="btn sm" data-pick="done">完成</button>`;
    // 整条重画会把焦点弄丢：键盘用的人按完「全选」还停在原来的按钮上。
    if (PICK.tagging) $('pickTags').focus();
    else if (focused) ($('pickBar').querySelector(`[data-pick="${focused === 'untag' ? 'tag' : focused}"]:not(:disabled)`) || $('pickBar').querySelector('[data-pick="done"]')).focus();
  }
  function togglePick(id, range) {
    const ids = pickCards().map(c => c.dataset.linkId), a = ids.indexOf(PICK.last), b = ids.indexOf(id);
    if (range && a >= 0 && b >= 0) ids.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => PICK.ids.add(x));
    else if (PICK.ids.has(id)) PICK.ids.delete(id); else PICK.ids.add(id);
    PICK.last = id;
    paintPicks();
  }
  const pickItems = () => [...PICK.ids].map(id => ({ group: PICK.page, id }));
  async function pickAct(act) {
    const items = pickItems(), links = ((findGroup(PICK.page) || {}).links || []).filter(l => PICK.ids.has(l.id));
    if (act === 'done') return stopPick();
    if (act === 'all') {
      const cards = pickCards(), all = cards.every(c => PICK.ids.has(c.dataset.linkId));
      cards.forEach(c => (all ? PICK.ids.delete(c.dataset.linkId) : PICK.ids.add(c.dataset.linkId)));
      return paintPicks();
    }
    if (act === 'untag') { PICK.tagging = false; return paintPickBar(); }
    if (!items.length) return;
    if (act === 'tag') { PICK.tagging = true; return paintPickBar(); }
    if (act === 'copy') {
      const ok = await copyText(links.map(l => l.url).join('\n'));
      return toast(ok ? `已复制 ${links.length} 个网址` : '复制失败，请检查剪贴板权限', ok ? 'ok' : 'err');
    }
    if (act === 'open') return openMany(links.map(l => l.url));
    if (act === 'home') {
      const on = !links.every(l => l.show_on_home);
      if (!await call('/api/links/batch', 'POST', { op: 'home', on, items })) return;
      redraw();
      return toast(on ? `${items.length} 条已放上首页` : `${items.length} 条已从首页移除`, 'ok');
    }
    if (act === 'delete') {
      const data = await call('/api/links/batch', 'POST', { op: 'delete', items });
      if (!data) return;
      redraw();
      undoTrash(`已删除 ${items.length} 条`, data.trashed);
    }
  }
  function openMany(urls) {
    const some = urls.slice(0, 15);
    let blocked = 0;
    for (const url of some) {
      const win = safeUrl(url) && window.open(url, '_blank');
      if (win) { try { win.opener = null; } catch (_) { /* 跨站后就摸不到了，也就没关系 */ } } else blocked++;
    }
    if (blocked) toast(`浏览器拦住了 ${blocked} 个新标签页：在地址栏右侧允许本站弹出窗口后再点一次`, 'err');
    else if (urls.length > some.length) toast(`一次最多打开 ${some.length} 个，先打开了前面这些`);
  }
  async function moveMany(items, to, done) {
    const before = libGroups().map(g => ({ id: g.id, order: (g.links || []).map(l => l.id) })), target = findGroup(to);
    if (!target || !await call('/api/links/batch', 'POST', { op: 'move', to, items })) return;
    redraw();
    if (done) done();
    const close = toastUndo(`${items.length} 条已移到「${target.name}」`, async () => {
      for (const was of before.filter(b => items.some(i => i.group === b.id))) {
        const mine = items.filter(i => i.group === was.id).map(i => ({ group: to, id: i.id }));
        if (!await call('/api/links/batch', 'POST', { op: 'move', to: was.id, items: mine })) break;
        const now = ((findGroup(was.id) || {}).links || []).map(l => l.id);
        if (now.length === was.order.length && was.order.every(id => now.includes(id))) await call(`/api/link_groups/${was.id}/links/reorder`, 'POST', { order: was.order });
      }
      redraw();
    });
    setTimeout(close, 8000);
  }
  async function tagMany(text) {
    const parts = splitTags(text), add = parts.filter(t => !/^[-－]/.test(t)), remove = parts.filter(t => /^[-－]/.test(t)).map(t => t.slice(1).trim()).filter(Boolean);
    if (!parts.length) return;
    const n = PICK.ids.size;
    if (!await call('/api/links/batch', 'POST', { op: 'tag', add, remove, items: pickItems() })) return;
    PICK.tagging = false;
    redraw();
    toast(`${n} 条的标签已更新`, 'ok');
  }
  function undoTrash(message, ids, after) {
    const close = toastUndo(message + '，在回收站留 30 天', async () => {
      if (!await call('/api/trash/restore', 'POST', { ids })) return;
      redraw();
      if (after) after();
      toast('已恢复', 'ok');
    });
    setTimeout(close, 8000);
  }

  // ===== 分组排序：排一次，写回同一份顺序（旧版本、别的设备看到的也是它） =====
  function sortedOrder(links, by) {
    const rows = links.map((l, i) => ({ l, i })), text = (l) => String(l.name || '');
    const first = new Map();
    rows.forEach(({ l, i }) => { const h = hostKey(l.url); if (!first.has(h)) first.set(h, i); });
    const cmp = by === 'name' ? (a, b) => text(a.l).localeCompare(text(b.l), 'zh-Hans-CN', { numeric: true, sensitivity: 'base' })
      : by === 'recent' ? (a, b) => String(b.l.created_at || '').localeCompare(String(a.l.created_at || ''))
      : (a, b) => first.get(hostKey(a.l.url)) - first.get(hostKey(b.l.url));
    // 置顶的始终在最前：「置顶 = 排在前面」。
    return rows.sort((a, b) => (b.l.pinned ? 1 : 0) - (a.l.pinned ? 1 : 0) || cmp(a, b) || a.i - b.i).map(r => r.l.id);
  }
  async function sortGroup(by) {
    const g = findGroup(LIB.page);
    if (!g || !guardAdmin()) return;
    const before = (g.links || []).map(l => l.id), order = sortedOrder(g.links || [], by);
    if (order.every((id, i) => id === before[i])) { toast('已经是这个顺序了'); return; }
    if (!await call(`/api/link_groups/${g.id}/links/reorder`, 'POST', { order })) return;
    redraw();
    const close = toastUndo('已重新排序', async () => {
      if (await call(`/api/link_groups/${g.id}/links/reorder`, 'POST', { order: before })) redraw();
    });
    setTimeout(close, 8000);
  }

  // ===== 订阅 =====
  const FEEDS = { feeds: [], items: [], at: 0, busy: false, error: '' };
  function takeFeeds(data) { if (data && Array.isArray(data.items)) Object.assign(FEEDS, { feeds: data.feeds, items: data.items, at: Date.now(), error: '' }); }
  async function loadFeeds() {
    if (FEEDS.busy) return;
    FEEDS.busy = true;
    try {
      const data = await linkApi('/api/feeds').catch(() => null);
      if (data && data.ok) takeFeeds(data); else { FEEDS.error = (data && data.error) || '没取到，稍后再看'; FEEDS.at = Date.now(); }
    } finally { FEEDS.busy = false; }
    renderDeck();
  }
  const feedName = (id) => (FEEDS.feeds.find(f => f.id === id) || {}).title || '';
  function whenText(seconds) {
    const mins = Math.floor((Date.now() / 1000 - seconds) / 60);
    return !seconds ? '' : mins < 60 ? `${Math.max(1, mins)} 分钟前` : mins < 1440 ? `${Math.floor(mins / 60)} 小时前` : mins < 43200 ? `${Math.floor(mins / 1440)} 天前` : new Date(seconds * 1000).toLocaleDateString('zh-CN');
  }
  function lockedDeck(state, name, box) {
    state.hidden = false;
    box.innerHTML = '';
    state.innerHTML = deckLockedHtml(name);
  }
  function renderFeedsDeck() {
    const state = $('feedsState'), box = $('feedsList'), more = $('feedsMore');
    more.hidden = $('feedsRefresh').hidden = true;
    $('deckFeedsMeta').textContent = '';
    if (!ready()) { lockedDeck(state, '订阅', box); return; }
    if (!list('feeds').length) {
      box.innerHTML = '';
      state.hidden = false;
      state.innerHTML = '<span>还没有订阅。</span><button type="button" class="btn ghost sm" data-deck-tool="feeds">添加订阅</button>';
      return;
    }
    if (Date.now() - FEEDS.at > 10 * 60000) loadFeeds();
    const fresh = FEEDS.items.filter(i => i.new).length, shown = FEEDS.items.slice(0, 8);
    $('deckFeedsMeta').textContent = fresh ? `${fresh} 条新的` : '';
    $('feedsRefresh').hidden = false;
    state.hidden = shown.length > 0;
    state.textContent = shown.length ? '' : FEEDS.error || (FEEDS.at ? '订阅里暂时没有内容。' : '正在取…');
    box.innerHTML = shown.map(i => `<li class="read-item${i.new ? ' is-new' : ''}"><a href="${e(safeUrl(i.url) || '#')}" ${linkTargetAttrs()}><span class="read-title">${e(i.title)}</span><span class="read-sub">${e([feedName(i.feed), whenText(i.at)].filter(Boolean).join(' · '))}</span></a><button type="button" class="deck-icon-btn" data-feed-later="${e(i.url)}" data-title="${e(i.title)}" title="放进稍后看" aria-label="放进稍后看：${e(i.title)}">${icon('later')}</button></li>`).join('');
    more.hidden = false;
    more.innerHTML = `${fresh ? '<button type="button" class="deck-link" data-feed-seen>全部标为看过</button>' : ''}<button type="button" class="deck-link" data-deck-tool="feeds">管理订阅</button>`;
  }
  function renderLaterDeck() { keepFocus($('laterDeckList'), '.read-item', b => (b.dataset.deckRead ? 'read' : 'open'), drawLaterDeck); }
  function drawLaterDeck() {
    const state = $('laterDeckState'), box = $('laterDeckList');
    $('deckLaterMeta').textContent = '';
    if (!ready()) { lockedDeck(state, '稍后看', box); return; }
    const items = unread();
    $('deckLaterMeta').textContent = items.length ? `${items.length} 条没看` : '';
    state.hidden = items.length > 0;
    state.innerHTML = items.length ? '' : '<span>没有要看的了。</span>';
    box.innerHTML = items.slice(0, 5).map(i => `<li class="read-item"><button type="button" class="read-open" data-deck-later="${e(i.id)}"><span class="read-title">${e(laterTitle(i))}</span><span class="read-sub">${e([siteHost(i.url), i.has_text ? minutesText(i.minutes) : '', agoText(i.added_at)].filter(Boolean).join(' · '))}</span></button><button type="button" class="deck-icon-btn" data-deck-read="${e(i.id)}" title="看完了" aria-label="看完了：${e(laterTitle(i))}">${icon('tick')}</button></li>`).join('')
      + (items.length > 5 ? `<li class="deck-more"><button type="button" class="deck-link" data-deck-later-all>看全部 ${items.length} 条</button></li>` : '');
  }
  function deckSummary(id) {
    if (!ready()) return '';
    if (id === 'later') return unread().length ? `${unread().length} 条` : '';
    const fresh = FEEDS.items.filter(i => i.new).length;
    return fresh ? `${fresh} 条新的` : '';
  }

  // ===== 工具窗口 =====
  // 一个弹窗装下全部工具：TOOLS 里每一项负责画自己的内容，按钮统一用 data-act，点击在 ACTS 里找处理函数。
  const TOOL = { id: '', data: {} };
  const TOOLS = {
    check: { name: '收藏体检', icon: 'pulse', desc: '全库找打不开的、搬了家的、重复的，一次收拾干净', words: 'check dead broken duplicate 死链 重复 失效 检查 tijian' },
    tags: { name: '标签管理', icon: 'tag', desc: '看全部标签，改名、合并、删除', words: 'tags rename merge 标签 biaoqian' },
    trash: { name: '回收站', icon: 'trash', desc: '删掉的网址和分组留 30 天', words: 'trash restore undo 恢复 删除 huishouzhan' },
    watch: { name: '在线监测', icon: 'server', desc: '点名几个自己的服务，每 5 分钟问一次，掉线在首页提醒', words: 'uptime status monitor 在线 掉线 监测 jiance' },
    rules: { name: '自动归类', icon: 'route', desc: '某个域名的网址，自动放进哪个分组、带上什么标签', words: 'rules auto 规则 归类 guilei' },
    keywords: { name: '搜索直达', icon: 'search', desc: '搜索框里输「gh 关键词」，直接去那个网站里搜', words: 'keyword shortcut search 关键词 直达 zhida' },
    feeds: { name: '订阅', icon: 'feed', desc: '博客和更新日志的 RSS，有新内容显示在首页组件里', words: 'rss atom feed 订阅 dingyue' },
    files: { name: '书签导入 / 导出', icon: 'swap', desc: '和 Chrome、Edge、Firefox、Safari 互相搬书签', words: 'import export html chrome edge firefox safari 浏览器 书签 导入 导出 daoru' },
  };
  function toolsHtml() {
    const count = { trash: S().trash_count || 0, watch: Object.keys(S().watch || {}).length, feeds: list('feeds').length, rules: list('rules').length };
    return Object.entries(TOOLS).map(([id, t]) => `<button type="button" class="tool-card" data-tool="${id}">${icon(t.icon)}<span><b>${e(t.name)}${count[id] ? `<i>${count[id]}</i>` : ''}</b><small>${e(t.desc)}</small></span></button>`).join('');
  }
  function renderSettingsTools() { $('settingsTools').innerHTML = ready() ? toolsHtml() : '<div class="note">解锁后可用。</div>'; }
  function openTool(id) {
    if (!guardAdmin()) return;
    if (!ready()) { toast('收藏还没加载好，稍等一下'); return; }
    TOOL.id = TOOLS[id] ? id : '';
    TOOL.data = {};
    $('toolModal').classList.add('show');
    renderTool();
    // 焦点要先进到窗口里，Tab 才不会跑到后面的页面上；有输入框的工具也不自动弹手机键盘。
    ($('toolBody').querySelector('.tool-card') || $('toolBack')).focus({ preventScroll: true });
    loadTool();
  }
  function toolError(text) { $('toolError').hidden = !text; $('toolError').textContent = text || ''; }
  function renderTool() {
    const t = TOOLS[TOOL.id], view = VIEWS[TOOL.id || 'home'];
    $('toolTitle').textContent = t ? t.name : '收藏库工具';
    $('toolSub').textContent = t ? t.desc : '整理收藏、找回误删的、和浏览器互相搬书签';
    $('toolBack').hidden = !t;
    toolError(S().error ? S().error + '。可以在「系统设置 → 配置恢复」里从备份回退「稍后看与整理」。' : '');
    // 重画会丢焦点：记住焦点在哪颗按钮 / 哪个输入框上，画完放回去；那颗没了（删掉了那一行）就停在内容区。
    const keyOf = (el) => el.dataset.key || (el.dataset.act ? [el.dataset.act, el.dataset.id, el.dataset.tag, el.dataset.ids].join('|') : '');
    const had = document.activeElement && $('toolModal').querySelector('.tool-modal').contains(document.activeElement) ? document.activeElement : null, focus = had && keyOf(had);
    const out = view();
    $('toolBody').innerHTML = out.body;
    $('toolActions').innerHTML = out.actions || '';
    if (had && !had.isConnected) {
      const el = focus && [...$('toolModal').querySelectorAll('[data-key], [data-act]')].find(x => keyOf(x) === focus);
      (el || $('toolBody')).focus({ preventScroll: true });
    }
    pumpFavicons();
  }
  // 打开时要另外取的数据（回收站内容、监测明细、订阅、体检进度）。
  async function loadTool() {
    const id = TOOL.id, url = { trash: '/api/trash', watch: '/api/watch', feeds: '/api/feeds', check: '/api/library/check' }[id];
    if (!url) return;
    const data = await linkApi(url).catch(() => null);
    if (TOOL.id !== id || !$('toolModal').classList.contains('show')) return;
    if (!data || !data.ok) { toolError((data && data.error) || '没取到，稍后再试'); return; }
    TOOL.data = Object.assign(data, { filter: TOOL.data.filter, typed: TOOL.data.typed });   // 取的这会儿已经在框里打的字留着
    if (id === 'feeds') takeFeeds(data);
    if (id === 'check' && data.job.running) pollCheck();
    renderTool();
  }
  const emptyLine = (text) => `<p class="tool-empty">${e(text)}</p>`;
  const linkFace = (l) => `<a class="tool-link" href="${e(safeUrl(l.url) || '#')}" target="_blank" rel="noopener noreferrer">${siteAvatarHtml(l.name, l.url, 'link-avatar omni-avatar', l.icon, linkIconSrc(l))}<span><b>${e(l.name)}</b><small>${e(l.url)}</small></span></a>`;
  const act = (name, label, attrs, cls) => `<button type="button" class="btn ${cls || 'ghost'} xs" data-act="${name}"${attrs || ''}>${label}</button>`;
  const groupOptions = (selected, first) => (first ? `<option value="">${e(first)}</option>` : '') + libGroups().map(g => `<option value="${e(g.id)}"${g.id === selected ? ' selected' : ''}>${e(g.name)}</option>`).join('');

  // ----- 体检 -----
  function checkup() {
    const rows = allLinks(), byKey = new Map();
    // 合并会删掉多余的：#/ 或 #! 开头的是单页应用的不同页面，不算重复（平时的「已收藏过」提示不分这个）。
    const pageKey = (url) => { const key = dedupeKey(url); return key && key + (/#[/!].+$/.exec(url) || [''])[0]; };
    for (const row of rows) { const key = pageKey(row.l.url); if (key) byKey.set(key, (byKey.get(key) || []).concat(row)); }
    return {
      total: rows.filter(r => !r.l.skip_check).length,
      dead: rows.filter(r => linkCheckState(r.l)),
      moved: rows.filter(r => !linkCheckState(r.l) && !r.l.skip_check && safeUrl((r.l.check || {}).to)),
      dups: [...byKey.values()].filter(v => v.length > 1),
    };
  }
  // 几条重复里留哪条：上首页的、置顶的、写得全的、早收的在前。
  function keepOrder(rows) {
    const weight = ({ l }) => (l.show_on_home ? 8 : 0) + (l.pinned ? 4 : 0) + (noteText(l.id) ? 2 : 0) + ((l.tags || []).length || l.desc ? 1 : 0);
    return rows.slice().sort((a, b) => weight(b) - weight(a) || String(a.l.created_at || '9').localeCompare(String(b.l.created_at || '9')));
  }
  const VIEWS = {
    home: () => ({ body: `<div class="tool-grid">${toolsHtml()}</div>` }),
    check() {
      const c = checkup(), job = TOOL.data.job || {}, ref = ({ g, l }) => ` data-group="${e(g.id)}" data-id="${e(l.id)}"`;
      const pct = job.total ? Math.round(job.done / job.total * 100) : 0;
      const head = job.running
        ? `<div class="tool-progress" role="progressbar" aria-valuemin="0" aria-valuemax="${job.total}" aria-valuenow="${job.done}"><i style="width:${pct}%"></i></div><p class="note">正在检查 ${job.done} / ${job.total} 条。可以先关掉这个窗口，它会在后台查完。</p>`
        : `<p class="note">${job.finished_at ? `${agoText(job.finished_at)}查过一遍。` : ''}重复的不用联网，随时都是最新的；打不开和搬了家的，点「开始检查」才会去问。</p>`;
      const dead = c.dead.map(r => `<li>${linkFace(r.l)}<span class="tool-row-acts"><span class="tool-tag is-bad">${e(LINK_CHECK_META[linkCheckState(r.l)].label)}</span><a class="btn ghost xs" href="${e(archiveUrl(r.l.url))}" target="_blank" rel="noopener noreferrer">看存档</a>${act('skip', '不再检查', ref(r))}${act('drop', '删除', ref(r), 'danger')}</span></li>`).join('');
      const moved = c.moved.map(r => `<li>${linkFace(r.l)}<span class="tool-row-acts"><span class="tool-to" title="${e(r.l.check.to)}">→ ${e(r.l.check.to)}</span>${act('move-url', '换成新地址', ref(r), 'soft')}</span></li>`).join('');
      const dups = c.dups.map(rows => {
        const order = keepOrder(rows);
        return `<li class="is-stack">${order.map((r, i) => `<div>${linkFace(r.l)}<span class="tool-tag">${e(r.g.name)}${i ? '' : ' · 留这条'}</span></div>`).join('')}<span class="tool-row-acts">${act('merge', `合并成一条`, ` data-ids="${e(order.map(r => r.g.id + '/' + r.l.id).join(' '))}"`, 'soft')}</span></li>`;
      }).join('');
      const section = (title, n, rows, all, none) => `<section class="tool-section"><h4>${title}<i>${n}</i>${n > 1 && all ? all : ''}</h4>${n ? `<ul class="tool-list">${rows}</ul>` : emptyLine(none)}</section>`;
      return {
        body: head + section('重复的', c.dups.length, dups, act('merge-all', '全部合并'), '没有重复的网址。')
          + section('打不开的', c.dead.length, dead, act('drop-all', '全部删除', '', 'danger'), '没有发现打不开的。')
          + section('搬了家的', c.moved.length, moved, act('move-all', '全部换成新地址'), '没有发现换了地址的。'),
        actions: job.running ? '<button type="button" class="btn ghost sm" data-act="check-stop">停下</button>' : `<button type="button" class="btn sm" data-act="check-start"${c.total ? '' : ' disabled'}>${job.finished_at ? '再查一遍' : '开始检查'}（${c.total} 条）</button>`,
      };
    },
    tags() {
      const counts = new Map();
      for (const { l } of allLinks()) for (const t of l.tags || []) { const k = t.toLowerCase(), was = counts.get(k) || { name: t, n: 0 }; was.n++; counts.set(k, was); }
      const q = (TOOL.data.filter || '').toLowerCase(), rows = [...counts.values()].sort((a, b) => b.n - a.n || a.name.localeCompare(b.name, 'zh-Hans-CN'));
      const shown = rows.filter(t => t.name.toLowerCase().includes(q));
      const row = (t) => (TOOL.data.editing === t.name
        ? `<li><form class="tool-inline" data-form="tag" data-tag="${e(t.name)}"><input class="input" data-key="tag-input" aria-label="${e(t.name)} 的新名字" value="${e(t.name)}" maxlength="20"><button type="submit" class="btn xs">改名</button>${act('tag-cancel', '取消')}</form></li>`
        : `<li><button type="button" class="tool-tagname" data-act="tag-show" data-tag="${e(t.name)}" title="看这些网址"><span class="tag">${e(t.name)}</span><small>${t.n} 条</small></button><span class="tool-row-acts">${act('tag-edit', '改名', ` data-tag="${e(t.name)}"`)}${act('tag-drop', '删除', ` data-tag="${e(t.name)}"`, 'danger')}</span></li>`);
      return { body: `${rows.length > 8 ? `<input class="input tool-filter" data-key="tag-filter" data-filter type="search" placeholder="找标签" aria-label="找标签" value="${e(TOOL.data.filter || '')}">` : ''}<p class="note">改成一个已经有的名字，两个标签就合并了。</p>${shown.length ? `<ul class="tool-list">${shown.map(row).join('')}</ul>` : emptyLine(rows.length ? '没有这个标签。' : '还没有标签。编辑网址时可以加。')}` };
    },
    trash() {
      const rows = TOOL.data.trash;
      if (!rows) return { body: emptyLine('正在取…') };
      const left = (at) => Math.max(1, 30 - Math.floor((Date.now() - new Date(String(at).replace(' ', 'T')).getTime()) / 86400000));
      const row = (t) => `<li><span class="tool-link">${icon(t.kind === 'group' ? 'folder' : 'link')}<span><b>${e(t.kind === 'group' ? `分组「${t.group.name}」` : t.links[0].name)}</b><small>${e(t.kind === 'group' ? `${t.links.length} 条网址` : `${t.links[0].url} · 原来在「${t.group.name}」`)}</small></span></span><span class="tool-row-acts"><small title="${e(t.at)}">还剩 ${left(t.at)} 天</small>${act('restore', '恢复', ` data-id="${e(t.id)}"`, 'soft')}${act('purge', '彻底删除', ` data-id="${e(t.id)}"`, 'danger')}</span></li>`;
      return { body: rows.length ? `<ul class="tool-list">${rows.map(row).join('')}</ul>` : emptyLine('回收站是空的。删掉的网址和分组会在这里留 30 天，能放回原来的位置。'), actions: rows.length > 1 ? '<button type="button" class="btn danger sm" data-act="purge-all">全部彻底删除</button>' : '' };
    },
    watch() {
      const rows = TOOL.data.rows;
      if (!rows) return { body: emptyLine('正在取…') };
      const pct = (v) => (v === null || v === undefined ? '—' : `${v}%`);
      const strip = (days) => days.map(([day, v]) => `<i class="${v === null ? '' : v >= 99.5 ? 'is-up' : v >= 90 ? 'is-shaky' : 'is-down'}" title="${e(day)}${v === null ? '：没有记录' : `：${v}%`}"></i>`).join('');
      const row = (r) => `<li class="is-stack"><div>${linkFace(r)}<span class="tool-row-acts"><span class="tool-tag ${r.state === 'down' ? 'is-bad' : r.state === 'up' ? 'is-good' : ''}">${WATCH_WORD[r.state] || WATCH_WORD['']}</span>${act('unwatch', '停止', ` data-id="${e(r.id)}"`)}</span></div>
        <div class="watch-strip" role="img" aria-label="最近 30 天：在线 ${pct(r.up30)}">${strip(r.days)}</div>
        <small>${[`7 天 ${pct(r.up7)}`, `30 天 ${pct(r.up30)}`, r.ms ? `${r.ms} 毫秒` : r.code ? `HTTP ${r.code}` : '', r.since ? `${WATCH_WORD[r.state]}从 ${r.since.slice(5, 16)} 起` : '', r.at ? `${agoText(r.at)}问的` : ''].filter(Boolean).map(e).join(' · ')}</small></li>`;
      const q = TOOL.data.filter || '', found = q.trim() ? omniSearch(q).filter(x => x.kind === 'link').map(x => allLinks().find(({ l }) => l.url === x.url)).filter(x => x && !watchOf(x.l.id)).slice(0, 5) : [];
      return {
        body: `<input class="input tool-filter" data-key="watch-filter" data-filter type="search" placeholder="搜一条收藏，加进来监测" aria-label="搜一条收藏，加进来监测" value="${e(q)}">
          ${found.length ? `<ul class="tool-list is-pick">${found.map(({ l }) => `<li>${linkFace(l)}<span class="tool-row-acts">${act('watch', '开始监测', ` data-id="${e(l.id)}"`, 'soft')}</span></li>`).join('')}</ul>` : q.trim() ? emptyLine('没有匹配的收藏，或者已经在监测了。') : ''}
          ${rows.length ? `<ul class="tool-list">${rows.map(row).join('')}</ul>` : emptyLine('还没有监测的服务。适合放自己部署的那几个，别的网站不用你操心。')}
          ${S().background === false ? '<p class="note">这台部署关掉了后台任务（GYQD_SCHEDULER=0），不会自动问，只能点下面的按钮。</p>' : ''}`,
        actions: rows.length ? '<button type="button" class="btn ghost sm" data-act="watch-now">现在问一遍</button>' : '',
      };
    },
    rules() {
      const items = TOOL.data.items || (TOOL.data.items = list('rules').map(r => ({ ...r, tags: r.tags.join(', ') })));
      const row = (r, i) => `<div class="tool-form-row" data-row="${i}"><input class="input" data-field="match" data-key="match-${i}" aria-label="域名" placeholder="github.com 或 github.com/某人" value="${e(r.match)}"><select class="input" data-field="group" aria-label="放进分组">${groupOptions(r.group, '不指定分组')}</select><input class="input" data-field="tags" data-key="tags-${i}" aria-label="带上标签" placeholder="标签，逗号隔开" value="${e(r.tags)}">${act('row-drop', '删除', ` data-i="${i}" aria-label="删除这一条"`, 'danger')}</div>`;
      return { body: `<p class="note">添加网址时按这里的规则自动选好分组、填好标签（子域名也算）。没写规则的网站，会按你以前把它放在哪儿给出建议。</p>${items.map(row).join('')}<button type="button" class="btn ghost sm" data-act="row-add">＋ 加一条</button>`, actions: '<button type="button" class="btn sm" data-act="rules-save">保存</button>' };
    },
    keywords() {
      const items = TOOL.data.items || (TOOL.data.items = list('keywords').map(k => ({ ...k })));
      const row = (k, i) => `<div class="tool-form-row is-keyword" data-row="${i}"><input class="input mono" data-field="key" data-key="key-${i}" aria-label="关键词" placeholder="关键词" maxlength="12" value="${e(k.key)}"><input class="input" data-field="name" data-key="name-${i}" aria-label="名称" placeholder="名称" maxlength="20" value="${e(k.name)}"><input class="input mono" data-field="url" data-key="url-${i}" aria-label="搜索网址" placeholder="https://…?q=%s" value="${e(k.url)}">${act('row-drop', '删除', ` data-i="${i}" aria-label="删除这一条"`, 'danger')}</div>`;
      return { body: `<p class="note">首页搜索框和全局搜索里输「关键词 空格 要搜的」，第一行就是去那个网站里搜，直接回车。网址里用 <code>%s</code> 代表要搜的词：在目标网站搜一次，把地址栏里的搜索词换成 %s 就行，自己的服务也可以。</p>${items.map(row).join('')}<button type="button" class="btn ghost sm" data-act="row-add">＋ 加一条</button>`, actions: `${S().keywords_default ? '' : '<button type="button" class="btn ghost sm" data-act="keywords-reset">恢复自带的</button>'}<button type="button" class="btn sm" data-act="keywords-save">保存</button>` };
    },
    feeds() {
      const rows = TOOL.data.feeds || list('feeds');
      const row = (f) => `<li><a class="tool-link" href="${e(safeUrl(f.site || f.url) || '#')}" target="_blank" rel="noopener noreferrer">${siteAvatarHtml(f.title, f.site || f.url, 'link-avatar omni-avatar')}<span><b>${e(f.title)}</b><small>${e(f.error ? `上次没取到：${f.error}` : f.at ? `${agoText(f.at)}取过 · ${f.count} 条` : f.url)}</small></span></a><span class="tool-row-acts">${f.error ? '<span class="tool-tag is-bad">有问题</span>' : ''}${act('feed-drop', '退订', ` data-id="${e(f.id)}"`, 'danger')}</span></li>`;
      const onHome = deckOrder().includes('feeds');
      return { body: `<form class="tool-inline" data-form="feed"><input class="input" data-key="feed-url" name="feed" aria-label="网站或订阅地址" placeholder="填博客首页就行，会自己找订阅地址" inputmode="url" autocomplete="off" value="${e(TOOL.data.typed || '')}"><button type="submit" class="btn sm">订阅</button></form>${rows.length ? `<ul class="tool-list">${rows.map(row).join('')}</ul>` : emptyLine('还没有订阅。GitHub 项目的发布页（…/releases）也能订。')}`, actions: rows.length && !onHome ? '<button type="button" class="btn sm" data-act="feeds-home">在首页显示</button>' : '' };
    },
    files() {
      const f = TOOL.data.folders;
      const row = (x, i) => `<div class="file-row${x.on && x.new ? '' : ' is-off'}"><label><input type="checkbox" data-file-on="${i}"${x.on && x.new ? ' checked' : ''}${x.new ? '' : ' disabled'}><span><b>${e(x.name)}</b><small>${x.new ? `${x.new} 条新的` : '没有新的'}${x.dup ? `，${x.dup} 条已经收过` : ''}${x.sample.length ? ` · ${e(x.sample.join('、').slice(0, 60))}` : ''}</small></span></label><select class="input" data-file-to="${i}" aria-label="${e(x.name)} 放进哪个分组"${x.new ? '' : ' disabled'}><option value="new"${x.to === 'new' ? ' selected' : ''}>新建分组</option>${groupOptions(x.to)}</select></div>`;
      const n = f ? f.filter(x => x.on).reduce((s, x) => s + x.new, 0) : 0;
      return {
        body: `<section class="tool-section"><h4>从浏览器导入</h4><p class="note">在浏览器的书签管理器里选「导出书签」，得到一个 .html 文件，再在这里选它。只添加没收过的，不会动现有的收藏。</p>
          <label class="btn ghost sm" for="bmFile">${icon('inbox')}${f ? '换一个文件…' : '选择文件…'}</label><input type="file" id="bmFile" accept=".html,.htm,text/html" class="sr-only" data-key="bm-file">
          ${f ? `<div class="file-rows">${f.map(row).join('')}</div>${TOOL.data.skipped ? `<p class="note">另有 ${TOOL.data.skipped} 条不是网页地址（书签小工具、浏览器内部页面），收不了。</p>` : ''}` : ''}</section>
          <section class="tool-section"><h4>导出给浏览器</h4><p class="note">每个分组一个文件夹，带上标签和描述，Chrome、Edge、Firefox、Safari 和大多数书签服务都能导入。完整备份请用「签到中心 → 服务配置」里的导出。</p>${act('file-export', '导出书签文件', '', 'ghost')}</section>`,
        actions: f ? `<button type="button" class="btn sm" data-act="file-import"${n ? '' : ' disabled'}>导入 ${n} 条</button>` : '',
      };
    },
  };

  function pollCheck() {
    clearTimeout(TOOL.timer);
    TOOL.timer = setTimeout(async () => {
      const data = await linkApi('/api/library/check').catch(() => null);
      if (data && data.ok && data.job.running) {
        if (TOOL.id === 'check') { TOOL.data = data; renderTool(); }
        if (TOOL.id === 'check' && $('toolModal').classList.contains('show')) pollCheck();
        return;
      }
      const done = await linkApi('/api/library/check?groups=1').catch(() => null);
      if (!done || !done.ok) return;
      if (TOOL.id === 'check') TOOL.data = done;
      redraw();
    }, 1500);
  }
  async function reloadTrash() { TOOL.data = await linkApi('/api/trash').catch(() => ({})); redraw(); }
  const refOf = (el) => ({ group: el.dataset.group, id: el.dataset.id });
  const asItems = (rows) => rows.map(({ g, l }) => ({ group: g.id, id: l.id }));
  async function changeUrl(rows) {
    let n = 0;
    for (const { g, l } of rows) {
      const data = await linkApi(`/api/link_groups/${g.id}/links/${l.id}`, 'PUT', { url: l.check.to }).catch(() => null);
      if (data && data.ok) n++;
    }
    redraw();
    toast(n ? `${n} 条已换成新地址` : '没有换成，稍后再试', n ? 'ok' : 'err');
  }
  async function mergeRows(sets) {
    let n = 0;
    const trashed = [];
    for (const [keep, ...rest] of sets) {
      const data = await linkApi('/api/links/batch', 'POST', { op: 'merge', keep, items: rest }).catch(() => null);
      if (data && data.ok) { n += data.count; trashed.push(...data.trashed); }
    }
    redraw();
    if (n) undoTrash(`合并掉 ${n} 条重复的，标签和备注并到留下的那条`, trashed); else toast('没有合并成，稍后再试', 'err');
  }
  async function dropRows(items) {
    const data = await call('/api/links/batch', 'POST', { op: 'delete', items });
    if (!data) return;
    redraw();
    undoTrash(`已删除 ${items.length} 条`, data.trashed);
  }
  const readRows = () => Array.from($('toolBody').querySelectorAll('[data-row]')).map(row => Object.assign({}, TOOL.data.items[Number(row.dataset.row)],
    Object.fromEntries(Array.from(row.querySelectorAll('[data-field]')).map(f => [f.dataset.field, f.value]))));
  async function saveRows(url, items, done) {
    toolError('');
    const data = await linkApi(url, 'PUT', items).catch((err) => ({ ok: false, error: '网络错误：' + err.message }));
    if (!data.ok) { toolError(data.error || '保存失败'); return; }
    TOOL.data = {};
    delete $('toolModal').dataset.dirty;
    redraw();
    toast(done, 'ok');
  }
  const ACTS = {
    async 'check-start'() { const data = await call('/api/library/check', 'POST'); if (data) { TOOL.data = data; renderTool(); pollCheck(); } },
    async 'check-stop'() { await linkApi('/api/library/check', 'DELETE').catch(() => null); pollCheck(); },
    async skip(b) { const r = refOf(b); if (await call(`/api/link_groups/${r.group}/links/${r.id}`, 'PUT', { skip_check: true })) redraw(); },
    drop: (b) => dropRows([refOf(b)]),
    'drop-all'() { const rows = checkup().dead; if (confirm(`删除这 ${rows.length} 条打不开的网址？会先放进回收站。`)) dropRows(asItems(rows)); },
    'move-url': (b) => changeUrl(checkup().moved.filter(r => r.l.id === b.dataset.id)),
    'move-all': () => changeUrl(checkup().moved),
    merge: (b) => mergeRows([b.dataset.ids.split(' ').map(x => ({ group: x.split('/')[0], id: x.split('/')[1] }))]),
    'merge-all': () => mergeRows(checkup().dups.map(rows => asItems(keepOrder(rows)))),
    'tag-show'(b) { $('toolModal').classList.remove('show'); openOmni('#' + b.dataset.tag); },
    'tag-edit'(b) { TOOL.data.editing = b.dataset.tag; renderTool(); const el = $('toolBody').querySelector('[data-key="tag-input"]'); if (el) { el.focus(); el.select(); } },
    'tag-cancel'() { TOOL.data.editing = ''; renderTool(); },
    async 'tag-drop'(b) {
      if (!confirm(`从所有网址上去掉标签「${b.dataset.tag}」？网址不会删。`)) return;
      const data = await call('/api/tags/rename', 'POST', { from: b.dataset.tag, to: '' });
      if (data) { redraw(); toast(`已从 ${data.count} 条网址上去掉`, 'ok'); }
    },
    async restore(b) { const data = await call('/api/trash/restore', 'POST', { ids: [b.dataset.id] }); if (data) { await reloadTrash(); toast(`已恢复到「${data.restored[0].group}」`, 'ok'); } },
    async purge(b) { if (await call('/api/trash/purge', 'POST', { ids: [b.dataset.id] })) reloadTrash(); },
    async 'purge-all'() { if (confirm('全部彻底删除？这一步不能撤销。') && await call('/api/trash/purge', 'POST', { all: true })) reloadTrash(); },
    async watch(b) { if (await call(`/api/links/${b.dataset.id}/watch`, 'PUT', { on: true })) { TOOL.data.filter = ''; renderLibrary(); await loadTool(); setTimeout(() => { if (TOOL.id === 'watch') loadTool(); }, 6000); } },
    async unwatch(b) { if (await call(`/api/links/${b.dataset.id}/watch`, 'PUT', { on: false })) { renderLibrary(); loadTool(); } },
    async 'watch-now'(b) { b.classList.add('is-loading'); const data = await call('/api/watch', 'POST'); if (data) { TOOL.data = data; redraw(); } else b.classList.remove('is-loading'); },
    'row-add'() { TOOL.data.items = readRows().concat({}); renderTool(); const rows = $('toolBody').querySelectorAll('[data-row]'); rows[rows.length - 1].querySelector('input').focus(); },
    'row-drop'(b) { TOOL.data.items = readRows().filter((_, i) => i !== Number(b.dataset.i)); $('toolModal').dataset.dirty = '1'; renderTool(); },
    'rules-save': () => saveRows('/api/library/rules', { items: readRows().filter(r => r.match.trim()).map(r => ({ ...r, tags: splitTags(r.tags) })) }, '规则已保存'),
    'keywords-save': () => saveRows('/api/library/keywords', { items: readRows().filter(k => k.key.trim() || k.url.trim()) }, '搜索直达已保存'),
    'keywords-reset': () => saveRows('/api/library/keywords', { reset: true }, '已恢复成自带的'),
    async 'feed-drop'(b) { const data = await call('/api/feeds/' + b.dataset.id, 'DELETE'); if (data) { TOOL.data = data; takeFeeds(data); redraw(); } },
    'feeds-home'() { setDeckOn('feeds', true); renderTool(); toast('已放到首页组件里', 'ok'); },
    async 'file-export'() {
      try {
        const resp = await fetch('/api/library/bookmarks.html', { headers: adminHeaders() });
        if (!resp.ok) throw new Error((await resp.json()).error || '导出失败');
        const link = document.createElement('a');
        link.href = URL.createObjectURL(await resp.blob());
        link.download = `bookmarks-${new Date().toISOString().slice(0, 10)}.html`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      } catch (err) { toast(err.message, 'err'); }
    },
    async 'file-import'(b) {
      const picks = TOOL.data.folders.filter(f => f.on && f.new).map(f => ({ folder: f.name, to: f.to }));
      b.classList.add('is-loading');
      const data = await linkApi('/api/library/bookmarks', 'POST', { html: TOOL.data.html, picks }).catch((err) => ({ ok: false, error: '网络错误：' + err.message }));
      b.classList.remove('is-loading');
      if (!data.ok) { toolError(data.error || '导入失败'); return; }
      $('toolModal').classList.remove('show');
      TOOL.data = {};
      switchView('bookmarks');
      openLibPage(data.group_id);
      toast(`已导入 ${data.added} 条${data.left_out ? `，${data.left_out} 条因为分组满了没放下` : ''}`, data.left_out ? 'err' : 'ok');
    },
  };
  async function readBookmarkFile(file) {
    if (!file) return;
    toolError('');
    // 浏览器会把每个网站的图标整个塞进文件里，几百条就十几 MB：图标不要，去掉再传。
    const html = (await file.text()).replace(/\s(?:ICON|ICON_URI|LAST_CHARSET)="[^"]*"/gi, '');
    const data = await linkApi('/api/library/bookmarks', 'POST', { html }).catch((err) => ({ ok: false, error: '网络错误：' + err.message }));
    if (!data.ok) { toolError(data.error || '读不了这个文件'); return; }
    TOOL.data = { html, skipped: data.skipped, folders: data.folders.map(f => ({ ...f, on: f.new > 0 })) };
    renderTool();
  }
  async function onToolForm(form) {
    const input = form.querySelector('input'), value = input.value.trim();
    if (!value) return;
    if (form.dataset.form === 'tag') {
      const from = form.dataset.tag;
      if (value === from) { ACTS['tag-cancel'](); return; }
      const data = await call('/api/tags/rename', 'POST', { from, to: value });
      if (data) { TOOL.data.editing = ''; redraw(); toast(`${data.count} 条网址的标签已改`, 'ok'); }
      return;
    }
    const btn = form.querySelector('button');
    btn.classList.add('is-loading');
    toolError('');
    const data = await linkApi('/api/feeds', 'POST', { url: normalizeUrlInput(value) }).catch((err) => ({ ok: false, error: '网络错误：' + err.message }));
    btn.classList.remove('is-loading');
    if (!data.ok) { toolError(data.error || '没加上'); return; }
    TOOL.data = data;
    takeFeeds(data);
    delete $('toolModal').dataset.dirty;
    redraw();
    toast('已订阅', 'ok');
  }

  // ===== 给全局搜索用 =====
  function omniItems() {
    if (!ready()) return [];
    return list('later').map(i => ({ kind: 'later', laterId: i.id, title: laterTitle(i), host: siteHost(i.url), url: i.url, sub: i.read_at ? '稍后看 · 看过了' : '稍后看',
      tags: [], color: 'amber', addedAt: i.added_at, haystack: omniHaystack([i.title, i.url, i.desc, '稍后看']) }));
  }
  function commands() {
    if (!ready()) return [];
    return [{ title: '稍后看', sub: '前往页面', icon: 'later', words: 'read later 待读 未读 shaohou', run: () => { switchView('bookmarks'); openLibPage('@later'); } },
      { title: '收藏库工具', sub: '整理收藏', icon: 'wrench', words: 'tools 工具 gongju', run: () => openTool() }]
      .concat(Object.entries(TOOLS).map(([id, t]) => ({ title: t.name, sub: '收藏库工具', icon: t.icon, words: t.words, run: () => openTool(id) })));
  }

  // ===== 粘贴即收藏 =====
  // 焦点不在输入框里时按 Ctrl/⌘+V：一条网址打开「添加网址」，好几行就进批量。普通文字不管。
  function onPaste(ev) {
    const t = ev.target, typing = t && t.closest && t.closest('input, textarea, select, [contenteditable]');
    if (typing || !ready() || currentViewName() !== 'bookmarks' || document.querySelector('.modal-mask.show')) return;
    const text = String((ev.clipboardData && ev.clipboardData.getData('text/plain')) || '').trim();
    const lines = text.split(/\r?\n/).filter(x => x.trim()), urls = parseBulk(text).filter(r => r.ok);
    if (!urls.length || (lines.length === 1 && !looksLikeUrl(text))) return;
    ev.preventDefault();
    if (LIB.page === '@later') { urls.slice(0, 20).reduce((p, r) => p.then(() => addLater(stripTracking(r.url), r.name)), Promise.resolve()); return; }
    const target = findGroup(LIB.page) ? LIB.page : (libGroups()[0] || {}).id;
    if (urls.length === 1) {
      if (openLinkModal(target, null, 'single') === false) return;
      $('lk_url').value = urls[0].url;
      $('lk_name').value = urls[0].name.slice(0, 60);
      if (LIB.page === '@home') $('lk_home').checked = true;
      refreshDupHint();
      fetchLinkTitle();
    } else if (openLinkModal(target, null, 'bulk') !== false) {
      $('lk_bulk').value = text;
      renderBulkPreview();
    }
  }

  function busy() { return PICK.on || READER.busy; }
  let startWith = '';
  function init() {
    startWith = new URLSearchParams(location.search).get('do') || '';
    renderSettingsTools();
    document.addEventListener('paste', onPaste);
    $('laterForm').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const url = looksLikeUrl(normalizeUrlInput($('laterInput').value));
      if (!url) { toast('这不像一个网址', 'err'); return; }
      if (await addLater(url)) $('laterInput').value = '';
    });
    $('laterTabs').addEventListener('click', (ev) => { const b = ev.target.closest('[data-later-tab]'); if (b) { LATER.tab = b.dataset.laterTab; $('bmSearch').value = ''; renderLater(); } });
    $('laterClear').addEventListener('click', async () => {
      const n = list('later').filter(i => i.read_at).length;
      if (confirm(`清掉 ${n} 条看过的？存下的正文会一起删，不能撤销。`) && await call('/api/later/clear', 'POST')) redraw();
    });
    $('laterList').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-later-act]'), row = b && b.closest('.later-row');
      if (!row) return;
      const id = row.dataset.laterId, what = b.dataset.laterAct;
      if (what === 'hit') { const h = LATER.hits.find(x => x.id === row.dataset.textId); if (h) openReader({ id: h.id, url: h.url, title: h.title }); }
      else if (what === 'open') openLater(id);
      else if (what === 'read') setRead(id, !(laterItem(id) || {}).read_at);
      else if (what === 'keep') keepLater(id);
      else if (what === 'delete') removeLater(id);
    });
    $('readerSmaller').addEventListener('click', () => stepReaderSize(-1));
    $('readerBigger').addEventListener('click', () => stepReaderSize(1));
    $('readerRefetch').addEventListener('click', captureReader);
    $('readerClose').addEventListener('click', closeReader);
    $('readerFoot').addEventListener('click', async (ev) => {
      const b = ev.target.closest('[data-reader-act]');
      if (!b) return;
      if (b.dataset.readerAct === 'keep') { keepLater(READER.laterId); return; }
      const item = laterItem(READER.laterId), read = !(item && item.read_at);
      await setRead(READER.laterId, read);
      if (read) closeReader();
    });
    $('lk_suggest').addEventListener('click', onSuggestClick);
    $('lk_group').addEventListener('change', () => { FORM.touched = true; suggest(); });
    $('lk_tags').addEventListener('change', () => suggest());
    $('shareLater').addEventListener('click', async () => {
      const share = linkEdit.share;
      if (share && await addLater(stripTracking(share.url), share.name)) $('linkModal').classList.remove('show');
    });
    $('pickStart').addEventListener('click', () => (PICK.on ? stopPick() : startPick()));
    document.addEventListener('click', (ev) => {
      const b = ev.target.closest && ev.target.closest('[data-group-sort]');
      if (!b) return;
      const menu = b.closest('details');
      if (menu) menu.removeAttribute('open');
      sortGroup(b.dataset.groupSort);
    });
    // 捕获阶段拦下：多选时点卡片任何地方都是「选它」，不打开网址、不展开菜单。
    $('linkList').addEventListener('click', (ev) => {
      const card = PICK.on && ev.target.closest('[data-link-id]');
      if (!card) return;
      ev.preventDefault();
      ev.stopPropagation();
      togglePick(card.dataset.linkId, ev.shiftKey);
    }, true);
    $('linkList').addEventListener('keydown', (ev) => { if (PICK.on && ev.key === ' ' && ev.target.closest('[data-link-id]')) { ev.preventDefault(); togglePick(ev.target.closest('[data-link-id]').dataset.linkId, ev.shiftKey); } });
    document.addEventListener('keydown', (ev) => { if (PICK.on && ev.key === 'Escape' && !document.querySelector('.modal-mask.show')) { if (PICK.tagging) pickAct('untag'); else stopPick(); } });
    $('pickBar').addEventListener('click', (ev) => { const b = ev.target.closest('[data-pick]'); if (b) pickAct(b.dataset.pick); });
    $('pickBar').addEventListener('change', (ev) => { if (ev.target.id === 'pickMove' && ev.target.value) moveMany(pickItems(), ev.target.value); });
    $('pickBar').addEventListener('submit', (ev) => { ev.preventDefault(); tagMany($('pickTags').value); });
    for (const id of ['laterDeckList', 'feedsList', 'feedsMore', 'feedsState']) $(id).addEventListener('click', onDeckClick);
    $('feedsRefresh').addEventListener('click', async () => {
      $('feedsRefresh').classList.add('is-spinning');
      const data = await call('/api/feeds', 'PUT', { refresh: true });
      $('feedsRefresh').classList.remove('is-spinning');
      if (data) { takeFeeds(data); renderDeck(); }
    });
    $('settingsTools').addEventListener('click', (ev) => { const b = ev.target.closest('[data-tool]'); if (b) openTool(b.dataset.tool); });
    $('toolBack').addEventListener('click', () => {
      const from = TOOL.id;
      TOOL.id = '';
      TOOL.data = {};
      delete $('toolModal').dataset.dirty;
      renderTool();
      const card = $('toolBody').querySelector(`[data-tool="${from}"]`);
      if (card) card.focus();
    });
    $('toolClose').addEventListener('click', () => $('toolModal').classList.remove('show'));
    $('toolModal').addEventListener('click', (ev) => {
      const tool = ev.target.closest('[data-tool]'), b = ev.target.closest('[data-act]');
      if (tool) { TOOL.id = tool.dataset.tool; TOOL.data = {}; renderTool(); $('toolBody').scrollTop = 0; loadTool(); }
      else if (b && ACTS[b.dataset.act]) ACTS[b.dataset.act](b);
    });
    $('toolModal').addEventListener('submit', (ev) => { ev.preventDefault(); onToolForm(ev.target); });
    $('toolModal').addEventListener('input', (ev) => {
      if (ev.target.name === 'feed') TOOL.data.typed = ev.target.value;
      if (ev.target.dataset.filter === undefined) return;
      delete $('toolModal').dataset.dirty;       // 找东西不算改动，点外面照常关
      if (ev.isComposing) return;
      TOOL.data.filter = ev.target.value;
      const at = ev.target.selectionStart;
      renderTool();
      const el = $('toolBody').querySelector('[data-filter]');
      if (el) { el.focus({ preventScroll: true }); try { el.setSelectionRange(at, at); } catch (_) { /* 有的浏览器不许给搜索框设光标 */ } }
    });
    $('toolModal').addEventListener('compositionend', (ev) => { if (ev.target.dataset.filter !== undefined) { TOOL.data.filter = ev.target.value; renderTool(); } });
    $('toolModal').addEventListener('change', (ev) => {
      const t = ev.target;
      if (t.id === 'bmFile') { delete $('toolModal').dataset.dirty; readBookmarkFile(t.files[0]); }
      else if (t.dataset.fileOn !== undefined) { TOOL.data.folders[Number(t.dataset.fileOn)].on = t.checked; renderTool(); }
      else if (t.dataset.fileTo !== undefined) TOOL.data.folders[Number(t.dataset.fileTo)].to = t.value;
    });
  }
  async function onDeckClick(ev) {
    const b = ev.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.deckTool) openTool(d.deckTool);
    else if (d.deckLater) openLater(d.deckLater);
    else if (d.deckRead) setRead(d.deckRead, true);
    else if (d.deckLaterAll !== undefined) openLibPage('@later');
    else if (d.feedLater) addLater(d.feedLater, d.title);
    else if (d.feedSeen !== undefined) { const data = await call('/api/feeds', 'PUT', { seen: true }); if (data) { takeFeeds(data); renderDeck(); } }
  }
  // 第一次拿到数据之后：手机桌面图标长按出来的「添加网址」。
  function entry() {
    renderSettingsTools();
    if (startWith !== 'add') return;
    startWith = '';
    if (location.search) history.replaceState(null, '', location.pathname + location.hash);
    if (ready()) openLinkModal((libGroups()[0] || {}).id, null, 'single');
  }

  return { ready, busy, init, entry, unread, noteText, cardMark, cardNote, tileMark, linkMenu, altMenu, openAlt, openArchive, readLink, laterLink, toggleWatch, noticeHtml,
    addLater, openLater, searchTexts, hasTexts, renderLater, renderLaterDeck, renderFeedsDeck, deckSummary, fillLinkForm, saveLinkExtra, suggest, matchRule, keywordRow,
    syncGroupTools, paintPicks, startPick, undoTrash, sortedOrder, blocksHtml, checkup, openTool, renderSettingsTools, omniItems, commands };
})();
