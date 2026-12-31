/* 开荒：数字城市里能一直玩的那一局。6×6 的空地，三个一样的挨在一起就合成更高一级，草丛一路盖到天空城。
 *
 * 上半是规则（CityMerge.rules，纯函数，测试直接用），下半是棋盘界面。和 city-room.js 一起在进城后才加载。
 * 一盘棋存在 save.run 里：换台设备、关掉页面都能接着下；同一时间只有一盘。
 */
globalThis.CityMerge = (() => {
  'use strict';
  const R = globalThis.CityRules;

  // ===== 规则 =====
  const N = 6, CELLS = N * N;
  const PIECES = ['', 'grass', 'bush', 'oak', 'cabin', 'cottage', 'villa', 'clock', 'castle', 'sky', 'crystal', 'hammer', 'slime', 'jelly', 'chest', 'bigchest', 'rock'];
  const NAMES = ['', '草丛', '花丛', '大树', '小木屋', '红顶小楼', '蓝顶别墅', '钟楼', '童话城堡', '天空城', '彩虹水晶', '金锤子', '捣蛋史莱姆', '果冻', '宝箱', '大宝箱', '石头'];
  const CRYSTAL = 10, HAMMER = 11, SLIME = 12, JELLY = 13, CHEST = 14, BIGCHEST = 15, ROCK = 16;
  const NOTES = { [CRYSTAL]: '万能：放在两个一样的旁边就能合', [HAMMER]: '点一样东西把它敲掉', [SLIME]: '每步乱走一格，围死它会变果冻', [ROCK]: '占地方，三块石头能换宝箱' };
  // 三个合成下一级；果冻和石头合出宝箱，宝箱点开拿钱。
  const NEXT = { 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 9, 9: BIGCHEST, [JELLY]: CHEST, [ROCK]: CHEST, [CHEST]: BIGCHEST };
  const SCORE = [0, 0, 20, 80, 300, 1000, 3500, 12000, 40000, 150000, 0, 0, 0, 0, 60, 500];
  const COIN = [0, 0, 1, 3, 9, 28, 85, 260, 800, 2500, 0, 0, 0, 0, 0, 0];
  const OPEN = { [CHEST]: 25, [BIGCHEST]: 220 };
  const TOOL_PRICE = { undo: 40, crystal: 150, hammer: 80 };

  // 随机数的状态跟着棋局存：撤销一步再走，运气不会变。
  function roll(run) { run.seed = (run.seed + 0x6D2B79F5) >>> 0; let t = run.seed; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }
  const ODDS = [[1, .62], [2, .155], [3, .035], [4, .01], [SLIME, .12], [CRYSTAL, .03], [HAMMER, .03]];
  function draw(run) { let r = roll(run); for (const [piece, odds] of ODDS) { if (r < odds) return piece; r -= odds; } return 1; }
  const SIDES = Array.from({ length: CELLS }, (_, c) => { const x = c % N, y = (c - x) / N; return [x > 0 && c - 1, x < N - 1 && c + 1, y > 0 && c - N, y < N - 1 && c + N].filter(v => v !== false); });

  function group(b, cell, piece = b[cell]) {   // 和 cell 连成一片的同类（cell 本身当作 piece）
    const seen = new Set([cell]), todo = [cell];
    while (todo.length) for (const s of SIDES[todo.pop()]) if (!seen.has(s) && b[s] === piece) { seen.add(s); todo.push(s); }
    return Array.from(seen);
  }
  const canMerge = (b, cell, piece) => !!NEXT[piece] && group(b, cell, piece).length >= 3;
  // 水晶变成什么：能合的里面挑最高级的；哪个都合不了就成了石头。
  function crystalAs(b, cell) {
    const order = [9, 8, 7, 6, 5, 4, 3, 2, 1, CHEST, JELLY, ROCK];
    return order.find(p => SIDES[cell].some(s => b[s] === p) && canMerge(b, cell, p)) || ROCK;
  }
  // 在 cell 上反复合成；events 记下每一次，界面照着放动画。
  function settle(run, cell, events) {
    for (let chain = 1; canMerge(run.b, cell, run.b[cell]); chain++) {
      const from = group(run.b, cell), piece = run.b[cell], made = NEXT[piece], extra = 1 + .5 * (from.length - 3);
      for (const c of from) run.b[c] = 0;
      run.b[cell] = made;
      run.score += Math.round(SCORE[made] * extra); run.coins += Math.round(COIN[made] * extra);
      if (made <= 9) run.top = Math.max(run.top, made);
      events.push({ type: 'merge', from: from.filter(c => c !== cell), to: cell, piece, made, chain, size: from.length });
    }
  }
  function moveSlimes(run, events) {
    const b = run.b, moved = new Set();
    for (let c = 0; c < CELLS; c++) {
      if (b[c] !== SLIME || moved.has(c)) continue;
      const free = SIDES[c].filter(s => !b[s]);
      if (!free.length) continue;
      const to = free[Math.floor(roll(run) * free.length)];
      b[c] = 0; b[to] = SLIME; moved.add(to);
      events.push({ type: 'walk', from: c, to });
    }
    const done = new Set();
    for (let c = 0; c < CELLS; c++) {
      if (b[c] !== SLIME || done.has(c)) continue;
      const pack = group(b, c);
      pack.forEach(p => done.add(p));
      if (pack.some(p => SIDES[p].some(s => !b[s]))) continue;
      for (const p of pack) b[p] = JELLY;
      events.push({ type: 'trap', cells: pack });
      settle(run, pack[pack.length - 1], events);
    }
  }
  const isOver = (run) => !run.b.includes(0) && run.cur !== HAMMER && run.hold !== HAMMER && !run.b.some(p => OPEN[p]);

  function start({ now, seed, kind = 'free', date = '' }) {
    const run = { at: now, b: Array(CELLS).fill(0), cur: 1, hold: 0, seed: seed >>> 0, score: 0, coins: 0, turn: 0, top: 0, over: 0, tools: { undo: 0, crystal: 0, hammer: 0 }, kind, date };
    const first = kind === 'day' ? [ROCK, ROCK, SLIME, 3, 3] : [];
    for (let k = 0, want = kind === 'day' ? 15 : 11; k < want; k++) {
      let piece = first[k] || [1, 1, 1, 2, 2, 3][Math.floor(roll(run) * 6)], cell;
      do cell = Math.floor(roll(run) * CELLS); while (run.b[cell] || (NEXT[piece] && group(run.b, cell, piece).length >= 3));
      run.b[cell] = piece;
    }
    run.cur = draw(run);
    return run;
  }
  // 走一步：放下手里的，或用锤子敲、点开宝箱。不合规矩回 null；run 不动，返回新的一份。
  function play(old, cell, now) {
    const run = Object.assign({}, old, { b: old.b.slice(), tools: Object.assign({}, old.tools), at: Math.max(now, old.at + 1) }), events = [], here = run.b[cell];
    if (old.over || cell < 0 || cell >= CELLS) return null;
    if (OPEN[here] && run.cur !== HAMMER) {   // 开箱不算一步
      run.b[cell] = 0; run.coins += OPEN[here];
      return { run, events: [{ type: 'open', to: cell, piece: here, coins: OPEN[here] }] };
    }
    if (run.cur === HAMMER) {
      if (!here) return null;
      run.b[cell] = here === SLIME ? JELLY : 0;
      events.push({ type: 'smash', to: cell, piece: here });
      if (here === SLIME) settle(run, cell, events);
    } else {
      if (here) return null;
      const piece = run.cur === CRYSTAL ? crystalAs(run.b, cell) : run.cur;
      run.b[cell] = piece;
      events.push({ type: 'put', to: cell, piece });
      settle(run, cell, events);
    }
    moveSlimes(run, events);
    run.turn++;
    run.cur = draw(run);
    run.over = isOver(run) ? 1 : 0;
    return { run, events };
  }
  // 把手里的和旁边小碟里的对调；碟子空着就先放进去，再摸一个。
  function swap(old, now) {
    if (old.over) return null;
    const run = Object.assign({}, old, { at: Math.max(now, old.at + 1), hold: old.cur, cur: old.hold });
    if (!run.cur) run.cur = draw(run);
    run.over = isOver(run) ? 1 : 0;
    return run;
  }
  const toolPrice = (run, tool) => Math.round(TOOL_PRICE[tool] * Math.pow(1.6, run.tools[tool]) / 10) * 10;
  function buyTool(old, tool, now) {   // 水晶 / 锤子直接换到手上，原来手里的挪去碟子（碟子有东西就没了）
    return Object.assign({}, old, { at: Math.max(now, old.at + 1), over: 0, hold: old.hold || old.cur, cur: tool === 'crystal' ? CRYSTAL : HAMMER, tools: Object.assign({}, old.tools, { [tool]: old.tools[tool] + 1 }) });
  }
  // 带回城里的那一座：棋盘上还立着的最高级民居。
  const keepsake = (run) => { const best = Math.max(0, ...run.b.filter(p => p >= 4 && p <= 9)); return best ? PIECES[best] : ''; };
  // 每日地图：同一天大家（两台设备）同一张图，盖到当天的目标就有奖。
  const dayGoal = (date) => { const n = Number(date.replace(/-/g, '')); return { piece: 5 + (n % 3 === 0 ? 1 : 0), coins: n % 3 === 0 ? 400 : 250, seed: Math.floor(R.dice(n)() * 4294967296) }; };
  const rules = { N, CELLS, PIECES, NAMES, NOTES, CRYSTAL, HAMMER, SLIME, JELLY, CHEST, BIGCHEST, ROCK, OPEN, SIDES, group, canMerge, crystalAs, start, play, swap, toolPrice, buyTool, keepsake, isOver, dayGoal };

  // ===== 界面 =====
  let host = null, api = null, run = null, prev = null, busy = null, screen = 'menu', ask = '';
  const K = () => globalThis.HubCity.kit;
  const pic = (piece, alt) => `<img src="${K().ART}m-${PIECES[piece]}.webp" alt="${alt === undefined ? NAMES[piece] : alt}" draggable="false">`;
  const coin = (n) => `<span class="cr-price"><img src="${K().ART}coin.webp" alt="金币" width="18" height="18">${K().num(n)}</span>`;
  const calm = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
  const live = () => run && !run.paid;
  const today = () => K().dateKey();
  const dayDone = () => !!(K().S.day[today()] || {}).map;
  const save = () => { const copy = run; K().commit(s => { s.run = copy; return true; }); };

  function menu() {
    const n = K().S.n, goal = dayGoal(today()), old = live() ? run : null, made = [4, 5, 6, 7, 8, 9];
    return `<div class="mg-menu"><div class="mg-card"><h3>开荒</h3><p class="cr-note">三个一样的挨在一起，就合成更高一级。从草丛一路盖到天空城；盖出的房子，收工时能带一座回城里住人。</p>
        <div class="mg-chain" aria-hidden="true">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map(p => pic(p, '')).join('<i></i>')}</div>
        ${old ? `<button type="button" class="cr-btn go" data-mg="resume">接着下 · ${K().num(old.score)} 分</button>` : ''}
        <button type="button" class="cr-btn${old ? '' : ' go'}" data-mg="free">${old ? '重开一局' : '开一局'}</button>
        <button type="button" class="cr-btn" data-mg="day">今日地图：盖出${NAMES[goal.piece]} ${dayDone() ? '（已完成）' : `+${goal.coins} 金币`}</button></div>
      <div class="mg-card"><h4>我的纪录</h4><dl class="cr-facts"><div><dt>最高分</dt><dd>${K().num(n.best || 0)}</dd></div><div><dt>开过几局</dt><dd>${n.games || 0}</dd></div><div><dt>合成次数</dt><dd>${K().num(n.merges || 0)}</dd></div></dl>
        <ul class="mg-album">${made.map(p => `<li class="${n['m' + p] ? '' : 'none'}">${pic(p, '')}<b>${n['m' + p] ? NAMES[p] : '还没盖出过'}</b><small>${n['m' + p] ? `${n['m' + p]} 座` : ''}</small></li>`).join('')}</ul></div></div>`;
  }
  const cellName = (c) => `第 ${Math.floor(c / N) + 1} 行第 ${c % N + 1} 列，${run.b[c] ? NAMES[run.b[c]] : '空地'}`;
  function board() {
    const goal = run.kind === 'day' ? dayGoal(run.date) : null;
    return `<div class="mg-play"><div class="mg-side"><div class="mg-score"><span><small>分数</small><b id="mgScore"></b></span><span><small>这局赚到</small><b id="mgCoins"></b></span></div>
        ${goal ? `<p class="mg-goal">今日目标：盖出 ${pic(goal.piece, '')}${NAMES[goal.piece]}</p>` : ''}
        <div class="mg-hand"><div class="mg-cur"><small>手里</small><span id="mgCur"></span><b id="mgName"></b></div><button type="button" class="mg-hold" data-mg="swap" aria-label="和小碟里的对调"><small>小碟 · 对调</small><span id="mgHold"></span></button></div>
        <p class="mg-tip" id="mgTip" role="status"></p></div>
      <div class="mg-mid"><div class="mg-board" id="mgBoard">${Array.from({ length: CELLS }, (_, c) => `<button type="button" data-cell="${c}"></button>`).join('')}</div></div>
      <div class="mg-tools">${[['undo', '退一步'], ['crystal', '水晶'], ['hammer', '锤子']].map(([k, name]) => `<button type="button" class="cr-btn sm" data-mg="${k}">${k === 'undo' ? '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h10a5 5 0 0 1 0 10H8M4 9l4-4M4 9l4 4"/></svg>' : pic(k === 'crystal' ? CRYSTAL : HAMMER, '')}<span>${name}<small id="mgP${k}"></small></span></button>`).join('')}<button type="button" class="cr-btn sm" data-mg="end">收工</button></div></div>`;
  }
  function paintCells(b) {
    host.querySelectorAll('[data-cell]').forEach((cell, c) => {
      const p = b[c];
      if (cell.dataset.p !== String(p)) { cell.dataset.p = p; cell.innerHTML = p ? pic(p, '') : ''; }
      const hint = !run.over && !p && run.cur !== HAMMER && (run.cur === CRYSTAL ? crystalAs(b, c) !== ROCK || canMerge(b, c, ROCK) : canMerge(b, c, run.cur));
      cell.className = `${(c + Math.floor(c / N)) % 2 ? 'odd' : ''}${hint ? ' hint' : ''}${p === SLIME ? ' slime' : ''}${run.cur === HAMMER && p ? ' target' : ''}${OPEN[p] && run.cur !== HAMMER ? ' open' : ''}`;
      cell.setAttribute('aria-label', cellName(c) + (hint ? '，放这里能合成' : ''));
    });
  }
  function paintSide() {
    const el = (id) => host.querySelector('#' + id);
    el('mgScore').textContent = K().num(run.score); el('mgCoins').textContent = K().num(run.coins);
    el('mgCur').innerHTML = pic(run.cur, ''); el('mgName').textContent = NAMES[run.cur];
    el('mgHold').innerHTML = run.hold ? pic(run.hold) : '<em>空</em>';
    el('mgTip').textContent = NOTES[run.cur] || (run.b.some(p => OPEN[p]) ? '点一下宝箱，把钱拿出来' : run.turn < 3 ? '会亮的格子，放下去就能合成' : '');
    for (const tool of ['undo', 'crystal', 'hammer']) { const price = toolPrice(run, tool); el('mgP' + tool).textContent = K().num(price); host.querySelector(`[data-mg="${tool}"]`).disabled = R.coins(K().S) < price || (tool === 'undo' && !prev); }
  }
  function paint() {
    if (screen === 'menu') { host.innerHTML = head('开荒') + menu(); return; }
    if (!host.querySelector('#mgBoard')) host.innerHTML = head(run.kind === 'day' ? '今日地图' : '开荒') + board() + '<div class="cr-veil" id="mgOver" hidden></div>';
    paintCells(run.b); paintSide(); over();
  }
  const head = (title) => `<header class="cr-top"><button type="button" class="cr-round" data-mg="back" aria-label="${screen === 'menu' ? '回到城市' : '回到开荒首页'}"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="m14.500 5-7 7 7 7"/></svg></button><h2>${title}</h2><span class="cr-gap"></span><span class="cr-money" id="mgMoney">${coin(R.coins(K().S))}</span></header>`;
  const money = () => { const m = host.querySelector('#mgMoney'); if (m) m.innerHTML = coin(R.coins(K().S)); };

  // 一局完了，或者点了收工：先看结果，再决定退一步还是收下。
  function over() {
    const box = host.querySelector('#mgOver');
    box.hidden = !(run.over || ask === 'end');
    if (box.hidden) return;
    const keep = keepsake(run), best = run.score > (K().S.n.best || 0), undo = toolPrice(run, 'undo');
    box.innerHTML = `<div class="cr-win"><h3>${run.over ? '放不下了' : '收工？'}</h3><p>${K().num(run.score)} 分${best ? '，新纪录' : ''}</p><div class="cr-prizes"><span>${coin(run.coins)}</span>${keep ? pic(PIECES.indexOf(keep), '') : ''}</div>
      <p class="cr-note">${keep ? `${NAMES[PIECES.indexOf(keep)]}会搬回城里，点「布置 → 民居」就能摆` : '这局没盖出房子，盖到小木屋就能带回城里'}</p>
      <button type="button" class="cr-btn go" data-mg="take">收下${keep ? '，回城摆上' : '，回城'}</button><button type="button" class="cr-btn" data-mg="again">收下，再来一局</button>
      ${run.over ? (prev && R.coins(K().S) >= undo ? `<button type="button" class="cr-link" data-mg="undo">退一步（${undo} 金币）</button>` : '') : '<button type="button" class="cr-link" data-mg="keep">再玩会儿</button>'}</div>`;
  }
  function settleRun() {
    if (!live()) return '';
    const keep = keepsake(run), done = Object.assign({}, run, { paid: 1, over: 1, at: Math.max(Date.now(), run.at + 1) });
    K().commit(s => { R.earn(s, run.coins); if (keep) R.give(s, keep); R.add(s, 'games'); s.n.best = Math.max(s.n.best || 0, run.score); s.run = done; return true; });
    run = done; prev = null; ask = '';
    return keep;
  }
  function begin(kind) {
    settleRun();
    const date = today();
    run = start({ now: Date.now(), kind, date: kind === 'day' ? date : '', seed: kind === 'day' ? dayGoal(date).seed : Math.floor(Math.random() * 4294967296) });
    prev = null; ask = ''; screen = 'play'; host.innerHTML = ''; save(); paint();
  }

  // 动画只是把已经算好的结果演一遍；演到一半又点了，就直接跳到结果。
  async function act(events) {
    const cells = Array.from(host.querySelectorAll('[data-cell]')), me = { stop: false }, b = prevBoard.slice();
    busy = me;
    const at = (c) => { const r = cells[c].getBoundingClientRect(); return [r.left, r.top]; };
    const slide = (from, to, ms) => { const im = cells[from].firstElementChild; if (!im) return null; const [ax, ay] = at(from), [bx, by] = at(to); return im.animate([{ transform: 'none' }, { transform: `translate(${bx - ax}px, ${by - ay}px)` }], { duration: ms, easing: 'ease-in', fill: 'forwards' }).finished; };
    const pop = (c, big) => { const im = cells[c].firstElementChild; if (im) im.animate([{ transform: 'scale(.3)' }, { transform: `scale(${big ? 1.32 : 1.14})`, offset: .6 }, { transform: 'none' }], { duration: big ? 260 : 170, easing: 'ease-out' }); };
    for (const ev of events) {
      if (me.stop) return;
      if (ev.type === 'put') { b[ev.to] = ev.piece; paintCells(b); pop(ev.to); api.play('put'); }
      else if (ev.type === 'smash') { b[ev.to] = ev.piece === SLIME ? JELLY : 0; paintCells(b); api.play('boom'); }
      else if (ev.type === 'open') { b[ev.to] = 0; paintCells(b); api.play('coin'); }
      else if (ev.type === 'merge') {
        if (!calm()) await Promise.all(ev.from.map(c => slide(c, ev.to, 150)));
        if (me.stop) return;
        for (const c of ev.from) b[c] = 0;
        b[ev.to] = ev.made; host.querySelectorAll('[data-cell]').forEach(c => { if (ev.from.includes(+c.dataset.cell)) c.dataset.p = ''; });
        paintCells(b); pop(ev.to, true); api.play(ev.made >= 5 && ev.made <= 9 ? 'big' : 'match', 1 + ev.chain * .1);
        if (navigator.vibrate && !calm()) navigator.vibrate(12);
        if (!calm()) await new Promise(r => setTimeout(r, 130));
      } else if (ev.type === 'trap') { for (const c of ev.cells) b[c] = JELLY; paintCells(b); ev.cells.forEach(c => pop(c)); api.play('pop'); }
      else if (ev.type === 'walk') {
        b[ev.from] = 0; b[ev.to] = SLIME;
        if (!calm()) slide(ev.from, ev.to, 130);
      }
    }
    if (events.some(ev => ev.type === 'walk') && !calm()) await new Promise(r => setTimeout(r, 135));
    if (!me.stop) { busy = null; cells.forEach(c => { if (c.firstElementChild && c.firstElementChild.getAnimations().length) c.dataset.p = ''; }); paint(); }
  }
  let prevBoard = [];
  function tap(c) {
    if (busy) { busy.stop = true; busy = null; host.querySelectorAll('[data-cell]').forEach(x => { x.dataset.p = ''; }); paint(); }
    const next = play(run, c, Date.now());
    if (!next) { api.play('no'); const cell = host.querySelector(`[data-cell="${c}"]`); if (cell && !calm()) cell.animate([{ transform: 'none' }, { transform: 'translateX(-4px)' }, { transform: 'translateX(4px)' }, { transform: 'none' }], { duration: 180 }); return; }
    prevBoard = run.b; prev = next.events[0].type === 'open' ? prev : run; run = next.run;
    const merges = next.events.filter(ev => ev.type === 'merge'), goal = run.kind === 'day' && run.date === today() && !dayDone() ? dayGoal(run.date) : null, won = goal && run.top >= goal.piece, copy = run;
    K().commit(s => {
      if (merges.length) { R.add(s, 'merges', merges.length); R.addDay(s, today(), 'merge', merges.length); }
      for (const ev of merges) if (ev.made >= 4 && ev.made <= 9) R.add(s, 'm' + ev.made);
      if (won) { R.earn(s, goal.coins); R.addDay(s, today(), 'map'); }
      s.run = copy;
      return true;
    });
    money(); paintSide();
    act(next.events);
    if (won) api.reward('今日地图完成', `盖出了${NAMES[goal.piece]}，奖励 ${goal.coins} 金币`, '这张图还能接着下', ['m-' + PIECES[goal.piece], 'coin']);
  }
  function tool(kind) {
    const price = toolPrice(run, kind);
    if ((kind === 'undo' && !prev) || !K().commit(s => R.pay(s, price))) return api.play('no');
    if (busy) { busy.stop = true; busy = null; }
    run = kind === 'undo' ? Object.assign({}, prev, { at: Math.max(Date.now(), run.at + 1), over: 0, tools: Object.assign({}, run.tools, { undo: run.tools.undo + 1 }) }) : buyTool(run, kind, Date.now());
    if (kind === 'undo') prev = null;
    ask = ''; host.querySelectorAll('[data-cell]').forEach(x => { x.dataset.p = ''; });
    save(); money(); paint(); api.play('pop');
  }
  const DO = {
    back: () => { if (busy) { busy.stop = true; busy = null; } if (screen === 'menu') api.toCity(''); else { screen = 'menu'; ask = ''; host.innerHTML = ''; paint(); } },
    free: () => { if (live() && run.turn && ask !== 'free') { ask = 'free'; const b = host.querySelector('[data-mg="free"]'); b.textContent = '这局先收工，再点一次重开'; return; } begin('free'); },
    day: () => { if (live() && run.kind === 'day' && run.date === today()) return DO.resume(); if (live() && run.turn && ask !== 'day') { ask = 'day'; host.querySelector('[data-mg="day"]').textContent = '手上这局先收工，再点一次开图'; return; } begin('day'); },
    resume: () => { screen = 'play'; ask = ''; host.innerHTML = ''; paint(); },
    swap: () => { const next = swap(run, Date.now()); if (next) { run = next; save(); api.play('pop'); paint(); } },
    undo: () => tool('undo'), crystal: () => tool('crystal'), hammer: () => tool('hammer'),
    end: () => { ask = 'end'; over(); }, keep: () => { ask = ''; over(); },
    take: () => { const keep = settleRun(); screen = 'menu'; api.play('coin'); api.toCity(keep); }, again: () => { settleRun(); api.play('coin'); begin('free'); },
  };
  function open(box, kit) {
    if (host !== box) {
      host = box;
      box.addEventListener('click', (ev) => {
        const b = ev.target.closest('button');
        if (!b || b.disabled) return;
        if (b.dataset.cell !== undefined) tap(+b.dataset.cell); else if (b.dataset.mg) DO[b.dataset.mg]();
      });
      box.addEventListener('keydown', (ev) => {   // 方向键在棋盘上走
        const at = ev.target.dataset && ev.target.dataset.cell, d = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -N, ArrowDown: N }[ev.key];
        if (at === undefined || !d) return;
        const to = box.querySelector(`[data-cell="${+at + d}"]`);
        if (to) { ev.preventDefault(); to.focus(); }
      });
    }
    api = kit; run = K().S.run; prev = null; busy = null; ask = '';
    screen = live() && run.turn ? 'play' : 'menu'; host.innerHTML = ''; paint();
  }

  return { rules, open };
})();
