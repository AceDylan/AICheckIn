/* 数字城市的规则：楼有多高、金币怎么来、装饰值多少、居民想要什么、两台设备的存档怎么合。
 *
 * 只有纯函数，不碰页面也不发请求：画面和存取在 city.js，进城后的界面在 city-room.js，开荒在 city-merge.js。
 *
 * 楼高只看真实进度。服务端给的 city 是 { 建筑: [完成, 其中修复, 最近一次, 近 7 天, 待处理] }，全是整数，不含任务正文。
 * 其余都是玩出来的，存在 city_game.json（见 hub_city.py）：
 *   n     只增不减的计数（earned 赚过、spent 花过、collect、merges、m4…m9 盖出过几座、wish 发到第几个心愿、heart 完成几个……）
 *   seen  每栋楼已经庆祝到第几项    own  每样装饰一共有几件    land  填出来的地块
 *   spot  { at, map: { "x-y": 装饰 } }    tax  上次收金币的时刻    day  { 日期: 当天计数 }
 *   wish  { at, slots: [[第几个, 发出时的城市等级, 发出时的底数]] }    run  没下完的那盘开荒
 * 余额 = earned − spent。计数取大、拥有取并、摆放与棋盘取较新的一份，所以手机和电脑谁先存都不会丢东西。
 */
globalThis.CityRules = (() => {
  'use strict';

  // ===== 地图 =====
  // 21×21 格：每 4 格一条路，路之间是 3×3 的地块，共 5×5 块。中间九块一开始就有：八栋楼加一座公园。
  const SIZE = 21, BLOCKS = 5, PARK = '2-2';
  const LOTS = [
    { id: 'tower',   block: '1-1', name: '指挥塔',   project: 'HaloWebUI',   role: '主力 AI 工作台', color: '#3b9ff0', view: 'chat',    go: '打开 AI 聊天' },
    { id: 'lab',     block: '2-1', name: '研究所',   project: 'Hermes',      role: '自主代理系统',   color: '#2fbf8f' },
    { id: 'power',   block: '3-1', name: '能源核心', project: 'llm-gateway', role: '模型路由网关',   color: '#9b6cf0', view: 'gateway', go: '打开 LLM 网关' },
    { id: 'library', block: '1-2', name: '图书馆',   project: 'WebObsidian', role: '长期知识沉淀',   color: '#d8559f', view: 'vault',   go: '打开笔记' },
    { id: 'plaza',   block: '3-2', name: '城市广场', project: 'Hub',         role: '起始页与中枢',   color: '#f0a429' },
    { id: 'studio',  block: '1-3', name: '摄影棚',   project: 'HaloCamera',  role: '影像创作',       color: '#ef6f94' },
    { id: 'port',    block: '2-3', name: '自由港',   project: '综合与基建',  role: '跨项目与运维',   color: '#f0803c' },
    { id: 'radar',   block: '3-3', name: '雷达站',   project: 'cfsm-sao',    role: '服务器监控',     color: '#4f7fe8', view: 'fleet',   go: '打开服务器监控' },
  ];
  const LOT_BY_BLOCK = new Map(LOTS.map(l => [l.block, l]));
  const CORE = ['1-1', '2-1', '3-1', '1-2', '2-2', '3-2', '1-3', '2-3', '3-3'];

  const isRoad = (x, y) => x % 4 === 0 || y % 4 === 0;
  const blockAt = (x, y) => (isRoad(x, y) ? '' : `${(x - 1) >> 2}-${(y - 1) >> 2}`);
  const originOf = (block) => block.split('-').map(v => +v * 4 + 1);
  const inMap = (bx, by) => bx >= 0 && by >= 0 && bx < BLOCKS && by < BLOCKS;
  const landSet = (save) => new Set(CORE.concat(save.land));
  // 路跟着地块走：挨着（含斜角）任何一块已有的地，这格路就在。
  function hasTile(land, x, y) {
    if (x < 0 || y < 0 || x >= SIZE || y >= SIZE) return false;
    const side = (v) => (v % 4 === 0 ? [v / 4 - 1, v / 4] : [(v - 1) >> 2]);
    return side(x).some(bx => side(y).some(by => land.has(`${bx}-${by}`)));
  }
  const landPrice = (bought) => 300 + 200 * bought + 50 * bought * bought;
  // 能填的海：和已有地块共一条边。
  function landOffers(save) {
    const land = landSet(save), out = [];
    for (let by = 0; by < BLOCKS; by++) for (let bx = 0; bx < BLOCKS; bx++) {
      if (land.has(`${bx}-${by}`)) continue;
      if ([[1, 0], [-1, 0], [0, 1], [0, -1]].some(([dx, dy]) => inMap(bx + dx, by + dy) && land.has(`${bx + dx}-${by + dy}`))) out.push(`${bx}-${by}`);
    }
    return out;
  }

  // ===== 楼 =====
  const LEVELS = [0, 1, 3, 6, 10, 16, 25, 40, 60, 85, 115, 150, 200, 260, 330, 410, 500];
  const levelOf = (done) => LEVELS.filter(v => done >= v).length - 1;
  const tierOf = (level) => (level >= 8 ? 3 : level >= 4 ? 2 : 1);
  function rowOf(city, id) {
    const r = city && Array.isArray(city[id]) ? city[id] : [];
    return { done: r[0] || 0, repairs: r[1] || 0, latest: r[2] || 0, week: r[3] || 0, open: r[4] || 0 };
  }
  function lotInfo(city, save, lot) {
    const row = rowOf(city, lot.id), level = levelOf(row.done), from = LEVELS[level], to = LEVELS[level + 1] || 0;
    return Object.assign({ lot, level, tier: tierOf(level), from, to, fresh: Math.max(0, row.done - (save.seen[lot.id] || 0)) }, row);
  }

  // ===== 装饰 =====
  const THEMES = { garden: '花园', street: '街市', fun: '乐园', sky: '观星', home: '民居' };
  // [编号, 名字, 价钱, 魅力, 主题, 几级解锁, 画多大, 住几个人]；民居只能从开荒里带回来，没有价钱。
  const DECOS = [
    ['tree', '圆圆树', 40, 4, 'garden', 1, 1], ['tulip', '郁金香', 60, 6, 'garden', 1, .95], ['lamp', '街灯', 50, 5, 'street', 1, .72], ['bench', '长椅', 60, 6, 'street', 1, .86],
    ['sakura', '樱花树', 120, 11, 'garden', 2, 1.1], ['palm', '椰子树', 100, 9, 'garden', 2, 1.05], ['cat', '招财猫', 150, 13, 'fun', 2, .74], ['cart', '热狗车', 160, 14, 'street', 2, .92],
    ['patch', '小菜园', 180, 16, 'garden', 3, 1.05], ['snowman', '雪人', 220, 18, 'fun', 3, .86], ['icecream', '冰淇淋屋', 240, 20, 'street', 3, .95],
    ['pond', '鸭子池塘', 260, 22, 'garden', 4, 1.1], ['lantern', '灯笼架', 280, 23, 'street', 4, 1.05], ['tent', '露营帐篷', 300, 25, 'fun', 4, 1.05],
    ['beehive', '蜜蜂小屋', 320, 26, 'garden', 5, 1], ['fountain', '喷泉', 360, 30, 'street', 5, 1.08], ['scope', '星象镜', 440, 35, 'sky', 5, .92],
    ['arch', '玫瑰拱门', 380, 30, 'garden', 6, 1.05], ['star', '星星碑', 500, 38, 'sky', 6, .86], ['books', '书本塔', 560, 43, 'sky', 6, .98],
    ['mushroom', '蘑菇屋', 420, 33, 'garden', 7, 1.08], ['rocket', '火箭雕像', 620, 48, 'sky', 7, .92], ['windmill', '风车', 720, 55, 'garden', 7, 1.2],
    ['balloon', '热气球', 760, 58, 'fun', 8, 1.15], ['wheel', '摩天轮', 900, 70, 'fun', 8, 1.3],
    ['piano', '白钢琴', 680, 52, 'street', 9, 1], ['lighthouse', '小灯塔', 860, 66, 'sky', 9, 1.18], ['carousel', '旋转木马', 1100, 84, 'fun', 10, 1.25],
    ['cabin', '小木屋', 0, 20, 'home', 1, 1.05, 2], ['cottage', '红顶小楼', 0, 45, 'home', 1, 1.12, 5], ['villa', '蓝顶别墅', 0, 100, 'home', 1, 1.18, 12],
    ['clock', '钟楼', 0, 220, 'home', 1, 1.26, 30], ['castle', '童话城堡', 0, 500, 'home', 1, 1.36, 80], ['sky', '天空城', 0, 1200, 'home', 1, 1.45, 200],
  ].map(([key, name, price, charm, theme, level, size, pop]) => ({ key, name, price, charm, theme, level, size, pop: pop || 0, art: (theme === 'home' ? 'm-' : 'd-') + key }));
  const DECO = new Map(DECOS.map(d => [d.key, d]));
  // 同一样买得越多越贵：想让城市好看，靠种类，不靠堆。
  const decoPrice = (save, key) => Math.ceil(DECO.get(key).price * (1 + .12 * (save.own[key] || 0)) / 10 - 1e-6) * 10;

  const AROUND = [[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]];
  const spotXY = (spot) => spot.split('-').map(Number);
  // 真正摆在城里的：地还在、不是楼的地盘、件数没超过拥有的（两台设备各摆各的，合并后可能多出来）。
  function placed(save) {
    const land = landSet(save), used = {}, out = {};
    for (const [spot, key] of Object.entries(save.spot.map)) {
      const [x, y] = spotXY(spot), block = blockAt(x, y);
      if (!DECO.has(key) || !block || !land.has(block) || LOT_BY_BLOCK.has(block)) continue;
      used[key] = (used[key] || 0) + 1;
      if (used[key] <= (save.own[key] || 0)) out[spot] = key;
    }
    return out;
  }
  function stock(save, map = placed(save)) {
    const left = {};
    for (const [key, n] of Object.entries(save.own)) if (DECO.has(key)) left[key] = n;
    for (const key of Object.values(map)) left[key]--;
    return left;
  }
  // 搭配：周围八格里，每多一种同主题的其他装饰，魅力多两成，最多翻倍不到（八成）；民居则喜欢被任何装饰围着。
  function comboOf(map, spot, key = map[spot]) {
    const [x, y] = spotXY(spot), me = DECO.get(key), kinds = new Set();
    for (const [dx, dy] of AROUND) {
      const other = DECO.get(map[`${x + dx}-${y + dy}`]);
      if (other && other.key !== key && (me.theme === 'home' ? other.theme !== 'home' : other.theme === me.theme)) kinds.add(other.key);
    }
    return Math.min(4, kinds.size);
  }
  const charmAt = (map, spot, key = map[spot]) => Math.round(DECO.get(key).charm * (1 + .2 * comboOf(map, spot, key)));

  // ===== 整座城 =====
  const cityNeed = (level) => Math.round(120 * Math.pow(level - 1, 1.6) / 10) * 10;
  const TITLES = [[1, '海边小镇'], [4, '热闹渔港'], [7, '海湾新城'], [10, '花园都会'], [14, '星光之都'], [18, '天空之城']];
  const HOUR = 3600000, FULL_HOURS = 10;
  function stats(city, save) {
    const map = placed(save), lots = LOTS.map(lot => lotInfo(city, save, lot));
    let charm = 0, pop = 0;
    for (const spot of Object.keys(map)) { charm += charmAt(map, spot); pop += DECO.get(map[spot]).pop; }
    const floors = lots.reduce((s, l) => s + l.level, 0), prosper = floors * 12 + charm + pop;
    let level = 1;
    while (level < 50 && prosper >= cityNeed(level + 1)) level++;
    const boost = 1 + charm / 1000;
    return { map, lots, floors, charm, pop, prosper, level, from: cityNeed(level), to: cityNeed(level + 1),
      title: TITLES.filter(t => level >= t[0]).pop()[1], boost, rate: Math.round((floors * 2 + pop * .5) * boost),
      done: lots.reduce((s, l) => s + l.done, 0), open: lots.reduce((s, l) => s + l.open, 0), fresh: lots.reduce((s, l) => s + l.fresh, 0) };
  }
  const coins = (save) => (save.n.earned || 0) - (save.n.spent || 0);
  // 金币存够十小时就不再涨：一天来两三趟刚好，不用守着。
  const hoursSaved = (save, now) => (save.tax ? Math.min(FULL_HOURS, Math.max(0, now - save.tax) / HOUR) : FULL_HOURS);
  const waiting = (st, save, now) => Math.floor(st.rate * hoursSaved(save, now));

  // ===== 存档 =====
  const START_COINS = 400, PER_ITEM = 30;
  const fresh = () => ({ n: { earned: START_COINS }, seen: {}, own: {}, land: [], spot: { at: 0, map: {} }, tax: 0, day: {}, wish: { at: 0, slots: [] }, run: null });
  const most = (a, b) => { const out = Object.assign({}, a); for (const k in b) out[k] = Math.max(out[k] || 0, b[k]); return out; };
  const newer = (a, b) => (!a ? b : !b ? a : b.at > a.at ? b : a);
  function join(a, b) {
    if (!a || !b) return a || b || fresh();
    const day = {};
    for (const k of Array.from(new Set(Object.keys(a.day).concat(Object.keys(b.day)))).sort().slice(-14)) day[k] = most(a.day[k], b.day[k] || {});
    return { n: most(a.n, b.n), seen: most(a.seen, b.seen), own: most(a.own, b.own), land: Array.from(new Set(a.land.concat(b.land))),
      spot: newer(a.spot, b.spot), tax: Math.max(a.tax, b.tax), day, wish: newer(a.wish, b.wish), run: newer(a.run, b.run) };
  }
  const add = (save, key, by = 1) => { save.n[key] = (save.n[key] || 0) + by; };
  const today = (save, date) => save.day[date] || (save.day[date] = {});
  const addDay = (save, date, key, by = 1) => { const d = today(save, date); d[key] = (d[key] || 0) + by; };
  const earn = (save, n) => add(save, 'earned', n);
  function pay(save, n) { if (coins(save) < n) return false; add(save, 'spent', n); return true; }
  const give = (save, key) => { save.own[key] = (save.own[key] || 0) + 1; };
  const stamp = (at, now) => Math.max(now, at + 1);   // 钟往回拨过也比上一份新

  // 下面这些就地改 save；做不了就回 null / 0，什么都不动。
  function collect(city, save, now, date) {
    const got = waiting(stats(city, save), save, now);
    if (got < 1) return 0;
    save.tax = now; earn(save, got); add(save, 'collect'); addDay(save, date, 'tax');
    return got;
  }
  function openParcel(city, save, id) {
    const done = rowOf(city, id).done, n = done - (save.seen[id] || 0);
    if (n < 1) return 0;
    save.seen[id] = done; earn(save, n * PER_ITEM);
    return n * PER_ITEM;
  }
  function buyDeco(city, save, key) {
    const deco = DECO.get(key);
    if (!deco || !deco.price || stats(city, save).level < deco.level || !pay(save, decoPrice(save, key))) return false;
    give(save, key);
    return true;
  }
  const freeSpot = (save, map, spot) => { const [x, y] = spotXY(spot), block = blockAt(x, y); return !!block && landSet(save).has(block) && !LOT_BY_BLOCK.has(block) && !map[spot]; };
  function put(save, spot, key, now) {
    const map = placed(save);
    if (!freeSpot(save, map, spot) || (stock(save, map)[key] || 0) < 1) return false;
    save.spot = { at: stamp(save.spot.at, now), map: Object.assign(map, { [spot]: key }) };
    return true;
  }
  function take(save, spot, now) {
    const map = placed(save), key = map[spot];
    if (!key) return '';
    delete map[spot];
    save.spot = { at: stamp(save.spot.at, now), map };
    return key;
  }
  function buyLand(save, block) {
    if (!landOffers(save).includes(block) || !pay(save, landPrice(save.land.length))) return false;
    save.land = save.land.concat(block);
    return true;
  }

  // ===== 居民心愿 =====
  const HOMES = ['cabin', 'cottage', 'villa', 'clock', 'castle', 'sky'];
  const PEOPLE = ['Claude', 'Codex', 'AGY'];
  function dice(seed) {   // mulberry32：同一个编号永远是同一个心愿
    let a = seed >>> 0;
    return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  }
  const SAYS = ['散步的时候总觉得这里少点什么。', '要是有的话，我每天都会绕过去看一眼。', '昨晚做梦梦见的，醒来还记得。', '拍照一定好看，信我。', '邻居们也在念叨这个。', '有了它，写代码都有劲了。', '我来出点金币，你来动手？', '等它建好，我请大家吃热狗。'];
  function wishOf([i, lv, base]) {
    const r = dice(i * 7919 + 13), shop = DECOS.filter(d => d.price && d.level <= lv), pick = (list) => list[Math.floor(r() * list.length)];
    const who = i % 3, say = pick(SAYS), pay0 = 80 + lv * 15;
    const make = (kind, title, coins, more) => Object.assign({ i, who, say, kind, title, coins: Math.round(coins / 10) * 10 }, more);
    if (i === 0) return make('count', '种下 3 棵圆圆树', 150, { a: 'tree', need: 3 });
    if (i === 1) return make('near', '让街灯挨着长椅', 160, { a: 'lamp', b: 'bench' });
    if (i === 2) return make('piece', '在开荒里盖出 1 座小木屋', 180, { a: 'cabin', need: 1, base });
    const kind = pick(['near', 'near', 'count', 'row', 'by', 'trio', 'piece', 'piece', 'charm']);
    const a = pick(shop), half = decoPrice({ own: {} }, a.key) * .5;
    if (kind === 'near') { const mates = shop.filter(d => d.key !== a.key), same = mates.filter(d => d.theme === a.theme), b = pick(same.length ? same : mates); return make(kind, `让${a.name}挨着${b.name}`, pay0 + half + b.price * .5, { a: a.key, b: b.key }); }
    if (kind === 'count') { const need = 2 + Math.floor(r() * 3); return make(kind, `城里有 ${need} 个${a.name}`, pay0 + half * need, { a: a.key, need }); }
    if (kind === 'row') return make(kind, `把 3 个${a.name}摆成一排`, pay0 * 1.3 + half * 3, { a: a.key });
    if (kind === 'by') { const lot = pick(LOTS); return make(kind, `在${lot.name}旁边的地块放 1 个${a.name}`, pay0 * 1.2 + half, { a: a.key, lot: lot.id }); }
    if (kind === 'trio') { const theme = pick(['garden', 'street', 'fun', 'sky'].filter(t => shop.filter(d => d.theme === t).length >= 3).concat('garden')); return make(kind, `在同一个地块里凑齐 3 种${THEMES[theme]}装饰`, pay0 * 1.6 + 120, { theme }); }
    if (kind === 'charm') { const need = 20 + lv * 8; return make(kind, `城市魅力再涨 ${need}`, pay0 * 1.5, { need, base }); }
    const step = Math.min(3, Math.floor(r() * (1 + Math.min(3, lv / 3)))), need = step ? 1 : 1 + Math.floor(r() * 3), home = DECO.get(HOMES[step]);
    return make('piece', `在开荒里盖出 ${need} 座${home.name}`, pay0 * [.8, 1.7, 3.6, 8][step] * (step ? 1 : need), { a: home.key, need, base });
  }
  const madeKey = (home) => 'm' + (4 + HOMES.indexOf(home));
  // 做到几成：{ now, need }；now ≥ need 就能交。
  function wishState(wish, st, save) {
    const map = st.map, spots = Object.keys(map), of = (key) => spots.filter(s => map[s] === key), yes = (ok) => ({ now: ok ? 1 : 0, need: 1 });
    if (wish.kind === 'count') return { now: Math.min(wish.need, of(wish.a).length), need: wish.need };
    if (wish.kind === 'near') return yes(of(wish.a).some(s => { const [x, y] = spotXY(s); return AROUND.some(([dx, dy]) => map[`${x + dx}-${y + dy}`] === wish.b); }));
    if (wish.kind === 'row') return yes(of(wish.a).some(s => { const [x, y] = spotXY(s); return [[1, 0], [0, 1]].some(([dx, dy]) => [1, 2].every(k => map[`${x + dx * k}-${y + dy * k}`] === wish.a)); }));
    if (wish.kind === 'by') { const [bx, by] = LOTS.find(l => l.id === wish.lot).block.split('-').map(Number); return yes(of(wish.a).some(s => { const [x, y] = spotXY(s); return Math.abs(((x - 1) >> 2) - bx) <= 1 && Math.abs(((y - 1) >> 2) - by) <= 1; })); }
    if (wish.kind === 'trio') {
      const by = {};
      for (const s of spots) if (DECO.get(map[s]).theme === wish.theme) { const b = blockAt(...spotXY(s)); (by[b] = by[b] || new Set()).add(map[s]); }
      return { now: Math.min(3, Math.max(0, ...Object.values(by).map(v => v.size))), need: 3 };
    }
    const have = wish.kind === 'charm' ? st.charm : save.n[madeKey(wish.a)] || 0;
    return { now: Math.max(0, Math.min(wish.need, have - wish.base)), need: wish.need };
  }
  // 已经做到的不发（最多跳过 8 个）：心愿得是个还没做的事。
  function newSlot(st, save) {
    for (let tries = 0; ; tries++) {
      const i = save.n.wish || 0, probe = wishOf([i, st.level, 0]);
      const slot = [i, st.level, probe.kind === 'charm' ? st.charm : probe.kind === 'piece' ? save.n[madeKey(probe.a)] || 0 : 0];
      const state = wishState(wishOf(slot), st, save);
      add(save, 'wish');
      if (state.now < state.need || tries >= 8) return slot;
    }
  }
  // 三个心愿一直是满的；补过就回 true。
  function fillWishes(city, save, now) {
    if (save.wish.slots.length >= 3) return false;
    const slots = save.wish.slots.slice(), st = stats(city, save);
    while (slots.length < 3) slots.push(newSlot(st, save));
    save.wish = { at: stamp(save.wish.at, now), slots };
    return true;
  }
  function swapWish(city, save, i, now) {
    const at = save.wish.slots.findIndex(s => s[0] === i);
    if (at < 0) return false;
    const slots = save.wish.slots.slice();
    slots[at] = newSlot(stats(city, save), save);
    save.wish = { at: stamp(save.wish.at, now), slots };
    return true;
  }
  function giftKey(level, rnd, cap = Infinity) {
    const list = DECOS.filter(d => d.price && d.level <= level && d.price <= cap);
    return list[Math.floor(rnd() * list.length)].key;
  }
  function claimWish(city, save, i, now, rnd = Math.random) {
    const slot = save.wish.slots.find(s => s[0] === i), st = stats(city, save);
    if (!slot) return null;
    const wish = wishOf(slot), done = wishState(wish, st, save);
    if (done.now < done.need) return null;
    earn(save, wish.coins); add(save, 'heart');
    const gift = save.n.heart % 5 === 0 ? giftKey(st.level, rnd) : '';
    if (gift) give(save, gift);
    swapWish(city, save, i, now);
    return { coins: wish.coins, gift, who: wish.who };
  }

  // ===== 今日三件事 =====
  // 第三件是真事：待办、戒烟打卡、项目竣工，做了哪件都算（由页面告诉这里）。
  const TODAY = [{ key: 'tax', name: '收一次金币', need: 1 }, { key: 'merge', name: '开荒里合成 12 次', need: 12 }, { key: 'real', name: '办成一件真事', note: '勾掉一条待办、戒烟打卡，或有项目竣工', need: 1 }];
  const todayState = (save, date, real) => TODAY.map(t => Object.assign({}, t, { now: Math.min(t.need, t.key === 'real' ? (real ? 1 : 0) : (save.day[date] || {})[t.key] || 0) }));
  const boxReady = (save, date, real) => !(save.day[date] || {}).box && todayState(save, date, real).every(t => t.now >= t.need);
  function openBox(city, save, date, real, rnd = Math.random) {
    if (!boxReady(save, date, real)) return null;
    const st = stats(city, save), got = 150 + st.level * 25, gift = giftKey(st.level, rnd, 500);
    addDay(save, date, 'box'); add(save, 'boxes'); earn(save, got); give(save, gift);
    return { coins: got, gift };
  }

  return { SIZE, BLOCKS, PARK, LOTS, LOT_BY_BLOCK, CORE, isRoad, blockAt, originOf, landSet, hasTile, landPrice, landOffers, LEVELS, levelOf, tierOf, rowOf, lotInfo,
    THEMES, DECOS, DECO, decoPrice, spotXY, placed, stock, comboOf, charmAt, cityNeed, stats, coins, hoursSaved, waiting, FULL_HOURS, PER_ITEM,
    fresh, join, add, addDay, earn, pay, give, collect, openParcel, buyDeco, freeSpot, put, take, buyLand,
    HOMES, PEOPLE, dice, wishOf, wishState, fillWishes, swapWish, claimWish, madeKey, TODAY, todayState, boxReady, openBox };
})();
