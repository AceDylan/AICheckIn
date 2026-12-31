/* 进城：铺满整屏的数字城市。地图能拖、能缩放；点楼看项目，点气泡收金币、拆礼包，点海上的牌子填海。
 *
 * 由 city.js 在第一次进城时加载。规则都在 city-rules.js，画面用 HubCity.kit.paint，开荒棋盘在 city-merge.js。
 * 地图只在看得见时才动：窗口切走、开荒盖住地图时停；20 秒没人碰就放慢；系统要求减少动态效果时只在有变化时画一帧。
 * 里面的文字除了数字都是静态文案；心愿、项目名也一样，仍统一过 escapeHtml。
 */
globalThis.CityRoom = (() => {
  'use strict';
  const R = globalThis.CityRules, K = globalThis.HubCity.kit, el = (id) => document.getElementById(id), e = (t) => escapeHtml(String(t));
  const room = () => el('cityRoom'), mask = () => el('cityModal');
  const calm = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
  const img = (name, size, alt = '') => `<img src="${K.ART}${name}.webp" alt="${e(alt)}" ${size ? `width="${size}" height="${size}"` : ''} draggable="false">`;
  const coinTag = (n) => `<span class="cr-price">${img('coin', 18, '金币')}${K.num(n)}</span>`;
  const ICON = {
    x: '<path d="M6 6l12 12M18 6 6 18"/>', back: '<path d="m14.5 5-7 7 7 7"/>', next: '<path d="m9.500 5 7 7-7 7"/>',
    on: '<path d="M4 10v4h4l5 4V6L8 10zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11"/>', off: '<path d="M4 10v4h4l5 4V6L8 10zM17 9.500l5 5M22 9.500l-5 5"/>',
    auto: '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3.500 2"/>', day: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600 7 7M17 17l1.400 1.400M18.400 5.600 17 7M7 17l-1.400 1.400"/>',
    dusk: '<path d="M3 17h18M6 21h12M7 17a5 5 0 0 1 10 0M12 5v3M5.500 9.500l1.800 1.800M18.500 9.500l-1.800 1.800"/>', night: '<path d="M19 14.500A8 8 0 0 1 9.500 5a8 8 0 1 0 9.500 9.500z"/>',
  };
  const icon = (name) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${ICON[name]}</svg>`;

  // ===== 声音 =====
  // 现做的短音，不占文件；喇叭按钮能关，记在本机。
  const VOICES = { tap: ['triangle', .06, [620, 780]], put: ['triangle', .1, [440, 660]], no: ['square', .14, [200, 140]], coin: ['square', .12, [990, 1480]], match: ['triangle', .24, [659, 880, 1175]], big: ['triangle', .5, [523, 659, 784, 1047, 1319]], pop: ['sine', .08, [540, 420]], boom: ['sawtooth', .2, [150, 60]] };
  let audio = null, muted = false;
  try { muted = localStorage.getItem('bh_city_mute') === '1'; } catch (_) { /* 记不住就每次都有声 */ }
  function play(name, pitch = 1) {
    const [wave, time, notes] = VOICES[name];
    if (muted || typeof AudioContext === 'undefined') return;
    try {
      audio = audio || new AudioContext();
      if (audio.state === 'suspended') audio.resume();
      const t = audio.currentTime, osc = audio.createOscillator(), gain = audio.createGain();
      osc.type = wave; notes.forEach((f, i) => osc.frequency.setValueAtTime(f * pitch, t + i / notes.length * time));
      gain.gain.setValueAtTime(wave === 'triangle' || wave === 'sine' ? .12 : .045, t); gain.gain.exponentialRampToValueAtTime(.001, t + time + .06);
      osc.connect(gain).connect(audio.destination); osc.start(t); osc.stop(t + time + .08);
    } catch (_) { /* 没有声音也照玩 */ }
  }

  // ===== 地图 =====
  const cam = { x: 0, y: 336, z: 1 };
  let shown = false, st = null, hots = [], raf = 0, lastPaint = 0, lastTouch = 0, sheet = '', sheetArg = '', build = null, theme = 'garden', hover = '', floats = [], pops = {}, merging = false, dirtyFrame = true, sayTimer = 0, lift = 0;
  const walkers = [0, 1, 2].map(who => ({ who, x: 8.5 + who * 4 * (who % 2), y: 8.5 + (who === 2 ? 4 : 0), wait: 600 + who * 900, going: false }));
  const size = () => { const c = el('cityMap'); return { w: c.clientWidth, h: c.clientHeight, dpr: Math.min(2, window.devicePixelRatio || 1) }; };
  function fit() {
    const { w, h } = size();
    cam.x = 0; cam.z = Math.max(.42, Math.min(1.2, Math.min(w / (w < 600 ? 720 : 850), h / 680)));
    cam.y = 300 + 46 / cam.z;   // 往上让一点：下面有一排按钮
  }
  function clampCam() {
    cam.z = Math.max(.32, Math.min(2.2, cam.z));
    cam.x = Math.max(-640, Math.min(640, cam.x)); cam.y = Math.max(0, Math.min(960, cam.y));
  }
  const world = (px, py) => { const { w, h } = size(); return [(px - w / 2) / cam.z + cam.x, (py - h / 2) / cam.z + cam.y]; };
  const redraw = () => { dirtyFrame = true; if (shown && !raf) raf = requestAnimationFrame(frame); };
  function frame(t) {
    raf = 0;
    if (!shown || document.hidden || merging) return;
    const still = calm(), gap = still ? 0 : performance.now() - lastTouch > 20000 ? 80 : 32;
    if (!still) raf = requestAnimationFrame(frame);
    if (t - lastPaint < gap || (still && !dirtyFrame)) return;
    const dt = Math.min(100, t - lastPaint); lastPaint = t; dirtyFrame = false;
    if (!still) walk(dt);
    floats = floats.filter(f => t - f.at < 1100);
    const c = el('cityMap'), v = size();
    if (!v.w || !v.h) return;
    if (c.width !== Math.round(v.w * v.dpr) || c.height !== Math.round(v.h * v.dpr)) { c.width = Math.round(v.w * v.dpr); c.height = Math.round(v.h * v.dpr); }
    hots = K.paint(c.getContext('2d'), Object.assign(v, { cam, t }), st, { live: true, still, build: !!build, hover, ghost: build && build.key, walkers, floats, pop: pops, labels: cam.z > .45 });
    if (still && floats.length) setTimeout(redraw, 200);
  }
  // 居民沿着路走：到一个路口，歇一会儿，挑下一个路口。
  function walk(dt) {
    const land = R.landSet(K.S);
    for (const w of walkers) {
      if (!w.going) {
        w.wait -= dt;
        if (w.wait > 0) continue;
        const cx = Math.floor(w.x), cy = Math.floor(w.y), ways = [[4, 0], [-4, 0], [0, 4], [0, -4]].filter(([dx, dy]) => R.hasTile(land, cx + dx, cy + dy) && R.hasTile(land, cx + dx / 2, cy + dy / 2));
        const [dx, dy] = ways[Math.floor(Math.random() * ways.length)] || [0, 0];
        w.to = [cx + dx + .5, cy + dy + .5]; w.going = !!(dx || dy); w.left = dx - dy < 0;
      } else {
        const step = dt * .0011, dx = w.to[0] - w.x, dy = w.to[1] - w.y, d = Math.abs(dx) + Math.abs(dy);
        if (d <= step) { [w.x, w.y] = w.to; w.going = false; w.wait = Math.random() < .5 ? 0 : 800 + Math.random() * 2600; } else { w.x += Math.sign(dx) * Math.min(step, Math.abs(dx)); w.y += Math.sign(dy) * Math.min(step, Math.abs(dy)); }
      }
    }
  }
  const float = (text, x, y, more) => { floats.push(Object.assign({ text, x, y, at: performance.now() }, more)); redraw(); };

  function tapMap(px, py) {
    const [wx, wy] = world(px, py), spot = R.freeSpot(K.S, {}, tileKey(wx, wy)) ? tileKey(wx, wy) : '';
    if (build && build.key && spot) { putHere(spot); return; }
    const hot = hots.slice().reverse().find(h => (build ? h.type === 'deco' || h.type === 'land' : true) && h.hit(wx, wy));
    if (build && build.key && hot && hot.type === 'deco') return say(-1, '这里已经有东西了，换一格。');
    if (!hot) { if (sheet) closeSheet(); return; }
    if (hot.type === 'coin') collect();
    else if (hot.type === 'gift') openGift(hot.id);
    else if (hot.type === 'lot') { play('tap'); openSheet('lot', hot.id); }
    else if (hot.type === 'land') { play('tap'); openSheet('land', hot.id); }
    else if (hot.type === 'walker') { play('pop'); say(hot.id, chat()); }
    else if (hot.type === 'deco') {
      if (!build) { const d = R.DECO.get(st.map[hot.id]), n = R.comboOf(st.map, hot.id); say(-1, `${d.name}：魅力 ${R.charmAt(st.map, hot.id)}${n ? `（旁边有 ${n} 种好搭档）` : ''}${d.pop ? `，住着 ${d.pop} 位居民` : ''}。点「布置」可以挪动。`); return; }
      const key = K.commit(s => R.take(s, hot.id, Date.now()));
      if (key) { play('pop'); build.key = key; build.moving = true; paintTray(); }
    }
  }
  const tileKey = (wx, wy) => K.tileAt(wx, wy).join('-');
  function putHere(spot) {
    const key = build.key, d = R.DECO.get(key), now = Date.now();
    if (!R.freeSpot(K.S, st.map, spot)) { play('no'); say(-1, '这里已经有东西了，换一格。'); return; }
    const has = (R.stock(K.S)[key] || 0) > 0;
    if (!has && !d.price) { play('no'); say(-1, `${d.name}要在「开荒」里盖出来才有。`); return; }
    if (!has && R.coins(K.S) < R.decoPrice(K.S, key)) { play('no'); say(-1, `还差 ${K.num(R.decoPrice(K.S, key) - R.coins(K.S))} 金币。去收金币，或者开荒赚一点。`); return; }
    const before = st.level, ok = K.commit(s => (has || R.buyDeco(K.city, s, key)) && R.put(s, spot, key, now));
    if (!ok) { play('no'); return; }
    const [x, y] = R.spotXY(spot), [sx, sy] = K.iso(x + .5, y + .5), n = R.comboOf(st.map, spot);
    pops[spot] = performance.now(); hover = '';
    play('put', 1 + n * .12);
    float(`+${R.charmAt(st.map, spot)}${n ? ` 搭配×${n}` : ''}`, sx, sy - 50, { color: n ? '#ff9ec4' : '#ffe27a' });
    if (build.moving) { build.key = ''; build.moving = false; }
    paintTray(); leveled(before);
  }
  function leveled(before) {
    if (st.level <= before) return;
    play('big');
    const got = R.DECOS.filter(d => d.price && d.level > before && d.level <= st.level);
    reward(`城市升到 Lv.${st.level}`, st.title, got.length ? `解锁了${got.map(d => d.name).join('、')}` : '收入和心愿奖励也跟着涨了', got.map(d => d.art));
  }
  function collect() {
    const got = K.commit(s => R.collect(K.city, s, Date.now(), K.dateKey()));
    if (!got) { play('no'); return say(-1, '金币刚收过，过会儿再来。'); }
    play('coin'); setTimeout(() => play('coin', 1.2), 90);
    st.lots.forEach((l, i) => { const [ox, oy] = R.originOf(l.lot.block), [x, y] = K.iso(ox + 1.5, oy + 1.5); floats.push({ text: '+' + K.num(got * l.level / Math.max(1, st.floors)), x, y: y - 90, at: performance.now() + i * 60 }); });
    say(-1, `收到 ${K.num(got)} 金币。`);
  }
  function openGift(id) {
    const info = st.lots.find(l => l.lot.id === id), before = info.fresh, got = K.commit(s => R.openParcel(K.city, s, id));
    if (!got) return;
    const [ox, oy] = R.originOf(info.lot.block), [x, y] = K.iso(ox + 1.5, oy + 1.5);
    play('match'); float('+' + K.num(got), x + 46, y - 120, { size: 26 });
    say(-1, `${info.lot.project} 竣工 ${before} 项，拆出 ${K.num(got)} 金币。`);
  }

  // ===== 居民说话 =====
  const FACES = ['Claude', 'Codex', 'AGY'];
  function say(who, text) {
    const box = el('citySay');
    box.innerHTML = `${who >= 0 ? img('pilot-' + who, 0, FACES[who]) : ''}<span>${e(text)}</span>`;
    box.hidden = false; clearTimeout(sayTimer); sayTimer = setTimeout(() => { box.hidden = true; }, 5200);
  }
  let chatAt = Math.floor(Math.random() * 7);
  function chat() {
    const open = st.lots.filter(l => l.open).sort((a, b) => b.open - a.open)[0], gift = st.lots.find(l => l.fresh), busy = st.lots.slice().sort((a, b) => b.week - a.week)[0];
    const todo = STATE.todos_locked || !Array.isArray(STATE.todos) ? 0 : STATE.todos.filter(t => !t.done).length, days = (STATE.deck && STATE.deck.smoke && STATE.deck.smoke.days) || [];
    const wish = R.wishOf(K.S.wish.slots[chatAt % 3] || [0, 1, 0]);
    const lines = [
      open && `${open.lot.project} 还有 ${open.open} 条建议等你拿主意，点那座楼就能去看。`, gift && `${gift.lot.name}门口有个竣工礼包，不拆我就要拆了。`,
      busy.week && `这一周最忙的是 ${busy.lot.project}，竣工了 ${busy.week} 项。`, `我还惦记着：${wish.title}。`,
      R.hoursSaved(K.S, Date.now()) >= R.FULL_HOURS && '金库满了，再不收就白过了。', todo && `待办里还有 ${todo} 件，先挑最小的那件？`,
      days.length && (days.includes(K.dateKey()) ? '今天戒烟打过卡了，空气都好闻。' : '今天的戒烟打卡还没点，别忘了。'),
      '同一主题、不同样子的装饰挨着放，魅力会涨。', '点「布置」，海上会立起牌子，付了钱就能填出新地。', '开荒里最后还立着的那座房子，可以搬回城里住人。',
    ].filter(Boolean);
    return lines[chatAt++ % lines.length];
  }

  // ===== 界面 =====
  function paintTop() {
    const pct = Math.max(3, Math.min(100, (st.prosper - st.from) / (st.to - st.from) * 100)), money = R.coins(K.S), wishes = ready(), today = R.boxReady(K.S, K.dateKey(), K.realToday());
    el('cityLevel').innerHTML = `<b>Lv.${st.level}</b><span><strong>${st.title}</strong><i class="cr-bar"><i style="width:${pct.toFixed(1)}%"></i></i></span>`;
    el('cityLevel').setAttribute('aria-label', `城市 ${st.level} 级，${st.title}，繁荣度 ${st.prosper}，到下一级要 ${st.to}。点开看详情`);
    el('cityMoney').innerHTML = coinTag(money);
    el('cityDotWish').hidden = !wishes; el('cityDotToday').hidden = !today; el('cityDotWork').hidden = !(st.open || st.fresh);
    el('citySound').innerHTML = icon(muted ? 'off' : 'on'); el('citySound').setAttribute('aria-label', muted ? '打开声音' : '关掉声音');
    el('citySky').innerHTML = icon(K.sky); el('citySky').setAttribute('aria-label', `天色：${K.SKIES[K.sky]}，点一下换`);
  }
  // 眼前最值得做的一件事，一直挂在按钮上面。
  function goal() {
    const gift = st.lots.filter(l => l.fresh).sort((a, b) => b.fresh - a.fresh)[0], slots = K.S.wish.slots.map(s => { const w = R.wishOf(s); return Object.assign({ w }, R.wishState(w, st, K.S)); }).sort((a, b) => b.now / b.need - a.now / a.need);
    if (gift) return ['d-gift', `${gift.lot.project} 有竣工礼包没拆`, st.fresh > gift.fresh ? `全城一共 ${st.fresh} 个` : `${gift.fresh} 个`, 'gifts', ''];
    if (R.boxReady(K.S, K.dateKey(), K.realToday())) return ['m-chest', '今日三件事做完了', '宝箱可以开了', 'box', ''];
    const top = slots[0];
    if (!top) return null;
    if (top.now >= top.need) return ['pilot-' + top.w.who, top.w.title, `做到了，去交给 ${FACES[top.w.who]}`, 'wishes', ''];
    return ['pilot-' + top.w.who, top.w.title, `${top.need > 1 ? `${top.now}/${top.need} · ` : ''}奖励 ${K.num(top.w.coins)} 金币`, top.w.kind === 'piece' ? 'merge' : 'wishgo', top.w.a || top.w.theme || ''];
  }
  function paintGoal() {
    const box = el('cityGoal'), g = build || merging ? null : goal();
    box.hidden = !g;
    if (!g) return;
    box.dataset.do = g[3]; box.dataset.arg = g[4];
    box.innerHTML = `${img(g[0])}<span><b>${e(g[1])}</b><small>${e(g[2])}</small></span>${icon('next')}`;
  }
  const ready = () => K.S.wish.slots.filter(s => { const w = R.wishState(R.wishOf(s), st, K.S); return w.now >= w.need; }).length;
  function refresh() {
    if (!shown) return;
    st = K.model();
    paintTop(); paintGoal(); if (sheet) paintSheet(); if (build) paintTray(); redraw();
  }

  const THEME_TABS = Object.assign({}, R.THEMES);
  function paintTray() {
    const box = el('cityTray');
    box.hidden = !build; el('cityDock').hidden = !!build || merging;
    if (!build) return;
    const left = R.stock(K.S), list = R.DECOS.filter(d => d.theme === theme && (d.price || left[d.key] > 0)), cur = build.key && R.DECO.get(build.key);
    const count = (t) => R.DECOS.filter(d => d.theme === t).reduce((s, d) => s + (left[d.key] || 0), 0), keep = box.querySelector('.cr-goods'), at = keep ? keep.scrollLeft : 0, same = keep && keep.dataset.theme === theme;
    box.innerHTML = `<div class="cr-tray-head"><p>${build.moving ? `拿着${cur.name}，点一格放下` : cur ? `点空格子放${cur.name}，挨着不同的${THEME_TABS[cur.theme]}装饰更划算` : '挑一样，再点地图上的格子；点已有的装饰能挪走'}</p>
        ${build.moving ? '<button type="button" class="cr-btn sm" data-do="store">收进仓库</button>' : ''}<button type="button" class="cr-btn sm go" data-do="built">完成</button></div>
      <div class="cr-tabs" role="group" aria-label="装饰主题">${Object.entries(THEME_TABS).map(([k, name]) => `<button type="button" data-theme-tab="${k}" aria-pressed="${k === theme}">${name}${count(k) ? `<b>${count(k)}</b>` : ''}</button>`).join('')}</div>
      <div class="cr-goods" data-theme="${theme}">${list.map(d => {
        const n = left[d.key] || 0, locked = !n && d.level > st.level, price = d.price && R.decoPrice(K.S, d.key);
        return `<button type="button" class="cr-good${build.key === d.key ? ' on' : ''}" data-good="${d.key}" ${locked ? 'disabled' : ''} aria-pressed="${build.key === d.key}">${img(d.art)}<b>${d.name}</b><small>魅力 ${d.charm}${d.pop ? ` · 住 ${d.pop} 人` : ''}</small>${locked ? `<em>Lv.${d.level} 解锁</em>` : n ? `<em class="have">仓库 ${n} 件</em>` : `<em class="${price > R.coins(K.S) ? 'poor' : ''}">${img('coin', 14)}${K.num(price)}</em>`}</button>`;
      }).join('') || '<p class="cr-none">还没有民居。去「开荒」盖房子，收工时能带一座回来。</p>'}</div>`;
    if (same) box.querySelector('.cr-goods').scrollLeft = at;
  }

  const relTime = (ts) => { const d = Math.max(0, Date.now() / 1000 - ts); return !ts ? '还没开工' : d < 3600 ? '刚刚' : d < 86400 ? `${Math.floor(d / 3600)} 小时前` : d < 2592000 ? `${Math.floor(d / 86400)} 天前` : new Date(ts * 1000).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }); };
  const bar = (now, need, color) => `<i class="cr-bar"><i style="width:${Math.min(100, now / Math.max(1, need) * 100).toFixed(1)}%${color ? `;background:${color}` : ''}"></i></i>`;
  const SHEETS = {
    lot(id) {
      const i = st.lots.findIndex(l => l.lot.id === id), l = st.lots[i], step = (k) => st.lots[(i + k + st.lots.length) % st.lots.length].lot.id;
      return [l.lot.name, `<div class="cr-lot"><button type="button" class="cr-round" data-sheet="lot" data-arg="${step(-1)}" aria-label="上一座">${icon('back')}</button>${img(`${l.lot.id}-${l.tier}`, 0, l.lot.name)}<button type="button" class="cr-round" data-sheet="lot" data-arg="${step(1)}" aria-label="下一座">${icon('next')}</button></div>
        <p class="cr-lead"><b>${l.lot.project}</b>${l.lot.role} · Lv.${l.level}</p>
        ${l.to ? `${bar(l.done - l.from, l.to - l.from, l.lot.color)}<p class="cr-note">再竣工 ${l.to - l.done} 项升到 Lv.${l.level + 1}${R.tierOf(l.level + 1) > l.tier ? '，会换一栋更大的楼' : ''}</p>` : '<p class="cr-note">已经是最高一级</p>'}
        <dl class="cr-facts"><div><dt>竣工</dt><dd>${l.done}</dd></div><div><dt>其中修复</dt><dd>${l.repairs}</dd></div><div><dt>近 7 天</dt><dd>${l.week}</dd></div><div class="${l.open ? 'hot' : ''}"><dt>待处理</dt><dd>${l.open}</dd></div></dl>
        <p class="cr-note">最近一次竣工：${relTime(l.latest)}</p>`,
        `${l.fresh ? `<button type="button" class="cr-btn go" data-do="gift" data-arg="${id}">拆 ${l.fresh} 个竣工礼包</button>` : ''}${l.open && chatAvailable() ? '<button type="button" class="cr-btn go" data-do="ideas">去处理建议</button>' : ''}${l.lot.view && canGo(l.lot.view) ? `<button type="button" class="cr-btn" data-do="view" data-arg="${l.lot.view}">${l.lot.go}</button>` : ''}`];
    },
    work() {
      return ['项目进度', `<p class="cr-note">楼高按项目建议的真实完成数算，隔几分钟同步一次。</p><ul class="cr-list">${st.lots.slice().sort((a, b) => b.open - a.open || b.week - a.week || b.done - a.done).map(l => `<li><button type="button" data-sheet="lot" data-arg="${l.lot.id}">${img(`${l.lot.id}-${l.tier}`)}<span><b>${l.lot.project}<small>Lv.${l.level}</small></b>${bar(l.done - l.from, (l.to || l.done + 1) - l.from, l.lot.color)}<small>${l.done} 项竣工 · 近 7 天 ${l.week}</small></span>${l.open ? `<em class="hot">${l.open} 条待处理</em>` : l.fresh ? '<em>有礼包</em>' : ''}</button></li>`).join('')}</ul>`,
        `${st.fresh ? `<button type="button" class="cr-btn go" data-do="gifts">一次拆完 ${st.fresh} 个礼包</button>` : ''}${st.open && chatAvailable() ? `<button type="button" class="cr-btn" data-do="ideas">去处理 ${st.open} 条建议</button>` : ''}`];
    },
    wish() {
      const left = 5 - (K.S.n.heart || 0) % 5;
      return ['居民心愿', `<p class="cr-note">再完成 ${left} 个，会收到一样装饰作谢礼。</p><ul class="cr-wishes">${K.S.wish.slots.map(s => {
        const w = R.wishOf(s), p = R.wishState(w, st, K.S), ok = p.now >= p.need, merge = w.kind === 'piece';
        return `<li class="${ok ? 'ok' : ''}">${img('pilot-' + w.who, 0, FACES[w.who])}<div><b>${e(w.title)}</b><small>${FACES[w.who]}：${e(w.say)}</small>${p.need > 1 ? `<span class="cr-prog">${bar(p.now, p.need)}${p.now}/${p.need}</span>` : ''}<span class="cr-row">${coinTag(w.coins)}${ok ? `<button type="button" class="cr-btn sm go" data-do="claim" data-arg="${w.i}">交给 ${FACES[w.who]}</button>` : `<button type="button" class="cr-btn sm" data-do="${merge ? 'merge' : 'wishgo'}" data-arg="${w.a || w.theme || ''}">${merge ? '去开荒' : '去布置'}</button><button type="button" class="cr-link" data-do="swap" data-arg="${w.i}">换一个</button>`}</span></div></li>`;
      }).join('')}</ul>`, ''];
    },
    today() {
      const date = K.dateKey(), real = K.realToday(), list = R.todayState(K.S, date, real), done = !!(K.S.day[date] || {}).box, ok = R.boxReady(K.S, date, real);
      return ['今日三件事', `<ul class="cr-today">${list.map(t => `<li class="${t.now >= t.need ? 'ok' : ''}"><i></i><span><b>${t.name}</b>${t.note ? `<small>${t.note}</small>` : ''}</span><em>${t.now}/${t.need}</em></li>`).join('')}</ul>
        <div class="cr-boxline">${img(done ? 'm-bigchest' : 'm-chest', 0, '今日宝箱')}<p>${done ? '今天的宝箱开过了，明天再来。' : ok ? '三件都做完了，开箱吧。' : '三件都做完就能开今日宝箱：金币加一样装饰。'}</p></div>`,
        ok ? '<button type="button" class="cr-btn go" data-do="box">开今日宝箱</button>' : ''];
    },
    level() {
      const next = R.DECOS.filter(d => d.price && d.level > st.level).slice(0, 4);
      return [`Lv.${st.level} ${st.title}`, `${bar(st.prosper - st.from, st.to - st.from)}<p class="cr-note">繁荣度 ${K.num(st.prosper)}，到 ${K.num(st.to)} 升级</p>
        <dl class="cr-facts"><div><dt>楼层</dt><dd>${st.floors}<small>×12</small></dd></div><div><dt>魅力</dt><dd>${K.num(st.charm)}</dd></div><div><dt>居民</dt><dd>${K.num(st.pop)}</dd></div><div><dt>地块</dt><dd>${9 + K.S.land.length}<small>/25</small></dd></div></dl>
        <p class="cr-note">每小时 ${K.num(st.rate)} 金币，存满 ${R.FULL_HOURS} 小时为止。魅力越高收得越多，现在是 ${st.boost.toFixed(2)} 倍。</p>
        ${next.length ? `<h4>接下来解锁</h4><ul class="cr-next">${next.map(d => `<li>${img(d.art)}<b>${d.name}</b><small>Lv.${d.level}</small></li>`).join('')}</ul>` : ''}`, '<button type="button" class="cr-btn" data-do="expand">填海扩地</button>'];
    },
    land(id) {
      const price = R.landPrice(K.S.land.length), poor = R.coins(K.S) < price;
      return ['填海扩地', `<div class="cr-boxline">${img('d-sign', 0, '')}<p>把这片海填成 3×3 的新地，能摆 9 样装饰，路也会自己接过来。下一块会贵一些。</p></div>`,
        `<button type="button" class="cr-btn go" data-do="land" data-arg="${id}" ${poor ? 'disabled' : ''}>${poor ? `还差 ${K.num(price - R.coins(K.S))} 金币` : `花 ${K.num(price)} 金币填海`}</button>`];
    },
  };
  const canGo = (view) => ({ chat: () => chatAvailable(), vault: () => vaultEmbedAvailable(), fleet: () => fleetEmbedAvailable(), gateway: () => gatewayEmbedAvailable() })[view]();
  function paintSheet() {
    const [title, body, foot] = SHEETS[sheet](sheetArg), box = el('citySheet'), roll = box.querySelector('.cr-roll'), at = roll && box.dataset.of === sheet + sheetArg ? roll.scrollTop : 0;
    box.dataset.of = sheet + sheetArg;
    box.innerHTML = `<header><h3>${title}</h3><button type="button" class="cr-round" data-do="close-sheet" aria-label="收起">${icon('x')}</button></header><div class="cr-roll">${body}</div>${foot ? `<footer>${foot}</footer>` : ''}`;
    box.querySelector('.cr-roll').scrollTop = at;
  }
  function openSheet(name, arg = '') {
    const fresh = sheet !== name || !el('citySheet').childElementCount;
    sheet = name; sheetArg = arg; paintSheet();
    const box = el('citySheet'); box.hidden = false; room().classList.add('has-sheet'); el('citySay').hidden = true;
    if (fresh) { box.classList.remove('in'); void box.offsetWidth; box.classList.add('in'); box.querySelector('[data-do="close-sheet"]').focus({ preventScroll: true }); }
  }
  function closeSheet() { sheet = ''; el('citySheet').hidden = true; room().classList.remove('has-sheet'); room().focus({ preventScroll: true }); }
  // 开箱、升级、谢礼：中间弹一张，点一下就收。
  function reward(title, line, note, arts = []) {
    const box = el('cityWin');
    box.innerHTML = `<div class="cr-win"><h3>${e(title)}</h3><p>${e(line)}</p><div class="cr-prizes">${arts.map(a => img(a)).join('')}</div>${note ? `<p class="cr-note">${e(note)}</p>` : ''}<button type="button" class="cr-btn go" data-do="win">收下</button></div>`;
    box.hidden = false; box.querySelector('button').focus({ preventScroll: true });
  }

  function setBuild(on, key = '') {
    const was = !!build;
    build = on ? { key, moving: false } : null; hover = '';
    if (on) { if (sheet) closeSheet(); if (key) theme = R.DECO.get(key).theme; }
    paintTray();
    if (was !== on) { if (on) lift = Math.max(0, el('cityTray').offsetHeight - 80) / 2 / cam.z; cam.y += on ? lift : -lift; clampCam(); }   // 布置栏升起来，地图跟着往上让
    paintGoal(); redraw();
  }
  function setMerge(on) {
    merging = on;
    el('cityMerge').hidden = !on; room().classList.toggle('is-merge', on);
    if (on) { if (build) setBuild(false); if (sheet) closeSheet(); el('citySay').hidden = true; globalThis.CityMerge.open(el('cityMerge'), { play, reward, toCity: (key) => { setMerge(false); if (key) setBuild(true, key); } }); } else refresh();
    el('cityDock').hidden = on || !!build; paintGoal();
  }
  const DO = {
    close: () => mask().classList.remove('show'), 'close-sheet': closeSheet, win: () => { el('cityWin').hidden = true; room().focus({ preventScroll: true }); },
    build: () => setBuild(true), built: () => setBuild(false), store: () => { build.key = ''; build.moving = false; play('pop'); paintTray(); }, merge: () => setMerge(true),
    sound: () => { muted = !muted; try { localStorage.setItem('bh_city_mute', muted ? '1' : '0'); } catch (_) { /* 记不住也能关 */ } play('tap'); paintTop(); },
    sky: () => { const all = Object.keys(K.SKIES); K.setSky(all[(all.indexOf(K.sky) + 1) % all.length]); say(-1, `天色：${K.SKIES[K.sky]}`); },
    gift: (id) => openGift(id), gifts: () => { let sum = 0; for (const l of st.lots) sum += K.commit(s => R.openParcel(K.city, s, l.lot.id)) || 0; play('big'); reward('全部拆完', `一共 ${K.num(sum)} 金币`, '可以去布置城市，或者填一块海', ['coin']); },
    ideas: () => { leave(); openAsk('/ideas', 'city', '去处理建议清单', 'chat'); }, view: (name) => { leave(); switchView(name); },
    land: (id) => { const before = st.level; if (K.commit(s => R.buyLand(s, id))) { closeSheet(); play('big'); const [ox, oy] = R.originOf(id), [x, y] = K.iso(ox + 1.5, oy + 1.5); float('新地块！', x, y - 20, { size: 26 }); say(-1, '填好了。点「布置」把它摆满。'); leveled(before); } },
    claim: (i) => { const before = st.level, got = K.commit(s => R.claimWish(K.city, s, +i, Date.now())); if (!got) return; play('big'); if (got.gift) reward('居民的谢礼', `${K.num(got.coins)} 金币，还有一样${R.DECO.get(got.gift).name}`, '已经放进仓库，点「布置」摆上', [R.DECO.get(got.gift).art]); else say(got.who, `太好了！${K.num(got.coins)} 金币给你。`); leveled(before); },
    swap: (i) => { K.commit(s => R.swapWish(K.city, s, +i, Date.now())); play('pop'); },
    wishgo: (arg) => { const key = R.DECO.has(arg) ? arg : '', d = R.DECO.get(key); if (R.THEMES[arg]) theme = arg; setBuild(true, d && (d.price ? d.level <= st.level : R.stock(K.S)[key] > 0) ? key : ''); },
    wishes: () => openSheet('wish'), expand: () => { setBuild(true); say(-1, '海上的牌子写着价钱，点一块就能填。'); },
    box: () => { const got = K.commit(s => R.openBox(K.city, s, K.dateKey(), K.realToday())); if (!got) return; play('big'); reward('今日宝箱', `${K.num(got.coins)} 金币，还有一样${R.DECO.get(got.gift).name}`, '明天还有一箱', ['coin', R.DECO.get(got.gift).art]); },
  };

  function frameHtml() {
    return `<canvas id="cityMap" aria-label="城市地图。楼和项目也能从下面的「项目」里打开"></canvas>
      <header class="cr-top"><button type="button" class="cr-level" id="cityLevel" data-sheet="level"></button><span class="cr-gap"></span><span class="cr-money" id="cityMoney" aria-live="polite"></span>
        <button type="button" class="cr-round" id="citySky" data-do="sky"></button><button type="button" class="cr-round" id="citySound" data-do="sound"></button><button type="button" class="cr-round" data-do="close" aria-label="离开城市">${icon('x')}</button></header>
      <p class="cr-say" id="citySay" role="status" hidden></p>
      <button type="button" class="cr-goal" id="cityGoal" hidden></button>
      <nav class="cr-dock" id="cityDock" aria-label="城市"><button type="button" data-sheet="work">${img('plaza-1')}项目<i id="cityDotWork" hidden></i></button><button type="button" data-do="build">${img('d-sakura')}布置</button><button type="button" class="big" data-do="merge">${img('m-castle')}开荒</button><button type="button" data-sheet="wish">${img('pilot-2')}心愿<i id="cityDotWish" hidden></i></button><button type="button" data-sheet="today">${img('m-chest')}今日<i id="cityDotToday" hidden></i></button></nav>
      <section class="cr-tray" id="cityTray" aria-label="布置城市" hidden></section>
      <section class="cr-sheet" id="citySheet" hidden></section>
      <div class="cr-merge" id="cityMerge" hidden></div>
      <div class="cr-veil" id="cityWin" hidden></div>`;
  }
  function bind() {
    const box = room(), map = el('cityMap'), fingers = new Map();
    let start = null, pinch = null;
    box.addEventListener('click', (ev) => {
      const b = ev.target.closest('button');
      if (!b || b.disabled || b.closest('#cityMerge')) return;
      if (b.dataset.do) DO[b.dataset.do](b.dataset.arg);
      else if (b.dataset.sheet) { play('tap'); if (sheet === b.dataset.sheet && b.closest('#cityDock')) closeSheet(); else openSheet(b.dataset.sheet, b.dataset.arg); }
      else if (b.dataset.themeTab) { theme = b.dataset.themeTab; play('tap'); paintTray(); }
      else if (b.dataset.good) { build.moving = false; build.key = build.key === b.dataset.good ? '' : b.dataset.good; play('tap'); paintTray(); redraw(); }
    });
    // 在捕获阶段听整个页面：点掉的按钮会随重画消失，焦点落回 body，那时 Esc 也得先收最上面那一层，而不是直接离开城市。
    document.addEventListener('keydown', (ev) => {
      const lost = document.activeElement === document.body;
      if (!shown || (!lost && !box.contains(document.activeElement))) return;
      if (lost) box.focus({ preventScroll: true });
      if (ev.key === 'Escape') {
        if (!el('cityWin').hidden) DO.win(); else if (merging) setMerge(false); else if (sheet) closeSheet(); else if (build) setBuild(false); else return;
        ev.preventDefault(); ev.stopPropagation(); return;
      }
      if (merging || (!lost && ev.target !== box)) return;
      const move = { ArrowLeft: [-60, 0], ArrowRight: [60, 0], ArrowUp: [0, -40], ArrowDown: [0, 40] }[ev.key];
      if (move) { cam.x += move[0]; cam.y += move[1]; } else if (ev.key === '+' || ev.key === '=') cam.z *= 1.15; else if (ev.key === '-') cam.z /= 1.15; else return;
      ev.preventDefault(); clampCam(); lastTouch = performance.now(); redraw();
    }, true);
    const at = (ev) => { const r = map.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    map.addEventListener('pointerdown', (ev) => {
      map.setPointerCapture(ev.pointerId); fingers.set(ev.pointerId, at(ev)); lastTouch = performance.now();
      if (fingers.size === 1) start = { p: at(ev), x: cam.x, y: cam.y, moved: false }; else { const [a, b] = Array.from(fingers.values()); pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), z: cam.z }; if (start) start.moved = true; }
    });
    map.addEventListener('pointermove', (ev) => {
      const p = at(ev);
      if (!fingers.has(ev.pointerId)) {
        const spot = build && ev.pointerType === 'mouse' ? tileKey(...world(p[0], p[1])) : '', next = spot && R.freeSpot(K.S, {}, spot) ? spot : '';
        if (next !== hover) { hover = next; redraw(); }
        return;
      }
      fingers.set(ev.pointerId, p); lastTouch = performance.now();
      if (pinch && fingers.size > 1) {
        const [a, b] = Array.from(fingers.values()), mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], before = world(...mid);
        cam.z = pinch.z * Math.hypot(a[0] - b[0], a[1] - b[1]) / Math.max(20, pinch.d); clampCam();
        const after = world(...mid); cam.x += before[0] - after[0]; cam.y += before[1] - after[1]; clampCam(); redraw(); return;
      }
      if (!start) return;
      const dx = p[0] - start.p[0], dy = p[1] - start.p[1];
      if (!start.moved && Math.hypot(dx, dy) < 8) return;
      start.moved = true; cam.x = start.x - dx / cam.z; cam.y = start.y - dy / cam.z; clampCam(); redraw();
    });
    const up = (ev) => {
      const p = fingers.get(ev.pointerId); fingers.delete(ev.pointerId);
      if (ev.type === 'pointerup' && start && !start.moved && p && !fingers.size) tapMap(p[0], p[1]);
      if (fingers.size < 2) pinch = null;
      if (!fingers.size) start = null; else { const rest = Array.from(fingers.values())[0]; start = { p: rest, x: cam.x, y: cam.y, moved: true }; }
    };
    map.addEventListener('pointerup', up); map.addEventListener('pointercancel', up);
    map.addEventListener('wheel', (ev) => {
      ev.preventDefault(); lastTouch = performance.now();
      const p = at(ev), before = world(...p); cam.z *= Math.exp(-ev.deltaY * .0012); clampCam();
      const after = world(...p); cam.x += before[0] - after[0]; cam.y += before[1] - after[1]; clampCam(); redraw();
    }, { passive: false });
    if (typeof ResizeObserver === 'function') new ResizeObserver(redraw).observe(map);
    // 关掉的路不止一条（✕、Esc、返回键、跳去别的页），统一看 .show 在不在。
    new MutationObserver(() => { if (shown && !mask().classList.contains('show')) left(); }).observe(mask(), { attributes: true, attributeFilter: ['class'] });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) redraw(); });
    K.waitingForArt.add(redraw); K.listeners.add(refresh);
  }
  const leave = () => mask().classList.remove('show');
  function left() { shown = false; if (raf) cancelAnimationFrame(raf); raf = 0; setMergeQuiet(); K.flush(true); }
  function setMergeQuiet() { merging = false; build = null; sheet = ''; }

  let ready1 = false;
  function open(place) {
    if (!ready1) { room().innerHTML = frameHtml(); bind(); ready1 = true; }
    mask().classList.add('show'); shown = true; lastTouch = performance.now();
    merging = false; build = null; sheet = ''; el('cityMerge').hidden = el('citySheet').hidden = el('cityWin').hidden = true; room().classList.remove('is-merge', 'has-sheet');
    K.commit(s => R.fillWishes(K.city, s, Date.now()));
    st = K.model(); fit(); paintTray(); refresh(); room().focus({ preventScroll: true });
    if (place === 'merge') setMerge(true); else say(chatAt % 3, chat());
  }
  return { open, view: () => Object.assign({}, cam) };
})();
