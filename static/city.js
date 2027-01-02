/* 数字城市的首页卡片：HaloWebUI「星港建设」的一扇窗。
 *
 * 城市、甲板、玩法和存档都在 HaloWebUI；这里照同一张地图、同一套画法画出它现在的样子。「收」当场收下星币和竣工礼包
 * （/api/city/collect，收多少由 HaloWebUI 算）；进城、开荒、点楼在首页上开窗口（index.html 的 openPort），关上后把新样子取回来。
 * 数据是 tools/sync_city.py 送来的整数和摆放：楼高按真实完成的项目建议算，不含任何任务正文。
 * 画法要和 HaloWebUI 的 src/lib/components/orbit/ 一致：地图 ground.ts，地面 / 大小 / 天色 / 灯 base-draw.ts，
 * 楼层 city-data.ts，设置 yard-look.ts。那边改了，这里跟着改。
 * 电脑上伙伴会散步、摩天轮和风车会转；手机、折叠屏、减弱动态和省流量时是一张静止的画。
 */
globalThis.HubCity = (() => {
  'use strict';
  const ART = '/static/city/', INK = '#2a1440';
  const el = (id) => document.getElementById(id);
  const num = (n) => Math.round(n).toLocaleString('en-US');
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // ===== 地图（ground.ts）：甲板从 0,0 起；城区在东边，21×21 格，每 4 格一条路，路之间是 3×3 的地块；中间一座桥 =====
  const TW = 64, TH = 32, CITY_X = 20, CITY_SIZE = 21;
  const LOTS = [
    { id: 'tower', block: '1-1', name: '指挥塔', project: 'HaloWebUI' }, { id: 'lab', block: '2-1', name: '研究所', project: 'Hermes' },
    { id: 'power', block: '3-1', name: '能源核心', project: 'llm-gateway' }, { id: 'library', block: '1-2', name: '图书馆', project: 'WebObsidian' },
    { id: 'plaza', block: '3-2', name: '城市广场', project: 'Hub' }, { id: 'studio', block: '1-3', name: '摄影棚', project: 'HaloCamera' },
    { id: 'port', block: '2-3', name: '自由港', project: '综合与基建' }, { id: 'radar', block: '3-3', name: '雷达站', project: 'cfsm-sao' },
  ];
  const CORE = ['1-1', '2-1', '3-1', '1-2', '2-2', '3-2', '1-3', '2-3', '3-3'], HOUSES = new Set(LOTS.map(l => l.block));
  const SIDES = [[1, 0], [-1, 0], [0, 1], [0, -1]];
  const spot = (x, y) => `${x}-${y}`;
  const iso = (x, y) => [(x - y) * TW / 2, (x + y) * TH / 2];
  const inCity = (x, y) => x >= CITY_X && y >= 0 && x < CITY_X + CITY_SIZE && y < CITY_SIZE;
  const onRoad = (x, y) => (x - CITY_X) % 4 === 0 || y % 4 === 0;
  const blockAt = (x, y) => (!inCity(x, y) || onRoad(x, y) ? '' : `${(x - CITY_X - 1) >> 2}-${(y - 1) >> 2}`);
  const originOf = (block) => { const [bx, by] = block.split('-').map(Number); return [CITY_X + bx * 4 + 1, by * 4 + 1]; };
  // 路跟着地块走：挨着（含斜角）任何一块已有的地，这格路就在。
  function cityTile(land, x, y) {
    if (!inCity(x, y)) return false;
    const side = (v) => (v % 4 === 0 ? [v / 4 - 1, v / 4] : [(v - 1) >> 2]);
    return side(x - CITY_X).some(bx => side(y).some(by => land.has(`${bx}-${by}`)));
  }

  // ===== 楼和摆设 =====
  const FLOORS = [0, 1, 3, 6, 10, 16, 25, 40, 60, 85, 115, 150, 200, 260, 330, 410, 500];
  const BUILDINGS = ['dock', 'aqua', 'diner', 'guard', 'forge', 'yard', 'dorm', 'scope', 'cargo', 'arena', 'lab'];   // 甲板上的建筑，占 2×2
  const GRAND_AT = 4;   // 到这一级换成大样子
  const PARTS = ['wheel-stand', 'wheel-rim', 'wheel-cabin', 'swing-frame', 'swing-seat', 'windmill-tower', 'windmill-sails'].map(p => 'part-' + p);
  const POP = { cabin: 2, cottage: 5, villa: 12, clock: 30, castle: 80, sky: 200 };
  const LIGHTS = {   // 夜里发光的装饰和颜色
    lamp: '#ffd873', fountain: '#8fe9ff', crystal: '#c79bff', snack: '#ffc38a', holo: '#8fd0ff', star: '#ffe28a', wheel: '#ffb3d1', lantern: '#ffb36b', swing: '#ffe9a8',
    tent: '#ffc98a', pond: '#8fe9ff', arcade: '#c79bff', piano: '#bfe4ff', tower: '#ffe28a', gate: '#9f8bff', ferris: '#ffb3d1', dragon: '#ffcf6b', cart: '#ffc38a',
    mushroom: '#ffc38a', lighthouse: '#ffe28a', carousel: '#ffb36b', cabin: '#ffc98a', cottage: '#ffc98a', villa: '#ffc98a', clock: '#ffe28a', castle: '#ffb3d1', sky: '#c79bff',
  };
  const WIDTHS = {   // 画多宽（格）；没写的 0.88
    tree: .9, lamp: .7, wheel: 1.72, balloon: 1.4, arch: 1.3, sakura: 1.15, star: .95, swing: 1.4, pond: 1.24, snack: 1.16, bench: 1.14, tent: 1.3, arcade: .98, piano: 1.2, rocketride: 1.2, tower: 1.34,
    gate: 1.4, ferris: 1.6, dragon: 1.3, carousel: 1.56, windmill: 1.4, lighthouse: 1.22, mushroom: 1.14, books: 1.02, icecream: 1.04, palm: 1.1, patch: 1.1, cabin: 1.2, cottage: 1.26, villa: 1.36, clock: 1.44, castle: 1.56, sky: 1.64,
  };
  // 星港「设置」里选的外观
  const TINTS = { cream: ['#fff8ea', '#93d86b', '#86cd60'], pink: ['#ffe9f1', '#b5dd8a', '#a6d37c'], mint: ['#e6fbf1', '#7fdcb4', '#70d0a7'], star: ['#dcd6ff', '#8fb9f2', '#80abe8'] };
  const THINGS = { s: .84, m: 1, l: 1.18 }, PEOPLE = { s: .84, m: 1, l: 1.25, xl: 1.55 };
  const HOURS = {   // 天上盖的一层，和地面暗多少
    dawn: ['rgba(255,190,150,.22)', .1], day: ['', 0], dusk: ['rgba(240,120,120,.3)', .35], night: ['rgba(38,22,100,.52)', 1],
  };

  /* city = { 楼: [完成, 其中修复, 最近一次, 近 7 天, 待处理] }；
     yard = { land: 填出来的地块, map: { "x-y": 城里的装饰（镜像的带 .f） }, gift: { 楼: 礼包拆到第几项 }, deck: { size, map, level }, look, coin, till: [每小时, 上次几点收的] }
     出来的坐标是整张地图的（城区从 20 起）。没有 deck（旧快照、还没玩过）就只有城区。 */
  function model(city, yard) {
    const y = yard || {}, land = new Set(CORE.concat(y.land || [])), gift = y.gift || {}, deck = y.deck || { size: 0, map: {}, level: {} }, size = deck.size;
    const lots = LOTS.map(lot => {
      const [done = 0, , , week = 0, open = 0] = (city && city[lot.id]) || [], floor = FLOORS.filter(v => done >= v).length - 1;
      return { lot, done, week, open, floor, tier: floor >= 8 ? 3 : floor >= 4 ? 2 : 1, fresh: yard ? Math.max(0, done - (gift[lot.id] || 0)) : 0 };
    });
    const read = (map, dx, fits) => Object.entries(map || {}).map(([at, text]) => {
      const [x, z] = at.split('-').map(Number), [kind, flip] = text.split('.');
      return { x: x + dx, y: z, kind, flip: !!flip };
    }).filter(t => fits(t.x, t.y));
    const put = read(y.map, CITY_X, (x, z) => { const b = blockAt(x, z); return b && land.has(b) && !HOUSES.has(b); })
      .concat(read(deck.map, 0, (x, z) => x < size && z < size).map(t => (BUILDINGS.includes(t.kind) ? { ...t, level: Math.max(1, deck.level[t.kind] || 0) } : t)));
    const things = put.filter(t => t.kind !== 'road'), roads = new Set(put.filter(t => t.kind === 'road').map(t => spot(t.x, t.y)));
    // 桥从甲板边上通到城区的第一格路
    const row = size > 8 ? 8 : 4, bridge = [];
    if (size) for (let x = size; x < CITY_X + CITY_SIZE && !cityTile(land, x, row); x++) bridge.push([x, row]);
    const sum = (key) => lots.reduce((n, l) => n + l[key], 0);
    return { land, lots, things, roads, size, bridge, look: y.look || {}, coin: y.coin, till: y.till, floors: sum('floor'), done: sum('done'), week: sum('week'), open: sum('open'), fresh: sum('fresh'), pop: things.reduce((n, t) => n + (POP[t.kind] || 0), 0) };
  }
  /** 能走的格：城里的路、自己铺的路、桥。area 之外的不算。 */
  function waysOf(st, area) {
    const out = new Map(), add = (x, y) => { if (area === 'all' || (x >= CITY_X) === (area === 'city')) out.set(spot(x, y), [x, y]); };
    for (let y = 0; y < CITY_SIZE; y++) for (let x = CITY_X; x < CITY_X + CITY_SIZE; x++) if (onRoad(x, y) && cityTile(st.land, x, y)) add(x, y);
    for (const at of st.roads) add(...at.split('-').map(Number));
    if (area === 'all') for (const [x, y] of st.bridge) add(x, y);
    return out;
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
  // 原图有三四百像素，预览里常常只画几十像素：先好好缩一份存着，直接画会发毛，每帧现缩又费。unit = 地图上一点合几个物理像素。
  const shrunk = new Map();
  let unit = 1;
  function put(g, p, x, y, w, h) {
    const W = Math.round(w * unit), H = Math.round(h * unit);
    if (!W || !H) return;
    if (W > p.width * .9) { g.drawImage(p, x, y, w, h); return; }
    const key = `${p.src} ${W}`;
    let c = shrunk.get(key);
    if (!c) {
      c = document.createElement('canvas'); c.width = W; c.height = H;
      const s = c.getContext('2d');
      s.imageSmoothingQuality = 'high'; s.drawImage(p, 0, 0, W, H);
      shrunk.set(key, c);
    }
    g.drawImage(c, x, y, w, h);
  }

  // ===== 天色和天气 =====
  function hourNow(look) {
    if (HOURS[look.hour]) return look.hour;
    const h = new Date().getHours();
    return h >= 5 && h < 9 ? 'dawn' : h >= 9 && h < 17 ? 'day' : h >= 17 && h < 20 ? 'dusk' : 'night';
  }
  function weatherKind() {
    const w = typeof WEATHER !== 'undefined' && WEATHER.data && WEATHER.data.now, c = w ? w.code : -1;
    return (c >= 71 && c <= 77) || c === 85 || c === 86 ? 'snow' : (c >= 51 && c <= 67) || (c >= 80 && c <= 82) || c >= 95 ? 'rain' : '';
  }

  // ===== 地面 =====
  function diamond(g, x, y, n = 1, grow = 0) {
    g.beginPath(); g.moveTo(x, y - grow / 2); g.lineTo(x + TW / 2 * n + grow, y + TH / 2 * n); g.lineTo(x, y + TH * n + grow / 2); g.lineTo(x - TW / 2 * n - grow, y + TH / 2 * n); g.closePath();
  }
  function paintCity(g, st, [, grassA, grassB]) {
    const tiles = [], way = (x, y) => onRoad(x, y) || st.roads.has(spot(x, y));
    for (let y = 0; y < CITY_SIZE; y++) for (let x = CITY_X; x < CITY_X + CITY_SIZE; x++) if (cityTile(st.land, x, y)) tiles.push([x, y]);
    const over = (cells, grow, dy = 0) => {
      const p = new Path2D();
      for (const [x, y] of cells) { const [sx, sy] = iso(x, y); p.moveTo(sx, sy - grow / 2 + dy); p.lineTo(sx + TW / 2 + grow, sy + TH / 2 + dy); p.lineTo(sx, sy + TH + grow / 2 + dy); p.lineTo(sx - TW / 2 - grow, sy + TH / 2 + dy); p.closePath(); }
      return p;
    };
    const paint = (path, fill, line) => { if (line) { g.strokeStyle = INK; g.lineWidth = line; g.stroke(path); } g.fillStyle = fill; g.fill(path); };
    const edge = (a, b) => { g.moveTo(...iso(...a)); g.lineTo(...iso(...b)); };
    if (st.bridge.length) {   // 桥先画：两头压在草地和甲板下面
      paint(over(st.bridge, 2, 9), '#a5683e', 4); paint(over(st.bridge, 2), '#e3b077', 4);
      g.strokeStyle = 'rgba(122,72,38,.55)'; g.lineWidth = 2; g.beginPath();
      for (const [x, y] of st.bridge) for (const t of [0, .25, .5, .75]) edge([x + t, y], [x + t, y + 1]);
      g.stroke();
    }
    for (let d = 26; d >= 1; d -= 2) paint(over(tiles, 3, d), d > 18 ? '#a585dd' : '#c7a7ee', d === 26 ? 5 : 0);
    paint(over(tiles, 3), grassA, 5);
    for (const [x, y] of tiles) {
      const road = way(x, y), seed = (x * 131 + y * 17) % 29;
      paint(over([[x, y]], road ? .8 : .5), road ? ((x + y) % 2 ? '#f7e6c6' : '#f1dcb6') : (x + y) % 2 ? grassA : grassB);
      if (road || seed % 3) continue;   // 草地上零星的小花
      const [sx, sy] = iso(x, y);
      g.fillStyle = seed % 2 ? '#fff7d6' : '#ffc6dc'; g.beginPath(); g.arc(sx + (seed % 7) * 4 - 12, sy + 12 + (seed % 5) * 2, 2.1, 0, 7); g.fill();
    }
    g.strokeStyle = 'rgba(148,98,58,.5)'; g.lineWidth = 2; g.beginPath();   // 路沿
    for (const [x, y] of tiles) {
      if (!way(x, y)) continue;
      for (const [dx, dy, ax, ay, bx, by] of [[1, 0, 1, 0, 1, 1], [0, 1, 1, 1, 0, 1], [-1, 0, 0, 1, 0, 0], [0, -1, 0, 0, 1, 0]]) if (cityTile(st.land, x + dx, y + dy) && !way(x + dx, y + dy)) edge([x + ax, y + ay], [x + bx, y + by]);
    }
    g.stroke();
    return over(tiles, 3);
  }
  function paintDeck(g, st, [tile]) {
    const { size } = st, half = size * TW / 2, tall = size * TH, SIDE = 26, on = (x, y) => x < size && st.roads.has(spot(x, y));
    for (const [x, fill] of [[-half, '#c7a7ee'], [half, '#a585dd']]) {
      g.beginPath(); g.moveTo(x, tall / 2); g.lineTo(0, tall); g.lineTo(0, tall + SIDE); g.lineTo(x, tall / 2 + SIDE); g.closePath(); g.fillStyle = fill; g.fill();
    }
    for (let i = 1; i < size * 2; i++) {   // 船舷上的铆钉和灯
      const t = i / (size * 2), lit = i % 4 === 2;
      g.fillStyle = lit ? '#ffd25e' : 'rgba(42,20,64,.22)'; g.beginPath(); g.arc(-half + t * size * TW, tall / 2 + (t < .5 ? t : 1 - t) * tall + SIDE / 2, lit ? 4 : 2, 0, 7); g.fill();
    }
    g.strokeStyle = INK; g.lineWidth = 4; g.beginPath(); g.moveTo(-half, tall / 2); g.lineTo(-half, tall / 2 + SIDE); g.lineTo(0, tall + SIDE); g.lineTo(half, tall / 2 + SIDE); g.lineTo(half, tall / 2); g.stroke();
    diamond(g, 0, 0, size); g.fillStyle = tile; g.fill();
    const roads = [];
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
      if (on(x, y)) roads.push([x, y]);
      else if ((x + y) % 2) { diamond(g, ...iso(x, y)); g.fillStyle = 'rgba(150,120,215,.13)'; g.fill(); }
    }
    for (const [x, y] of roads) { diamond(g, ...iso(x, y), 1, .6); g.fillStyle = '#8f86b8'; g.fill(); }
    g.lineCap = 'round';
    for (const [x, y] of roads) {
      const [cx, cy] = iso(x + .5, y + .5), [px, py] = iso(x, y), corner = [[px, py], [px + TW / 2, py + TH / 2], [px, py + TH], [px - TW / 2, py + TH / 2]];
      g.strokeStyle = '#ffe08a'; g.lineWidth = 3; g.setLineDash([4, 6]); g.beginPath();
      for (const [dx, dy] of SIDES) if (on(x + dx, y + dy)) { g.moveTo(cx, cy); g.lineTo(cx + (dx - dy) * TW / 4, cy + (dx + dy) * TH / 4); }
      g.stroke(); g.setLineDash([]);
      g.strokeStyle = 'rgba(42,20,64,.75)'; g.lineWidth = 2; g.beginPath();
      for (const [dx, dy, a, b] of [[0, -1, 0, 1], [1, 0, 1, 2], [0, 1, 2, 3], [-1, 0, 3, 0]]) if (!on(x + dx, y + dy)) { g.moveTo(...corner[a]); g.lineTo(...corner[b]); }
      g.stroke();
    }
    diamond(g, 0, 0, size); g.strokeStyle = INK; g.lineWidth = 4; g.stroke();
  }

  // ===== 灯和牌子 =====
  const glows = new Map();
  function glowPic(color) {
    let c = glows.get(color);
    if (!c) {
      c = document.createElement('canvas'); c.width = c.height = 96;
      const g = c.getContext('2d'), f = g.createRadialGradient(48, 48, 2, 48, 48, 48);
      f.addColorStop(0, color); f.addColorStop(1, 'rgba(0,0,0,0)'); g.fillStyle = f; g.fillRect(0, 0, 96, 96);
      glows.set(color, c);
    }
    return c;
  }
  function lamps(g, lights, strength) {
    g.globalCompositeOperation = 'lighter'; g.globalAlpha = strength;
    for (const [x, y, r, color] of lights) g.drawImage(glowPic(color), x - r, y - r, r * 2, r * 2);
    g.globalAlpha = 1; g.globalCompositeOperation = 'source-over';
  }
  function pill(g, text, x, y, size, fill = '#fff8e6') {
    g.font = `800 ${size}px system-ui, 'PingFang SC', 'Microsoft YaHei', sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
    const w = g.measureText(text).width + size * 1.1, h = size * 1.6;
    g.beginPath(); g.roundRect(x - w / 2, y - h / 2, w, h, h / 2); g.fillStyle = fill; g.fill(); g.lineWidth = size * .18; g.strokeStyle = INK; g.stroke();
    g.fillStyle = INK; g.fillText(text, x, y + size * .04);
  }

  // ===== 取景 =====
  const AREAS = { deck: '甲板', city: '城区', all: '全景' };
  function boundsOf(st, area) {
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    const take = (x, y, n) => { x0 = Math.min(x0, iso(x, y + n)[0]); x1 = Math.max(x1, iso(x + n, y)[0]); y0 = Math.min(y0, iso(x, y)[1]); y1 = Math.max(y1, iso(x + n, y + n)[1]); };
    if (area !== 'city') take(0, 0, st.size);
    if (area !== 'deck') for (const b of st.land) { const [ox, oy] = originOf(b); take(ox - 1, oy - 1, 5); }
    return { x0: x0 - 20, x1: x1 + 20, y0: y0 - 92, y1: y1 + 38 };
  }

  /* 一幅画里不动的部分：取景、天空和地面（一张底图）、每样东西的位置。数据、尺寸、区域、天色变了，或者又到了一张图，就重排一次。 */
  let stage = null;
  function setStage(st, area, w, h, dpr) {
    // 窄卡片（手机）看城区时凑近一点，裁掉的只是左右两个空的尖角
    const b = boundsOf(st, area), z = Math.min(w / (b.x1 - b.x0) * (w < 560 && area === 'city' ? 1.14 : 1), h / (b.y1 - b.y0), 1.7), tint = TINTS[st.look.deck] || TINTS.cream, grow = THINGS[st.look.things] || 1;
    const hour = hourNow(st.look), [veil, dim] = HOURS[hour], ox = Math.round((w / 2 - (b.x0 + b.x1) / 2 * z) * dpr), oy = Math.round((h / 2 - (b.y0 + b.y1) / 2 * z) * dpr);
    if (unit !== z * dpr) { unit = z * dpr; shrunk.clear(); }
    const seen = (x, y) => { const sx = (x * unit + ox) / dpr, sy = (y * unit + oy) / dpr; return sx > -110 * z && sx < w + 110 * z && sy > -30 * z && sy < h + 210 * z; };
    // 落在整像素上，缩好的图才不会再糊一次
    const box = (x, y, bw, bh) => ({ x: Math.round(x * unit) / unit, y: Math.round(y * unit) / unit, w: bw, h: bh });
    const things = [], lights = [], tops = [];
    for (const t of st.things) {
      const n = t.level ? 2 : 1, [fx, fy] = iso(t.x + n, t.y + n);
      if (!seen(fx, fy)) continue;
      const p = pic(t.level ? `bld-${t.kind}-${t.level >= GRAND_AT ? 1 : 0}` : 'deco-' + t.kind);
      if (!p) continue;
      const bw = t.level ? TW * 2 * 1.04 : TW * (WIDTHS[t.kind] || (p.height > p.width * 1.25 ? .88 * .82 : .88)) * grow, bh = p.height / p.width * bw;
      const at = box(fx - bw / 2, t.level ? fy - bh + 2 : fy - TH * .22 - bh, bw, bh), light = t.level ? '#ffcf7a' : LIGHTS[t.kind];
      things.push({ z: t.x + t.y + (n - 1) * 1.01, p, at, kind: t.kind, flip: t.flip, level: t.level });
      if (light) lights.push([at.x + bw / 2, at.y + bh * (t.level ? .66 : .35), t.level ? 62 : 40, light]);
    }
    for (const info of st.lots) {
      const [lx, ly] = originOf(info.lot.block), [fx, fy] = iso(lx + 3, ly + 3);
      if (area === 'deck' || !seen(fx, fy)) continue;
      const p = pic(`${info.lot.id}-${info.tier}`), bw = 196, bh = p ? p.height / p.width * bw : 150, at = box(fx - bw / 2, fy - bh + 7, bw, bh);
      if (p) things.push({ z: lx + ly + 2.02, p, at, lot: info.lot });
      lights.push([fx, at.y + bh * .55, 118, '#ffcf7a']); tops.push({ info, x: fx, foot: fy + 7, top: at.y });
    }
    things.sort((a, c) => a.z - c.z);

    const back = document.createElement('canvas');
    back.width = Math.round(w * dpr); back.height = Math.round(h * dpr);
    const g = back.getContext('2d'), sky = pic('sky');
    g.imageSmoothingQuality = 'high'; g.fillStyle = '#a9dcf5'; g.fillRect(0, 0, back.width, back.height);
    if (sky) { const k = Math.max(back.width / sky.width, back.height / sky.height) * 1.08; g.drawImage(sky, (back.width - sky.width * k) / 2, (back.height - sky.height * k) / 2, sky.width * k, sky.height * k); }
    if (veil) { g.fillStyle = veil; g.fillRect(0, 0, back.width, back.height); }
    g.setTransform(unit, 0, 0, unit, ox, oy); g.lineJoin = 'round';
    const lawn = paintCity(g, st, tint);
    if (st.size) paintDeck(g, st, tint);
    // 天黑落在地上，不落在楼和人身上：整张盖一层，颜色就脏了
    if (dim) {
      g.globalAlpha = dim * .42; g.fillStyle = '#24125c'; g.fill(lawn);
      if (st.size) { diamond(g, 0, 0, st.size, 2); g.fill(); }
      g.globalAlpha = 1; lamps(g, lights, .6 * dim);
    }
    stage = { st, area, w, h, dpr, z, ox, oy, hour, dim, back, things, lights, tops, tall: Math.max(PEOPLE[st.look.people] || 1, Math.min(1.5, .62 / z)), wet: weatherKind() };
  }

  // ===== 伙伴：沿着路散步 =====
  let folk = [], ways = new Map();
  function gather(st, area) {
    ways = waysOf(st, area);
    const decks = Array.from(ways.values()).filter(([x]) => x < CITY_X && x < st.size).sort((a, b) => a[0] + a[1] - b[0] - b[1]), town = [[28, 6], [30, 12], [32, 10]].filter(c => ways.has(spot(...c)));
    const along = (share) => decks[Math.floor(decks.length * share)];
    const at = area === 'city' || !decks.length ? town : area === 'deck' ? [along(.3), along(.55), along(.9)] : [along(.55), ...town.slice(1)];
    folk = at.map(([x, y], who) => ({ who, x, y, tx: x, ty: y, dx: 0, dy: 1, rest: who * .7, left: who === 1 }));
  }
  function stroll(f, dt) {
    if ((f.rest -= dt) > 0) return;
    const ax = f.tx - f.x, ay = f.ty - f.y, far = Math.hypot(ax, ay), go = 1.15 * dt;
    if (far > go) { f.x += ax / far * go; f.y += ay / far * go; return; }
    f.x = f.tx; f.y = f.ty;
    const open = SIDES.filter(([dx, dy]) => ways.has(spot(f.x + dx, f.y + dy)) && (dx !== -f.dx || dy !== -f.dy)), on = open.find(([dx, dy]) => dx === f.dx && dy === f.dy);
    const next = on && Math.random() < .7 ? on : open[Math.floor(Math.random() * open.length)] || [-f.dx, -f.dy];   // 走到头就往回走
    if (!ways.has(spot(f.x + next[0], f.y + next[1]))) { f.rest = 5; return; }
    [f.dx, f.dy] = next; f.tx = f.x + f.dx; f.ty = f.y + f.dy; f.left = f.dx < f.dy;
    if (Math.random() < .08) f.rest = 1 + Math.random() * 2.5;
  }
  function person(g, f, tall, time) {
    const p = pic('pilot-' + f.who), [x, y] = iso(f.x + .5, f.y + .5), h = 46 * tall, moving = time && f.rest <= 0;
    g.fillStyle = 'rgba(42,20,64,.28)'; g.beginPath(); g.ellipse(x, y + 1, 11 * tall, 5 * tall, 0, 0, 7); g.fill();
    if (!p) return;
    const w = p.width / p.height * h;
    g.save(); g.translate(x, y - (moving ? Math.abs(Math.sin(time * 9 + f.who)) * 3 : 0));
    if (moving) g.rotate(Math.sin(time * 9 + f.who) * .06);
    if (f.left) g.scale(-1, 1);
    put(g, p, -w / 2, -h, w, h); g.restore();
  }

  // ===== 一帧 =====
  /** 有活动部件的拆开画，和星港里一样；部件还没到先画整张。 */
  function turning(g, kind, { x, y, w, h }, t) {
    const mid = x + w / 2, part = (name) => pic('part-' + name);
    if (kind === 'wheel') {
      const [stand, rim, cabin] = [part('wheel-stand'), part('wheel-rim'), part('wheel-cabin')];
      if (!stand || !rim || !cabin) return false;
      const d = w * .9, cy = y + h * .46, a = t * .1, sw = w * .82, sh = stand.height / stand.width * sw, c = d * .25, ch = cabin.height / cabin.width * c;
      put(g, stand, mid - sw / 2, y + h - sh, sw, sh);
      g.save(); g.translate(mid, cy); g.rotate(a); put(g, rim, -d / 2, -d / 2, d, d); g.restore();
      for (let i = 0; i < 8; i++) put(g, cabin, mid + Math.cos(a + i * Math.PI / 4) * d * .44 - c / 2, cy + Math.sin(a + i * Math.PI / 4) * d * .44 - ch * .4, c, ch);
      return true;
    }
    if (kind === 'swing') {
      const [frame, seat] = [part('swing-frame'), part('swing-seat')];
      if (!frame || !seat) return false;
      const s = Math.sin(t * .8) * .18, sw = w * .56 * (1 + s * .1), sh = seat.height / seat.width * sw;
      put(g, frame, x, y, w, h);
      g.save(); g.translate(mid, y + h * .12); g.rotate(s * .05); put(g, seat, -sw / 2, 0, w * .56, sh); g.restore();
      return true;
    }
    if (kind === 'windmill') {
      const [tower, sails] = [part('windmill-tower'), part('windmill-sails')];
      if (!tower || !sails) return false;
      const tw = w * .92, th = tower.height / tower.width * tw;
      put(g, tower, mid - tw / 2, y + h - th, tw, th);
      g.save(); g.translate(mid, y + h - th * .66); g.rotate(t * .9); put(g, sails, -w * .46, -w * .46, w * .92, w * .92); g.restore();
      return true;
    }
    return false;
  }
  function paint(g, time) {
    const { dpr, z, ox, oy, things, lights, dim, tops, tall, wet, w, h } = stage;
    g.setTransform(1, 0, 0, 1, 0, 0); g.drawImage(stage.back, 0, 0);
    g.setTransform(unit, 0, 0, unit, ox, oy); g.lineJoin = 'round';
    for (const it of things.concat(folk.map(f => ({ z: f.x + f.y + .6, f }))).sort((a, b) => a.z - b.z)) {
      if (it.f) { person(g, it.f, tall, time); continue; }
      const { x, y, w: bw, h: bh } = it.at;
      g.save();
      if (it.flip) { g.translate(x + bw / 2, 0); g.scale(-1, 1); g.translate(-x - bw / 2, 0); }
      if (!turning(g, it.kind, it.at, time)) put(g, it.p, x, y, bw, bh);
      g.restore();
      if (it.level > 8) pill(g, String(it.level), x + bw / 2, y + bh - 7, 10, '#ffc83d');
      else for (let i = 0; i < it.level; i++) {   // 等级：门前几颗钉
        g.beginPath(); g.arc(x + bw / 2 - (it.level - 1) * 4 + i * 8, y + bh - 5, 3, 0, 7); g.fillStyle = it.level >= GRAND_AT ? '#ffc83d' : '#fff'; g.fill(); g.lineWidth = 1.5; g.strokeStyle = INK; g.stroke();
      }
    }
    if (dim) lamps(g, lights, .16 * dim);
    // 楼边的工地（几条建议等着拿主意）、楼顶的竣工礼包和楼名。预览比星港小，牌子不跟着缩到看不清；太小时和星港一样不写楼名
    const k = clamp(.66 / z, 1, 1.8);
    for (const { info, x, foot, top } of tops) {
      const site = info.open && pic('site'), gift = info.fresh && pic('gift'), gy = Math.max(top + 20, foot - 170);
      if (site) { put(g, site, x - 62 - 21 * k, foot - 62 - 21 * k, 42 * k, 42 * k * site.height / site.width); pill(g, String(info.open), x - 62 + 17 * k, foot - 62 - 17 * k, 12 * k, '#ff8fa0'); }
      if (gift) { put(g, gift, x + 44 - 20 * k, gy - 20 * k, 40 * k, 40 * k * gift.height / gift.width); if (info.fresh > 1) pill(g, '×' + info.fresh, x + 44 + 20 * k, gy + 16 * k, 11 * k, '#ffd9e6'); }
    }
    if (z > .45) for (const { info, x, foot } of tops) pill(g, `${info.lot.name} ${info.floor} 层`, x, foot - 6, Math.max(12, 10 / z));
    if (!wet) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.strokeStyle = 'rgba(255,255,255,.55)'; g.fillStyle = 'rgba(255,255,255,.9)'; g.lineWidth = 1.4; g.beginPath();
    for (let i = 0; i < w * h / 9000; i++) {   // 位置按序号散开，重画时不跳
      const x = (i * 137.5) % w, y = (i * 79.3 + time * (wet === 'rain' ? 260 : 26)) % h;
      if (wet === 'rain') { g.moveTo(x, y); g.lineTo(x - 3, y + 14); } else { g.moveTo(x + 2, y); g.arc(x, y, 2, 0, 7); }
    }
    if (wet === 'rain') g.stroke(); else g.fill();
  }

  // ===== 动起来：只在电脑上、看得见的时候 =====
  // 触屏不动：每帧重绘会让外层侧栏跟着闪（折叠屏横放也算，所以看指针不看宽度）。
  const still = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce), (max-width: 767px), (hover: none) and (pointer: coarse)') : null;
  let raf = 0, last = 0, inView = false;
  const lively = () => !!still && !still.matches && !(navigator.connection && navigator.connection.saveData);
  function wake() {
    const go = lively() && inView && !document.hidden && !!CITY && !!stage && !document.querySelector('.port-window');
    if (go && !raf) { last = 0; raf = requestAnimationFrame(tick); } else if (!go && raf) { cancelAnimationFrame(raf); raf = 0; }
  }
  function tick(now) {
    raf = requestAnimationFrame(tick);
    if (now - last < 32) return;
    const dt = last ? Math.min(.1, (now - last) / 1000) : 0, canvas = el('cityCanvas');
    last = now;
    if (!canvas || !stage) { cancelAnimationFrame(raf); raf = 0; return; }
    if (stage.hour !== hourNow(stage.st.look)) { drawCard(); return; }
    for (const f of folk) stroll(f, dt);
    paint(canvas.getContext('2d'), now / 1000);
  }

  // ===== 卡片 =====
  let CITY = null, YARD = null, shown = '', watches = [], minute = 0, area = '';
  const KEPT = 'bh_city_area';   // 看哪里只记在这台设备上
  /** 没选过：宽卡片看全景，窄的看城区（全景缩得太小）。 */
  const areaFor = (st, w) => (!st.size ? 'city' : area || (w >= 640 ? 'all' : 'city'));
  const KEEPS = 12, GIFT = 30;   // 星港最多攒 12 小时（base-data.ts 的 SAFE_HOURS），一个竣工礼包 30 星币（city-data.ts 的 GIFT_COINS）
  /** 现在能收多少：{ sum, full }；星港还没记下每小时多少就是 null。 */
  function tillOf(st, now = Date.now()) {
    if (!st.till) return null;
    const hours = Math.max(0, (now / 1000 - st.till[1]) / 3600);
    return { sum: Math.floor(st.till[0] * Math.min(KEEPS, hours)) + st.fresh * GIFT, full: hours >= KEEPS };
  }
  function purse() {
    const b = el('cityCollect'), got = b && CITY && tillOf(model(CITY, YARD));
    if (!b) return;
    b.lastChild.textContent = taking ? '正在收…' : got && got.sum ? `收 ${num(got.sum)}` : '收星币';
  }
  /** 画面上这一点是什么：哪栋楼、甲板还是城区。前面的先算。 */
  function hitAt(e) {
    const canvas = el('cityCanvas');
    if (!stage || !canvas || !e.clientX) return null;   // 键盘按的没有位置
    const r = canvas.getBoundingClientRect(), px = ((e.clientX - r.left) * stage.dpr - stage.ox) / (stage.z * stage.dpr), py = ((e.clientY - r.top) * stage.dpr - stage.oy) / (stage.z * stage.dpr);
    const on = stage.things.slice().reverse().find(({ at, lot }) => (lot ? px > at.x + 38 && px < at.x + at.w - 38 && py > at.y + 10 && py < at.y + at.h - 20
      : px > at.x + at.w * .14 && px < at.x + at.w * .86 && py > at.y + at.h * .12 && py < at.y + at.h));
    const x = px / TW + py / TH, y = py / TH - px / TW;
    return on && on.lot ? { lot: on.lot } : { deck: x < stage.st.size && y < stage.st.size };
  }
  function news(st) {
    const out = [], most = (key) => st.lots.filter(l => l[key]).sort((a, b) => b[key] - a[key]), fresh = most('fresh');
    if (st.fresh) out.push(['gift', `${fresh.slice(0, 2).map(l => l.lot.project).join('、')}${fresh.length > 2 ? ` 等 ${fresh.length} 处` : ''} 新竣工 ${num(st.fresh)} 项，礼包没拆`]);
    if ((tillOf(st) || {}).full) out.push(['icon-coin', `星币攒满 ${KEEPS} 小时了，收了才接着攒`]);
    if (st.open) out.push(['site', `${st.open} 条建议等你拿主意：${most('open').slice(0, 3).map(l => `${l.lot.project} ${l.open}`).join('、')}`]);
    return out;
  }
  function drawCard() {
    const canvas = el('cityCanvas');
    if (!canvas || !CITY || !canvas.clientWidth) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1), st = model(CITY, YARD), at = areaFor(st, w);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    if (!stage || stage.area !== at || stage.st.city !== CITY || stage.st.yard !== YARD) gather(st, at);
    setStage(Object.assign(st, { city: CITY, yard: YARD }), at, w, h, dpr);
    for (const b of document.querySelectorAll('[data-city-area]')) b.setAttribute('aria-pressed', String(b.dataset.cityArea === at));
    const scene = canvas.parentElement;
    scene.dataset.city = at === 'deck' ? 'base' : 'city';
    scene.setAttribute('aria-label', at === 'deck' ? '进入星港甲板' : '进入数字城市');
    paint(canvas.getContext('2d'), raf ? last / 1000 : 0);
    wake();
  }
  function build(box) {
    box.innerHTML = `<div class="city-port">
        <div class="city-field">
          <button type="button" class="city-scene" data-city="city"><canvas id="cityCanvas" aria-hidden="true"></canvas></button>
          <div class="city-hud" id="cityHud"></div>
          <div class="city-areas" id="cityAreas" role="group" aria-label="看哪里">${Object.entries(AREAS).map(([id, name]) => `<button type="button" data-city-area="${id}" aria-pressed="false">${name}</button>`).join('')}</div>
        </div>
        <ul class="city-news" id="cityNews"></ul>
        <div class="city-acts"><button type="button" class="city-btn is-main" data-city="city">进城</button><button type="button" class="city-btn" data-city="reclaim">开荒</button><button type="button" class="city-btn" data-city="collect" id="cityCollect"><img src="${ART}icon-coin.webp" alt=""><span>收星币</span></button></div>
      </div>`;
    watches.forEach(w => w.disconnect());
    watches = [];
    clearInterval(minute);
    minute = setInterval(() => { if (CITY && !document.hidden) render(CITY, YARD); }, 60000);   // 攒的星币在涨
    const canvas = el('cityCanvas');
    canvas.parentElement.addEventListener('pointermove', (e) => {
      const on = e.pointerType === 'mouse' && hitAt(e);
      canvas.parentElement.title = on ? (on.lot ? `进${on.lot.name}（${on.lot.project}）` : on.deck ? '进甲板' : '进城区') : '';
    });
    if (typeof ResizeObserver === 'function') watches.push(new ResizeObserver(drawCard));
    if (typeof IntersectionObserver === 'function') watches.push(new IntersectionObserver((rows) => { inView = rows[rows.length - 1].isIntersecting; wake(); }));
    watches.forEach(w => w.observe(canvas));
  }
  function render(city, yard) {
    const box = el('cityBox'), meta = el('deckCityMeta');
    if (!box) return;
    if (!city) {
      CITY = YARD = null;
      shown = ''; stage = null; wake();
      box.innerHTML = '<div class="deck-state">进度还没同步过来。项目建议完成后，这里会长出一座城。</div>';
      if (meta) meta.textContent = '';
      return;
    }
    if (!el('cityCanvas')) build(box);
    const st = model(city, yard), key = JSON.stringify([city, yard, hourNow(st.look), weatherKind(), (tillOf(st) || {}).full]), lines = news(st);
    CITY = city; YARD = yard || null;
    purse();
    if (key === shown) return;
    shown = key;
    el('cityHud').innerHTML = `<span><b>${st.floors}</b> 层楼</span>${st.pop ? `<span>住 ${num(st.pop)} 人</span>` : ''}${st.week ? `<span class="is-mint">近 7 天 +${num(st.week)}</span>` : ''}${Number.isFinite(st.coin) ? `<span class="is-coin"><img src="${ART}icon-coin.webp" alt="星币">${num(st.coin)}</span>` : ''}`;
    el('cityAreas').hidden = !st.size;
    el('cityNews').hidden = !lines.length;
    el('cityNews').innerHTML = lines.map(([kind, text]) => `<li><img src="${ART}${kind}.webp" alt="">${escapeHtml(text)}</li>`).join('');
    if (meta) meta.textContent = `${num(st.done)} 项竣工`;
    drawCard();
  }
  function summary() {
    if (!CITY) return '';
    const st = model(CITY, YARD);
    return st.fresh ? `${num(st.fresh)} 个礼包` : st.open ? `${st.open} 条建议` : `${st.floors} 层`;
  }

  /** 点画面：点到哪栋楼就进哪栋，点到甲板进甲板。 */
  function pathOf(b, e) {
    const on = b.classList.contains('city-scene') && hitAt(e);
    return '/port/' + (on ? (on.lot ? `city?lot=${on.lot.id}` : on.deck ? 'base' : 'city') : b.dataset.city);
  }
  function enter(path) {
    if (!openPort(path)) toast('城市在 HaloWebUI 里，先在设置里填好聊天地址', 'err');
  }

  // ===== 和星港来往 =====
  let taking = false, soon = 0;
  /** 收星币 / 取回最新的样子；成了就换上新的预览。 */
  async function ask(what) {
    try {
      const resp = await fetch('/api/city/' + what, { method: 'POST', headers: adminHeaders(), signal: AbortSignal.timeout(30000) }), got = await resp.json();
      if (!got.ok) return { error: got.error || `HTTP ${resp.status}`, reason: got.reason, status: resp.status };
      if (CITY && got.city) { STATE.city = got.city; STATE.city_yard = got.city_yard; render(got.city, got.city_yard); }
      return got;
    } catch (_) { return { error: '网络不通，稍后再试' }; }
  }
  async function collect() {
    if (taking) return;
    // 星港还没记下每小时多少（很久没打开过）：进去收一次，它就记下了
    if (!tillOf(model(CITY, YARD))) { enter('/port/collect'); return; }
    taking = true; purse();
    const got = await ask('collect?offset=' + -new Date().getTimezoneOffset());
    taking = false; purse();
    if (got.ok && got.coins) {
      plus(got.coins);
      toast(`收了 ${num(got.coins)} 星币${got.gifts ? `，含 ${num(got.gifts)} 个竣工礼包` : ''}`, 'ok');
    } else if (got.ok) toast('刚收过，攒一会儿再来');
    else if (got.status === 503 || got.reason === 'unsupported') enter('/port/collect');   // 没配免登录、对面是旧版：进去收
    else toast('没收成：' + got.error, 'err');
  }
  /** 收到的数从按钮上方飘进右上角的余额。 */
  function plus(coins) {
    const field = document.querySelector('.city-field');
    if (!field) return;
    const tip = document.createElement('span');
    tip.className = 'city-plus'; tip.setAttribute('aria-hidden', 'true'); tip.textContent = '+' + num(coins);
    tip.addEventListener('animationend', () => tip.remove());
    field.append(tip);
  }
  /** 星港窗口关上了：等它把存档交上去（关上那一下才发），再取回来。 */
  function back() {
    wake();
    clearTimeout(soon);
    soon = setTimeout(() => ask('refresh'), 1500);
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#cityBox [data-city], #cityBox [data-city-area]');
    if (!b) return;
    if (b.dataset.cityArea) {
      area = b.dataset.cityArea;
      try { localStorage.setItem(KEPT, area); } catch (_) { /* 存不了就只管这一次 */ }
      drawCard();
    } else if (b.dataset.city === 'collect') collect();
    else enter(pathOf(b, e));
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && CITY) render(CITY, YARD); wake(); });
  if (still) still.addEventListener('change', () => { wake(); drawCard(); });
  try { const kept = localStorage.getItem(KEPT); if (kept in AREAS) area = kept; } catch (_) { /* 读不到就按默认的来 */ }

  return { render, summary, wake, back, model, waysOf, LOTS, WIDTHS, POP, LIGHTS, BUILDINGS, PARTS };
})();
