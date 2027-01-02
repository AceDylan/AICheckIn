/* 数字城市的首页卡片。
 *
 * 城市并进了 HaloWebUI 的「星港建设」（玩法、存档都在那边）；这里只画一张它现在的样子，并给三个直达入口。
 * 数据是 tools/sync_city.py 送来的整数和摆放：楼高按真实完成的项目建议算，不含任何任务正文。
 * 画是静止的，只在数据变了、图到了、尺寸变了时重画。地图、楼层和装饰大小与星港的 ground.ts / city-data.ts / base-draw.ts 一致。
 */
globalThis.HubCity = (() => {
  'use strict';
  const ART = '/static/city/', INK = '#2a1440';
  const el = (id) => document.getElementById(id);
  const num = (n) => Math.round(n).toLocaleString('en-US');

  // ===== 地图：21×21 格，每 4 格一条路，路之间是 3×3 的地块；中间九块一开始就有 =====
  const SIZE = 21, TW = 32, TH = 16;   // 半格的宽、高
  const LOTS = [
    { id: 'tower', block: '1-1', project: 'HaloWebUI' }, { id: 'lab', block: '2-1', project: 'Hermes' }, { id: 'power', block: '3-1', project: 'llm-gateway' },
    { id: 'library', block: '1-2', project: 'WebObsidian' }, { id: 'plaza', block: '3-2', project: 'Hub' },
    { id: 'studio', block: '1-3', project: 'HaloCamera' }, { id: 'port', block: '2-3', project: '综合与基建' }, { id: 'radar', block: '3-3', project: 'cfsm-sao' },
  ];
  const CORE = ['1-1', '2-1', '3-1', '1-2', '2-2', '3-2', '1-3', '2-3', '3-3'], HOUSES = new Set(LOTS.map(l => l.block));
  const isRoad = (x, y) => x % 4 === 0 || y % 4 === 0;
  const blockAt = (x, y) => (isRoad(x, y) ? '' : `${(x - 1) >> 2}-${(y - 1) >> 2}`);
  const originOf = (block) => block.split('-').map(v => +v * 4 + 1);
  // 路跟着地块走：挨着（含斜角）任何一块已有的地，这格路就在。
  function hasTile(land, x, y) {
    if (x < 0 || y < 0 || x >= SIZE || y >= SIZE) return false;
    const side = (v) => (v % 4 === 0 ? [v / 4 - 1, v / 4] : [(v - 1) >> 2]);
    return side(x).some(bx => side(y).some(by => land.has(`${bx}-${by}`)));
  }
  const iso = (x, y) => [(x - y) * TW, (x + y) * TH];

  // ===== 楼和摆设 =====
  const FLOORS = [0, 1, 3, 6, 10, 16, 25, 40, 60, 85, 115, 150, 200, 260, 330, 410, 500];
  const POP = { cabin: 2, cottage: 5, villa: 12, clock: 30, castle: 80, sky: 200 };
  const GLOW = new Set(['lamp', 'fountain', 'crystal', 'snack', 'holo', 'star', 'wheel', 'lantern', 'swing', 'tent', 'pond', 'arcade', 'piano', 'tower', 'gate', 'ferris', 'dragon', 'cart', 'mushroom', 'lighthouse', 'carousel', ...Object.keys(POP)]);
  const WIDTHS = {
    tree: .9, lamp: .7, wheel: 1.72, balloon: 1.4, arch: 1.3, sakura: 1.15, star: .95, swing: 1.4, pond: 1.24, snack: 1.16, bench: 1.14, tent: 1.3, arcade: .98, piano: 1.2, rocketride: 1.2, tower: 1.34,
    gate: 1.4, ferris: 1.6, dragon: 1.3, carousel: 1.56, windmill: 1.4, lighthouse: 1.22, mushroom: 1.14, books: 1.02, icecream: 1.04, palm: 1.1, patch: 1.1, cabin: 1.2, cottage: 1.26, villa: 1.36, clock: 1.44, castle: 1.56, sky: 1.64,
  };
  /* city = { 楼: [完成, 其中修复, 最近一次, 近 7 天, 待处理] }；yard = { land: 填出来的地块, map: { "x-y": 装饰（镜像的带 .f） }, gift: { 楼: 礼包拆到第几项 } } */
  function model(city, yard) {
    const y = yard || {}, land = new Set(CORE.concat(y.land || [])), gift = y.gift || {};
    const lots = LOTS.map(lot => {
      const [done = 0, , , week = 0, open = 0] = (city && city[lot.id]) || [], floor = FLOORS.filter(v => done >= v).length - 1;
      return { lot, done, week, open, floor, tier: floor >= 8 ? 3 : floor >= 4 ? 2 : 1, fresh: yard ? Math.max(0, done - (gift[lot.id] || 0)) : 0 };
    });
    const put = Object.entries(y.map || {}).map(([spot, text]) => {
      const [x, z] = spot.split('-').map(Number), [kind, flip] = text.split('.');
      return { x, y: z, kind, flip: !!flip };
    }).filter(t => { const b = blockAt(t.x, t.y); return b && land.has(b) && !HOUSES.has(b); });
    const things = put.filter(t => t.kind !== 'road'), roads = new Set(put.filter(t => t.kind === 'road').map(t => `${t.x}-${t.y}`));   // 自己铺的路画在地面上
    const sum = (key) => lots.reduce((n, l) => n + l[key], 0);
    return { land, lots, things, roads, floors: sum('floor'), done: sum('done'), week: sum('week'), open: sum('open'), fresh: sum('fresh'), pop: things.reduce((n, t) => n + (POP[t.kind] || 0), 0) };
  }

  // ===== 图片 =====
  const pics = new Map();
  let artTimer = 0;
  function pic(name) {
    let p = pics.get(name);
    if (!p) {
      p = new Image();
      p.decoding = 'async';
      p.onload = () => { p.ready = true; if (!artTimer) artTimer = setTimeout(() => { artTimer = 0; drawCard(); }, 60); };
      p.src = ART + name + '.webp';
      pics.set(name, p);
    }
    return p.ready ? p : null;
  }

  // ===== 昼夜和天气 =====
  function phase() {
    const h = new Date().getHours() + new Date().getMinutes() / 60;
    return h < 5.5 || h >= 19 ? 'night' : h < 7 || h >= 17 ? 'dusk' : 'day';
  }
  function weatherKind() {
    const w = typeof WEATHER !== 'undefined' && WEATHER.data && WEATHER.data.now, c = w ? w.code : -1;
    return (c >= 71 && c <= 77) || c === 85 || c === 86 ? 'snow' : (c >= 51 && c <= 67) || (c >= 80 && c <= 82) || c >= 95 ? 'rain' : '';
  }

  // ===== 画面 =====
  // 地面整块先画好存着，地块变了才重画。
  const HALF = SIZE * TW, TALL = SIZE * 2 * TH, PAD = 60, GS = 1.5;
  let ground = null, groundKey = '';
  function groundPic(land, roads) {
    const key = Array.from(land).sort().join() + '|' + Array.from(roads).join(), way = (x, y) => isRoad(x, y) || roads.has(`${x}-${y}`);
    if (ground && groundKey === key) return ground;
    const c = document.createElement('canvas');
    c.width = (HALF * 2 + PAD * 2) * GS; c.height = (TALL + PAD * 2) * GS;
    const g = c.getContext('2d'), tiles = [];
    g.scale(GS, GS); g.translate(HALF + PAD, PAD); g.lineJoin = 'round';
    for (let y = 0; y < SIZE; y++) for (let x = 0; x < SIZE; x++) if (hasTile(land, x, y)) tiles.push([x, y]);
    const over = (cells, grow, dy = 0) => {
      const p = new Path2D();
      for (const [x, y] of cells) { const [sx, sy] = iso(x, y); p.moveTo(sx, sy - grow / 2 + dy); p.lineTo(sx + TW + grow, sy + TH + dy); p.lineTo(sx, sy + 2 * TH + grow / 2 + dy); p.lineTo(sx - TW - grow, sy + TH + dy); p.closePath(); }
      return p;
    };
    const paint = (path, fill, width) => { if (width) { g.strokeStyle = INK; g.lineWidth = width; g.stroke(path); } g.fillStyle = fill; g.fill(path); };
    for (let d = 26; d >= 1; d -= 2) paint(over(tiles, 3, d), d > 18 ? '#a585dd' : '#c7a7ee', d === 26 ? 5 : 0);
    paint(over(tiles, 3), '#93d86b', 5);
    for (const [x, y] of tiles) paint(over([[x, y]], way(x, y) ? .8 : .5), way(x, y) ? ((x + y) % 2 ? '#f7e6c6' : '#f1dcb6') : (x + y) % 2 ? '#93d86b' : '#86cd60');
    ground = c; groundKey = key;
    return c;
  }
  let glow = null;
  function glowPic() {
    if (glow) return glow;
    glow = document.createElement('canvas'); glow.width = glow.height = 128;
    const g = glow.getContext('2d'), f = g.createRadialGradient(64, 64, 4, 64, 64, 64);
    f.addColorStop(0, 'rgba(255,214,130,.85)'); f.addColorStop(.4, 'rgba(255,186,90,.32)'); f.addColorStop(1, 'rgba(255,170,70,0)');
    g.fillStyle = f; g.fillRect(0, 0, 128, 128);
    return glow;
  }
  function badge(g, text, x, y, fill) {
    g.font = '800 15px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    const w = Math.max(24, g.measureText(text).width + 14);
    g.beginPath(); g.roundRect(x - w / 2, y - 12, w, 24, 12); g.fillStyle = fill; g.fill(); g.lineWidth = 2.5; g.strokeStyle = INK; g.stroke();
    g.fillStyle = INK; g.fillText(text, x, y + 1);
  }
  const PEOPLE = [[0, 8.5, 6.4], [1, 10.4, 12.6], [2, 12.6, 10.2]];   // 路口上站三个人，位置固定

  function paint(g, w, h, dpr, st) {
    const when = phase();
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = '#a9dcf5'; g.fillRect(0, 0, w, h);
    const sky = pic('sky');
    if (sky) { const k = Math.max(w / sky.width, h / sky.height); g.drawImage(sky, (w - sky.width * k) / 2, (h - sky.height * k) / 2, sky.width * k, sky.height * k); }
    // 镜头框住现有的地，填了海就自动拉远
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const b of st.land) { const [ox, oy] = originOf(b); x0 = Math.min(x0, iso(ox - 1, oy + 4)[0]); x1 = Math.max(x1, iso(ox + 4, oy - 1)[0]); y0 = Math.min(y0, iso(ox - 1, oy - 1)[1]); y1 = Math.max(y1, iso(ox + 4, oy + 4)[1]); }
    x0 -= 20; x1 += 20; y0 -= 92; y1 += 38;
    const z = Math.min(w / (x1 - x0), h / (y1 - y0), 1.7);
    g.translate(w / 2, h / 2); g.scale(z, z); g.translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
    g.drawImage(groundPic(st.land, st.roads), -HALF - PAD, -PAD, HALF * 2 + PAD * 2, TALL + PAD * 2);

    // 楼、装饰、路人一起按前后排
    const things = st.things.map(t => ({ z: t.x + t.y, deco: t }));
    for (const info of st.lots) { const [ox, oy] = originOf(info.lot.block); things.push({ z: ox + oy + 2, info, ox, oy }); }
    for (const [who, x, y] of PEOPLE) things.push({ z: x + y - 1, who, x, y });
    things.sort((a, b) => a.z - b.z);
    const lights = [], tops = [];
    for (const it of things) {
      if (it.info) {
        const p = pic(`${it.info.lot.id}-${it.info.tier}`), [cx, by] = iso(it.ox + 3, it.oy + 3), pw = 196, ph = p ? p.height * pw / p.width : 150;
        if (p) g.drawImage(p, cx - pw / 2, by - ph + 7, pw, ph);
        lights.push([cx, by - ph * .45, 118]);
        tops.push([it.info, cx, by, by - ph]);
      } else if (it.deco) {
        const d = it.deco, p = pic('deco-' + d.kind);
        if (!p) continue;
        const [x, foot] = iso(d.x + 1, d.y + 1), pw = TW * 2 * (WIDTHS[d.kind] || .88), ph = p.height * pw / p.width, top = foot - TH * .44 - ph;
        g.save(); g.translate(x, top); if (d.flip) g.scale(-1, 1); g.drawImage(p, -pw / 2, 0, pw, ph); g.restore();
        if (GLOW.has(d.kind)) lights.push([x, top + ph * .5, 56]);
      } else {
        const p = pic('pilot-' + it.who), [x, y] = iso(it.x, it.y);
        g.fillStyle = 'rgba(42,20,64,.2)'; g.beginPath(); g.ellipse(x, y, 13, 5, 0, 0, 7); g.fill();
        if (p) g.drawImage(p, x - p.width * 23 / p.height, y - 44, p.width * 46 / p.height, 46);
      }
    }
    // 天色盖一层，再把灯点上
    if (when !== 'day') {
      g.save(); g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.globalCompositeOperation = 'multiply'; g.fillStyle = when === 'night' ? '#7f88d6' : '#ffc79a'; g.fillRect(0, 0, w, h);
      g.restore(); g.save(); g.globalCompositeOperation = 'lighter'; g.globalAlpha = when === 'night' ? .46 : .22;
      for (const [x, y, r] of lights) g.drawImage(glowPic(), x - r, y - r, r * 2, r * 2);
      g.restore();
    }
    // 楼边的工地（几条建议等着拿主意）和楼顶的竣工礼包
    for (const [info, cx, by, top] of tops) {
      const site = info.open && pic('site'), gift = info.fresh && pic('gift'), gy = Math.max(top + 20, by - 170);
      if (site) { g.drawImage(site, cx - 83, by - 83, 42, 42 * site.height / site.width); badge(g, String(info.open), cx - 45, by - 79, '#ff8fa0'); }
      if (gift) { g.drawImage(gift, cx + 24, gy - 20, 40, 40 * gift.height / gift.width); if (info.fresh > 1) badge(g, '×' + info.fresh, cx + 66, gy + 16, '#ffd9e6'); }
    }
    const wet = weatherKind();
    if (!wet) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.strokeStyle = 'rgba(255,255,255,.55)'; g.fillStyle = 'rgba(255,255,255,.9)'; g.lineWidth = 1.4; g.beginPath();
    for (let k = 0; k < w * h / 9000; k++) {   // 位置按序号散开，重画时不跳
      const x = (k * 137.5) % w, y = (k * 79.3) % h;
      if (wet === 'rain') { g.moveTo(x, y); g.lineTo(x - 3, y + 14); } else { g.moveTo(x + 2, y); g.arc(x, y, 2, 0, 7); }
    }
    if (wet === 'rain') g.stroke(); else g.fill();
  }

  // ===== 卡片 =====
  let CITY = null, YARD = null, shown = '', watch = null;
  function news(st) {
    const out = [], most = (key) => st.lots.filter(l => l[key]).sort((a, b) => b[key] - a[key]), fresh = most('fresh');
    if (st.fresh) out.push(['gift', `${fresh.slice(0, 2).map(l => l.lot.project).join('、')}${fresh.length > 2 ? ` 等 ${fresh.length} 处` : ''} 新竣工 ${num(st.fresh)} 项，礼包没拆`]);
    if (st.open) out.push(['site', `${st.open} 条建议等你拿主意：${most('open').slice(0, 3).map(l => `${l.lot.project} ${l.open}`).join('、')}`]);
    if (!out.length) out.push(['calm', `近 7 天竣工 ${st.week} 项，城里一切都好`]);
    return out;
  }
  function drawCard() {
    const canvas = el('cityCanvas');
    if (!canvas || !CITY || !canvas.clientWidth) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    paint(canvas.getContext('2d'), w, h, dpr, model(CITY, YARD));
  }
  function render(city, yard) {
    CITY = city || null; YARD = yard || null;
    const box = el('cityBox'), meta = el('deckCityMeta');
    if (!box) return;
    if (!CITY) {
      shown = ''; box.innerHTML = '<div class="deck-state">进度还没同步过来。项目建议完成后，这里会长出一座城。</div>';
      if (meta) meta.textContent = '';
      return;
    }
    if (!el('cityCanvas')) {
      box.innerHTML = `<button type="button" class="city-scene" data-city="city" aria-label="进入数字城市"><canvas id="cityCanvas" aria-hidden="true"></canvas><span class="city-tag" id="cityTag"></span></button>
        <ul class="city-news" id="cityNews"></ul>
        <div class="city-acts"><button type="button" class="btn sm" data-city="city">进城</button><button type="button" class="btn ghost sm" data-city="reclaim">开荒</button><button type="button" class="btn ghost sm" data-city="collect">去收星币</button></div>`;
      if (watch) watch.disconnect();
      if (typeof ResizeObserver === 'function') { watch = new ResizeObserver(drawCard); watch.observe(el('cityCanvas')); }
    }
    const st = model(CITY, YARD), key = JSON.stringify([CITY, YARD, phase(), weatherKind()]);
    if (key === shown) return;
    shown = key;
    el('cityTag').innerHTML = `<b>${st.floors} 层</b>${st.pop ? `住着 ${num(st.pop)} 人` : '数字城区'}`;
    el('cityNews').innerHTML = news(st).map(([kind, text]) => `<li class="is-${kind}">${escapeHtml(text)}</li>`).join('');
    if (meta) meta.textContent = `${num(st.done)} 项竣工`;
    drawCard();
  }
  function summary() {
    if (!CITY) return '';
    const st = model(CITY, YARD);
    return st.fresh ? `${num(st.fresh)} 个礼包` : st.open ? `${st.open} 条建议` : `${st.floors} 层`;
  }

  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#cityBox [data-city]');
    if (b && !openInChat('/port/' + b.dataset.city)) toast('城市在「AI 聊天」里，先在设置里填好聊天地址', 'err');
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && CITY) render(CITY, YARD); });

  return { render, summary, model, LOTS, WIDTHS, POP };
})();
