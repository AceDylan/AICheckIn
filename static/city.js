/* 数字城市：首页卡片、城市画面、存档收发。
 *
 * 一座画在 canvas 上的等距小岛。楼按真实完成的项目建议长高，其余（装饰、填海、心愿、开荒）是玩出来的，规则见 city-rules.js。
 * 卡片上是一张静止的画，只在数据变了、图到了、尺寸变了时重画，不循环播放；点进去才加载 city-room.js / city-merge.js / city-room.css。
 * 存档 S 随改随存：commit() 改完攒 0.8 秒发一次 PUT /api/city/game，服务端按同一套规则合并后回一份，这里再合回来。
 * 安全：画面和文案都来自静态目录与整数，不含任何任务正文。
 */
globalThis.HubCity = (() => {
  'use strict';
  const R = globalThis.CityRules, ART = '/static/city/';
  const el = (id) => document.getElementById(id);
  const num = (n) => Math.round(n).toLocaleString('en-US');

  // ===== 图片 =====
  const pics = new Map(), waitingForArt = new Set();
  let artTimer = 0;
  function pic(name) {
    let p = pics.get(name);
    if (!p) {
      p = new Image();
      p.decoding = 'async';
      p.onload = () => {
        p.ready = true;
        if (!artTimer) artTimer = setTimeout(() => { artTimer = 0; waitingForArt.forEach(fn => fn()); }, 60);
      };
      p.src = ART + name + '.webp';
      pics.set(name, p);
    }
    return p.ready ? p : null;
  }

  // ===== 存档 =====
  let S = null, CITY = null, dirty = false, timer = 0, busy = false, told = false;
  const listeners = new Set();
  const pad = (n) => String(n).padStart(2, '0');
  const dateKey = (d = new Date()) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const changed = () => listeners.forEach(fn => fn());
  // fn 就地改 S，回一个真值表示改了。
  function commit(fn) {
    const out = fn(S);
    if (out) { dirty = true; clearTimeout(timer); timer = setTimeout(flush, 800); changed(); }
    return out;
  }
  async function flush(leaving) {
    clearTimeout(timer);
    if (!dirty || (busy && !leaving) || !S) return;
    dirty = false; busy = true;
    const data = await deckApi('/api/city/game', 'PUT', { save: S }, leaving === true);
    busy = false;
    if (data.ok && data.save) { S = R.join(S, data.save); STATE.city_game = data.save; told = false; if (dirty) timer = setTimeout(flush, 800); return; }
    dirty = true;
    if (!told) { told = true; toast('城市没存上：' + (data.error || '网络错误') + '。会自动再试', 'err'); }
    timer = setTimeout(flush, 15000);
  }

  // 今天有没有办成一件真事：勾掉待办、戒烟打卡、项目竣工，都是页面上已有的数据。
  function realToday() {
    const day = dateKey(), start = new Date(); start.setHours(0, 0, 0, 0);
    const todo = !STATE.todos_locked && Array.isArray(STATE.todos) && STATE.todos.some(t => t.done && String(t.done_at || '').startsWith(day));
    const smoke = ((STATE.deck && STATE.deck.smoke && STATE.deck.smoke.days) || []).includes(day);
    return !!(todo || smoke || R.LOTS.some(l => R.rowOf(CITY, l.id).latest * 1000 >= start.getTime()));
  }

  // ===== 昼夜和天气 =====
  const SKIES = { auto: '跟着时间', day: '白天', dusk: '黄昏', night: '夜晚' };
  let sky = 'auto';
  try { const saved = localStorage.getItem('bh_city_sky2'); if (SKIES[saved]) sky = saved; } catch (_) { /* 存不了就每次跟着时间 */ }
  function setSky(value) { sky = value; try { localStorage.setItem('bh_city_sky2', value); } catch (_) { /* 同上 */ } changed(); }
  function phase() {
    if (sky !== 'auto') return sky;
    const h = new Date().getHours() + new Date().getMinutes() / 60;
    return h < 5.5 || h >= 19 ? 'night' : h < 7 || h >= 17 ? 'dusk' : 'day';
  }
  function weatherKind() {
    const w = typeof WEATHER !== 'undefined' && WEATHER.data && WEATHER.data.now, c = w ? w.code : -1;
    return (c >= 71 && c <= 77) || c === 85 || c === 86 ? 'snow' : (c >= 51 && c <= 67) || (c >= 80 && c <= 82) || c >= 95 ? 'rain' : '';
  }

  // ===== 画面 =====
  const TW = 32, TH = 16, INK = '#2a1440';   // 半格的宽、高
  const iso = (x, y) => [(x - y) * TW, (x + y) * TH];
  const tileAt = (wx, wy) => [Math.floor((wx / TW + wy / TH) / 2), Math.floor((wy / TH - wx / TW) / 2)];
  const HALF = R.SIZE * TW, TALL = R.SIZE * 2 * TH;
  const diamond = (path, x, y, grow = 0, dy = 0) => {
    const [sx, sy] = iso(x, y), g = grow, h = grow / 2;
    path.moveTo(sx, sy - h + dy); path.lineTo(sx + TW + g, sy + TH + dy); path.lineTo(sx, sy + 2 * TH + h + dy); path.lineTo(sx - TW - g, sy + TH + dy); path.closePath();
  };
  const NEAR = [[[1, 0], [1, 1]], [[1, 1], [0, 1]], [[0, 1], [0, 0]], [[0, 0], [1, 0]]], STEP = [[1, 0], [0, 1], [-1, 0], [0, -1]];

  // 地面整块先画好存着，地块变了才重画。
  const PADX = 70, PADY = 60, GS = 1.5;
  let ground = null, groundKey = '';
  function groundPic(land) {
    const key = Array.from(land).sort().join();
    if (ground && groundKey === key) return ground;
    const c = document.createElement('canvas');
    c.width = (HALF * 2 + PADX * 2) * GS; c.height = (TALL + PADY * 2) * GS;
    const g = c.getContext('2d'), tiles = [];
    g.scale(GS, GS); g.translate(HALF + PADX, PADY); g.lineJoin = 'round';
    for (let y = 0; y < R.SIZE; y++) for (let x = 0; x < R.SIZE; x++) if (R.hasTile(land, x, y)) tiles.push([x, y]);
    const union = (grow, dy) => { const p = new Path2D(); for (const [x, y] of tiles) diamond(p, x, y, grow, dy); return p; };
    const paint = (path, fill, line, width) => { if (line) { g.strokeStyle = line; g.lineWidth = width; g.stroke(path); } g.fillStyle = fill; g.fill(path); };
    paint(union(46, 26), 'rgba(255,255,255,.28)');
    paint(union(34, 24), 'rgba(255,255,255,.62)');
    paint(union(22, 20), '#ffe6ae', '#e2b565', 5);
    for (let d = 16; d >= 1; d -= 1) paint(union(4, d), d > 11 ? '#8a5230' : '#b9784a', d === 16 ? INK : '', 5);
    paint(union(4, 0), '#7fc95c', INK, 5);
    for (const [x, y] of tiles) {
      const road = R.isRoad(x, y), p = new Path2D();
      diamond(p, x, y, road ? 1 : .6);
      g.fillStyle = road ? ((x + y) % 2 ? '#f7e6c6' : '#f1dcb6') : (x + y) % 2 ? '#93d86b' : '#86cd60';
      g.fill(p);
      const [sx, sy] = iso(x, y), r = R.dice(x * 131 + y * 17 + 5);
      if (road) {   // 几块随手铺的石板
        g.fillStyle = 'rgba(176,132,84,.26)';
        for (let k = 0; k < 2; k++) { g.beginPath(); g.ellipse(sx + (r() - .5) * 26, sy + TH + (r() - .5) * 13, 5 + r() * 3, 2.4 + r(), 0, 0, 7); g.fill(); }
      } else if (r() < .7) {   // 草尖和小花
        const fx = sx + (r() - .5) * 34, fy = sy + TH + (r() - .5) * 14;
        g.strokeStyle = 'rgba(58,132,52,.55)'; g.lineWidth = 1.5; g.beginPath(); g.moveTo(fx - 3, fy); g.lineTo(fx - 4, fy - 4); g.moveTo(fx, fy); g.lineTo(fx, fy - 5); g.moveTo(fx + 3, fy); g.lineTo(fx + 4, fy - 4); g.stroke();
        if (r() < .35) { g.fillStyle = r() < .5 ? '#fff7d6' : '#ffc6dc'; g.beginPath(); g.arc(fx + 7, fy - 2, 2.1, 0, 7); g.fill(); }
      }
    }
    // 路沿：路和草地交界处描一道。
    g.strokeStyle = 'rgba(148,98,58,.55)'; g.lineWidth = 2; g.beginPath();
    for (const [x, y] of tiles) if (R.isRoad(x, y)) STEP.forEach(([dx, dy], i) => {
      if (!R.hasTile(land, x + dx, y + dy) || R.isRoad(x + dx, y + dy)) return;
      const [a, b] = NEAR[i], [ax, ay] = iso(x + a[0], y + a[1]), [bx, by] = iso(x + b[0], y + b[1]);
      g.moveTo(ax, ay); g.lineTo(bx, by);
    });
    g.stroke();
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
  function pill(g, text, x, y, { fill = '#fff8e6', ink = INK, size = 13, icon } = {}) {
    g.font = `800 ${size}px "PingFang SC", "Microsoft YaHei", system-ui, sans-serif`;
    const iw = icon ? size + 5 : 0, w = g.measureText(text).width + iw + size, h = size * 1.7;
    g.beginPath(); g.roundRect(x - w / 2, y - h / 2, w, h, h / 2); g.fillStyle = fill; g.fill(); g.lineWidth = 2.5; g.strokeStyle = INK; g.stroke();
    if (icon) g.drawImage(icon, x - w / 2 + size * .4, y - (size + 3) / 2, size + 3, size + 3);
    g.fillStyle = ink; g.textAlign = 'left'; g.textBaseline = 'middle'; g.fillText(text, x - w / 2 + size / 2 + iw, y + 1);
    return w;
  }

  /* 画一帧。v = { w, h, dpr, cam: {x, y, z}, t }；o = { live, build, hover, ghost, walkers, floats, still }。
     返回这一帧里能点的东西（世界坐标，后画的在后面）。 */
  function paint(g, v, st, o = {}) {
    const hots = [], land = R.landSet(S), t = v.t || 0, when = phase(), bob = (k) => (o.live && !o.still ? Math.sin(t / 420 + k) * 4 : 0);
    g.setTransform(v.dpr, 0, 0, v.dpr, 0, 0);
    g.fillStyle = '#35c1da'; g.fillRect(0, 0, v.w, v.h);
    const sea = pic('sea');
    if (sea) { const k = Math.max(v.w / sea.width, v.h / sea.height) * 1.08; g.drawImage(sea, v.w / 2 - sea.width * k / 2 - Math.max(-20, Math.min(20, v.cam.x * .03)), v.h / 2 - sea.height * k / 2 - Math.max(-14, Math.min(14, (v.cam.y - 336) * .03)), sea.width * k, sea.height * k); }
    g.translate(v.w / 2, v.h / 2); g.scale(v.cam.z, v.cam.z); g.translate(-v.cam.x, -v.cam.y);
    g.lineJoin = 'round';
    // 还没填的海：虚线框和牌子
    const price = R.landPrice(S.land.length), offers = o.live ? R.landOffers(S) : [];
    for (const b of offers) {
      const [ox, oy] = R.originOf(b), [cx, cy] = iso(ox + 1.5, oy + 1.5);
      g.beginPath(); g.moveTo(cx, cy - 42); g.lineTo(cx + 84, cy); g.lineTo(cx, cy + 42); g.lineTo(cx - 84, cy); g.closePath();
      g.fillStyle = o.build ? 'rgba(255,255,255,.22)' : 'rgba(255,255,255,.08)'; g.fill(); g.setLineDash([9, 8]); g.lineWidth = 3; g.strokeStyle = o.build ? 'rgba(255,255,255,.9)' : 'rgba(255,255,255,.38)'; g.stroke(); g.setLineDash([]);
      hots.push({ type: 'land', id: b, x: cx, y: cy, hit: (x, y) => Math.abs(x - cx) / 84 + Math.abs(y - cy) / 42 <= 1 || (!!o.build && Math.abs(x - cx) < 40 && y < cy + 24 && y > cy - 56) });
    }
    g.drawImage(groundPic(land), -HALF - PADX, -PADY, HALF * 2 + PADX * 2, TALL + PADY * 2);

    if (o.build) {
      g.lineWidth = 1.5; g.strokeStyle = 'rgba(255,255,255,.8)'; g.fillStyle = 'rgba(255,255,255,.2)';
      for (let y = 0; y < R.SIZE; y++) for (let x = 0; x < R.SIZE; x++) if (R.freeSpot(S, st.map, `${x}-${y}`)) { const p = new Path2D(); diamond(p, x, y, -5); g.fill(p); g.stroke(p); }
    }
    if (o.hover) { const [x, y] = R.spotXY(o.hover), p = new Path2D(); diamond(p, x, y); g.fillStyle = R.freeSpot(S, st.map, o.hover) ? 'rgba(255,240,120,.75)' : 'rgba(255,90,90,.5)'; g.fill(p); }

    // 楼、装饰、路人一起按前后排
    const things = [];
    for (const info of st.lots) { const [ox, oy] = R.originOf(info.lot.block); things.push({ z: ox + oy + 2, info, ox, oy }); }
    for (const [spot, key] of Object.entries(st.map)) { const [x, y] = R.spotXY(spot); things.push({ z: x + y, spot, key, x, y }); }
    if (o.hover && o.ghost && R.freeSpot(S, st.map, o.hover)) { const [x, y] = R.spotXY(o.hover); things.push({ z: x + y, key: o.ghost, x, y, ghost: true }); }
    if (o.build) for (const b of offers) { const [ox, oy] = R.originOf(b); things.push({ z: ox + oy + 2, sign: [ox + 1.5, oy + 1.5] }); }
    for (const w of o.walkers || []) things.push({ z: w.x + w.y - 1, walker: w });
    things.sort((a, b) => a.z - b.z);
    const lights = [], tops = [];
    for (const it of things) {
      if (it.info) {
        const p = pic(`${it.info.lot.id}-${it.info.tier}`), [cx, by] = iso(it.ox + 3, it.oy + 3), w = 196, h = p ? p.height * w / p.width : 150;
        if (p) g.drawImage(p, cx - w / 2, by - h + 7, w, h);
        lights.push([cx, by - h * .45, w * .62], [cx, by - 34, 60]);
        tops.push({ info: it.info, cx, by, top: by - h });
        hots.push({ type: 'lot', id: it.info.lot.id, x: cx, y: by - h, hit: (x, y) => (Math.abs(x - cx) / 96 + Math.abs(y - (by - 48)) / 48 <= 1) || (Math.abs(x - cx) < 58 && y > by - h + 10 && y < by - 40) });
      } else if (it.sign) {
        const p = pic('d-sign'), [cx, cy] = iso(...it.sign);
        if (p) g.drawImage(p, cx - 24, cy - 52, 48, 48 * p.height / p.width);
        pill(g, num(price), cx, cy + 13, { icon: pic('coin'), fill: R.coins(S) >= price ? '#fff1a8' : '#f1ead9' });
      } else if (it.walker) {
        const w = it.walker, p = pic('pilot-' + w.who), [x, y] = iso(w.x, w.y), h = 46, wide = p ? p.width * h / p.height : 30, hop = o.live && w.going ? Math.abs(Math.sin(t / 130 + w.who)) * 4 : 0;
        g.fillStyle = 'rgba(42,20,64,.2)'; g.beginPath(); g.ellipse(x, y, 13, 5, 0, 0, 7); g.fill();
        if (p) { g.save(); g.translate(x, y - hop); if (w.left) g.scale(-1, 1); g.drawImage(p, -wide / 2, -h + 2, wide, h); g.restore(); }
        hots.push({ type: 'walker', id: w.who, x, y: y - h, hit: (a, b) => Math.abs(a - x) < 18 && b < y + 6 && b > y - h - 4 });
      } else {
        const d = R.DECO.get(it.key), p = pic(d.art), [x, y] = iso(it.x + .5, it.y + .5), w = 58 * d.size, h = p ? p.height * w / p.width : 50, pop = it.spot && o.pop && o.pop[it.spot] ? Math.min(1, (t - o.pop[it.spot]) / 260) : 1;
        const k = pop < 1 ? .4 + .6 * pop + Math.sin(pop * Math.PI) * .25 : 1;
        g.fillStyle = 'rgba(42,20,64,.16)'; g.beginPath(); g.ellipse(x, y + 4, w * .42, w * .17, 0, 0, 7); g.fill();
        if (p) { g.globalAlpha = it.ghost ? .7 : 1; g.drawImage(p, x - w * k / 2, y + 11 - h * k, w * k, h * k); g.globalAlpha = 1; }
        if (['lamp', 'lantern', 'tent', 'carousel', 'lighthouse', 'books'].includes(d.key) || d.pop) lights.push([x, y - h * .5, d.key === 'lamp' ? 62 : 50]);
        if (it.spot) hots.push({ type: 'deco', id: it.spot, x, y: y - h, hit: (a, b) => Math.abs(a - x) < w * .42 && b < y + 10 && b > y - h + 10 });
      }
    }

    // 天色盖一层，再把灯点上
    if (when !== 'day') {
      g.save(); g.setTransform(v.dpr, 0, 0, v.dpr, 0, 0);
      g.globalCompositeOperation = 'multiply'; g.fillStyle = when === 'night' ? '#7f88d6' : '#ffc79a'; g.fillRect(0, 0, v.w, v.h);
      g.restore(); g.save(); g.globalCompositeOperation = 'lighter'; g.globalAlpha = when === 'night' ? .46 : .22;
      for (const [x, y, r] of lights) g.drawImage(glowPic(), x - r, y - r, r * 2, r * 2);
      g.restore();
    }

    // 楼上飘的：工地、等级牌、竣工礼包或金币
    const money = R.waiting(st, S, Date.now());
    for (const { info, cx, by, top } of tops) {
      if (info.open) {
        const p = pic('d-site'), x = cx - 62, y = by - 26;
        if (p) g.drawImage(p, x - 21, y - 50, 42, 42 * p.height / p.width);
        g.beginPath(); g.arc(x + 17, y - 46, 10.5, 0, 7); g.fillStyle = '#ff5d73'; g.fill(); g.lineWidth = 2.5; g.strokeStyle = INK; g.stroke();
        g.font = '800 13px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = '#fff'; g.fillText(String(info.open), x + 17, y - 45);
      }
      if (o.labels !== false) pill(g, `${info.lot.name} ${info.level}`, cx, by - 6, { size: 12 });
      const gift = info.fresh > 0, coin = !gift && money > 0 && R.hoursSaved(S, Date.now()) >= .5;
      if (!gift && !coin) continue;
      const bx = cx + 46, y = Math.max(top + 26, by - 190) + bob(cx), p = pic(gift ? 'd-gift' : 'coin'), r = gift ? 25 : 18;
      g.beginPath(); g.arc(bx, y, r, 0, 7); g.moveTo(bx - 6, y + r - 2); g.lineTo(bx, y + r + 8); g.lineTo(bx + 6, y + r - 2); g.fillStyle = gift ? '#ffd9e6' : '#fff8e6'; g.lineWidth = 5; g.strokeStyle = INK; g.stroke(); g.fill();
      if (p) { const s = r * 1.5; g.drawImage(p, bx - s / 2, y - s / 2, s, s * p.height / p.width); }
      if (gift && info.fresh > 1) pill(g, '×' + info.fresh, bx + 24, y + 14, { size: 11 });
      hots.push({ type: gift ? 'gift' : 'coin', id: info.lot.id, x: bx, y, hit: (a, b) => Math.hypot(a - bx, b - y) < r + 9 });
    }
    for (const f of o.floats || []) {
      const k = (t - f.at) / 1100;
      if (k < 0 || k > 1) continue;
      g.globalAlpha = 1 - k * k; g.font = `900 ${f.size || 20}px system-ui, sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.lineWidth = 5; g.strokeStyle = INK; g.fillStyle = f.color || '#ffe27a';
      g.strokeText(f.text, f.x, f.y - k * 46); g.fillText(f.text, f.x, f.y - k * 46); g.globalAlpha = 1;
    }

    const wet = weatherKind();
    if (wet) {
      g.setTransform(v.dpr, 0, 0, v.dpr, 0, 0);
      const n = Math.round(v.w * v.h / 9000), r = R.dice(77), run = o.live && !o.still ? t : 0;
      g.strokeStyle = 'rgba(255,255,255,.55)'; g.fillStyle = 'rgba(255,255,255,.9)'; g.lineWidth = 1.4; g.beginPath();
      for (let k = 0; k < n; k++) {
        const x0 = r() * (v.w + 60), y0 = r() * v.h, sp = .5 + r() * .5;
        if (wet === 'rain') { const y = (y0 + run * sp * .7) % v.h, x = x0 - y * .18; g.moveTo(x, y); g.lineTo(x - 3, y + 14); }
        else { const y = (y0 + run * sp * .05) % v.h, x = x0 + Math.sin(run / 900 + k) * 8, s = 1.2 + sp * 1.8; g.moveTo(x + s, y); g.arc(x, y, s, 0, 7); }
      }
      if (wet === 'rain') g.stroke(); else g.fill();
    }
    return hots;
  }

  // ===== 首页卡片 =====
  let shown = '', watch = null;
  const model = () => R.stats(CITY, S);
  function news(st) {
    const out = [], fresh = st.lots.filter(l => l.fresh).sort((a, b) => b.fresh - a.fresh), open = st.lots.filter(l => l.open).sort((a, b) => b.open - a.open);
    if (fresh.length) out.push(['gift', `${fresh.slice(0, 2).map(l => l.lot.project).join('、')}${fresh.length > 2 ? ` 等 ${fresh.length} 处` : ''}新竣工 ${st.fresh} 项，礼包没拆`]);
    if (open.length) out.push(['site', `${st.open} 条建议等你拿主意：${open.slice(0, 3).map(l => `${l.lot.project} ${l.open}`).join('、')}`]);
    const ready = S.wish.slots.filter(s => { const w = R.wishState(R.wishOf(s), st, S); return w.now >= w.need; }).length;
    if (ready) out.push(['wish', `${ready} 个居民心愿可以交了`]);
    if (!out.length) out.push(['calm', `近 7 天竣工 ${st.lots.reduce((s, l) => s + l.week, 0)} 项，城里一切都好`]);
    return out.slice(0, 2);
  }
  function drawCard() {
    const canvas = el('cityCanvas');
    if (!canvas || !CITY || !canvas.clientWidth) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const z = Math.min(w / 850, h / 610);
    paint(canvas.getContext('2d'), { w, h, dpr, cam: { x: 0, y: 296, z: Math.max(.34, z) } }, model(), { labels: false, walkers: [{ who: 0, x: 8.5, y: 6.4 }, { who: 1, x: 10.4, y: 12.6 }, { who: 2, x: 12.6, y: 10.2, left: true }] });
  }
  function paintCard() {
    const box = el('cityBox'), meta = el('deckCityMeta');
    if (!box) return;
    if (!CITY) {
      shown = ''; box.innerHTML = '<div class="deck-state">进度还没同步过来。项目建议完成后，这里会长出一座城。</div>';
      if (meta) meta.textContent = '';
      return;
    }
    if (!el('cityCanvas')) {
      box.innerHTML = `<button type="button" class="city-scene" data-city="open" aria-label="进入数字城市"><canvas id="cityCanvas" aria-hidden="true"></canvas><span class="city-tag" id="cityTag"></span><span class="city-coin" id="cityCoin"></span></button>
        <ul class="city-news" id="cityNews"></ul>
        <div class="city-acts"><button type="button" class="btn sm" data-city="open">进城</button><button type="button" class="btn ghost sm" data-city="merge">开荒</button><button type="button" class="btn ghost sm" data-city="collect" id="cityCollect"></button></div>`;
      if (watch) watch.disconnect();
      if (typeof ResizeObserver === 'function') { watch = new ResizeObserver(drawCard); watch.observe(el('cityCanvas')); }
    }
    const st = model(), money = R.waiting(st, S, Date.now()), key = JSON.stringify([CITY, S.n, S.seen, S.land, S.spot.at, money, phase(), weatherKind()]);
    if (key === shown) return;
    shown = key;
    el('cityTag').innerHTML = `<b>Lv.${st.level}</b>${st.title}`;
    el('cityCoin').innerHTML = `<img src="${ART}coin.webp" alt="金币" width="18" height="18">${num(R.coins(S))}`;
    el('cityNews').innerHTML = news(st).map(([kind, text]) => `<li class="is-${kind}">${escapeHtml(text)}</li>`).join('');
    const btn = el('cityCollect');
    btn.textContent = money ? `收金币 +${num(money)}` : '金币收完了'; btn.disabled = !money;
    if (meta) meta.textContent = `${st.done} 项竣工`;
    drawCard();
  }
  function summary() {
    if (!CITY || !S) return '';
    const st = model();
    return st.fresh ? `${st.fresh} 个礼包` : st.open ? `${st.open} 条建议` : `Lv.${st.level}`;
  }
  function render(city) {
    CITY = city || null;
    if (CITY) S = R.join(S || R.fresh(), STATE.city_game);
    paintCard();
  }
  function collect() {
    const got = commit(s => R.collect(CITY, s, Date.now(), dateKey()));
    if (got) toast(`收到 ${num(got)} 金币`);
    return got;
  }

  // ===== 进城 =====
  let room = null;
  const script = (src) => new Promise((resolve, reject) => { const s = document.createElement('script'); s.src = src; s.onload = resolve; s.onerror = () => { s.remove(); reject(new Error(src)); }; document.head.appendChild(s); });
  function loadRoom() {
    if (!room) room = Promise.all([
      script('/static/city-merge.js').then(() => script('/static/city-room.js')),
      new Promise((resolve, reject) => { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = '/static/city-room.css'; l.onload = resolve; l.onerror = () => { l.remove(); reject(new Error('css')); }; document.head.appendChild(l); }),
    ]).catch(err => { room = null; throw err; });
    return room;
  }
  async function open(place) {
    if (!CITY) return;
    try { await loadRoom(); } catch (_) { toast('城市没加载出来，检查网络后再点一次', 'err'); return; }
    globalThis.CityRoom.open(place);
  }

  waitingForArt.add(drawCard);
  listeners.add(paintCard);
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#cityBox [data-city]');
    if (!b) return;
    if (b.dataset.city === 'collect') collect(); else open(b.dataset.city === 'merge' ? 'merge' : '');
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) flush(true); else if (CITY) paintCard(); });
  window.addEventListener('pagehide', () => flush(true));

  return { render, summary, open,
    kit: { get S() { return S; }, get city() { return CITY; }, ART, num, pic, waitingForArt, listeners, commit, flush, model, paint, iso, tileAt, dateKey, realToday, phase, SKIES, get sky() { return sky; }, setSky, collect } };
})();
