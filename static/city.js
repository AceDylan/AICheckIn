/* 数字城市：把你长期维护的项目变成一座随真实进度成长的海湾天际线。
 *
 * 每块地皮由服务端校验后的纯整数数组驱动：[completed, estimated_repairs, latest_at, recent_7d?]，
 * 所有文案、建筑轮廓与样式均来自静态目录，不含任何任务正文。画面为静态多层 SVG，无无限重绘动画。
 */
globalThis.HubCity = (() => {
  'use strict';

  const LOTS = [
    { id: 'studio',  short: '摄影棚', name: '摄影棚',   project: 'HaloCamera',  role: '影像创作', color: '#e58ca8', accent: '#f6bfd1' },
    { id: 'plaza',   short: '广场',   name: '城市广场', project: 'Hub',         role: '起始页与中枢', color: '#e5b265', accent: '#f8daa2' },
    { id: 'lab',     short: '研究所', name: '研究所',   project: 'Hermes',      role: '自主代理系统', color: '#58c49a', accent: '#a8ebd0' },
    { id: 'tower',   short: '指挥塔', name: '指挥塔',   project: 'HaloWebUI',   role: '主力 AI 工作台', color: '#64b5f6', accent: '#b7e0ff' },
    { id: 'power',   short: '能源站', name: '能源核心', project: 'llm-gateway', role: '模型路由网关', color: '#9f8cf7', accent: '#d2c7ff' },
    { id: 'port',    short: '自由港', name: '自由港',   project: '综合与基建',  role: '跨项与运维建设', color: '#eb946e', accent: '#f9cbb6' },
    { id: 'radar',   short: '雷达站', name: '雷达站',   project: 'cfsm-sao',    role: '专项探测工具', color: '#70a5e8', accent: '#bdd8fa' },
    { id: 'library', short: '图书馆', name: '图书馆',   project: 'WebObsidian', role: '长期知识沉淀', color: '#c78ef0', accent: '#e7c9fc' }
  ];

  const LEVELS = [0, 1, 3, 6, 10, 16, 25, 40, 60, 85, 115, 150, 200];
  const DISTRICTS = [
    { min: 0,   name: '开拓营地', note: '第一批地标破土动工' },
    { min: 50,  name: '工业街区', note: '沿岸灯火连成片区' },
    { min: 150, name: '海湾新城', note: '跨海光轨与天际线倒影落成' },
    { min: 300, name: '星际都会', note: '高空极光与轨道信标点亮' }
  ];

  const SKIES = {
    day: {
      label: '白昼', next: 'dusk',
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3.6" fill="currentColor"/><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
      top: '#4e89c4', mid: '#8cbde4', low: '#e6d8c5',
      mtFar: '#5e7da3', mtNear: '#47658b', ground: '#2a3d5a', road: '#385073',
      waterTop: '#3e7da3', waterLow: '#1d4467',
      body: '#2c4160', bodySide: '#20324c', winOff: '#4f6d92', winWarm: '#fff4cf',
      isLight: true
    },
    dusk: {
      label: '暮色', next: 'night',
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 13.5h14M5 16h10M6 13.5a4 4 0 0 1 8 0" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><path d="M10 4.5v2M5.2 6.8l1.3 1.3M14.8 6.8l-1.3 1.3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
      top: '#1d2754', mid: '#63487f', low: '#e29674',
      mtFar: '#3d3966', mtNear: '#27294d', ground: '#181e38', road: '#252d4f',
      waterTop: '#4e416e', waterLow: '#192241',
      body: '#1e2744', bodySide: '#141b32', winOff: '#3d4c70', winWarm: '#ffe6a3',
      isLight: false
    },
    night: {
      label: '夜景', next: 'day',
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M15.4 12.2A5.8 5.8 0 0 1 7.8 4.6a5.8 5.8 0 1 0 7.6 7.6Z" fill="currentColor"/></svg>',
      top: '#081024', mid: '#142449', low: '#263968',
      mtFar: '#162447', mtNear: '#0f1b38', ground: '#0b1429', road: '#162542',
      waterTop: '#13274a', waterLow: '#071124',
      body: '#15223e', bodySide: '#0e172c', winOff: '#2e4163', winWarm: '#ffe9a8',
      isLight: false
    }
  };

  let selected = 3; // Default to HaloWebUI tower
  let lastCity;
  let lastKey = '';
  let ledgerOpen = false;
  let skyMode = null;
  let uid = 0;

  const tierOf = (n) => LEVELS.filter((v) => n >= v).length - 1;
  const rowOf = (city, id) => {
    const r = city && city[id];
    return Array.isArray(r) ? [r[0] || 0, r[1] || 0, r[2] || 0, r[3] || 0] : [0, 0, 0, 0];
  };
  const totalOf = (city) => (city ? Object.values(city).reduce((s, r) => s + (r[0] || 0), 0) : 0);

  function defaultSky() {
    try {
      const saved = localStorage.getItem('bh_city_sky');
      if (saved && SKIES[saved]) return saved;
    } catch {}
    const root = typeof document !== 'undefined' && document.documentElement;
    if (root && root.getAttribute('data-theme') === 'light' && !root.classList.contains('wall-on')) {
      return 'dusk';
    }
    return 'night';
  }

  function seeded(seed) {
    let s = seed;
    return () => (s = (s * 16807) % 2147483647) / 2147483647;
  }

  function relTime(ts) {
    if (!ts) return '待开工';
    const diff = Math.max(0, Math.floor(Date.now() / 1000) - ts);
    if (diff < 3600) return '刚刚';
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    const days = Math.floor(diff / 86400);
    if (days === 1) return '昨天';
    if (days < 30) return `${days} 天前`;
    return new Date(ts * 1000).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
  }

  function roofSvg(id, color, accent, active) {
    const beacon = active ? `<circle cx="14" cy="-24" r="1.8" fill="${accent}"/><circle cx="14" cy="-24" r="4.5" fill="${accent}" opacity=".28"/>` : '';
    switch (id) {
      case 'studio': // Camera aperture glass dome
        return `<path d="M2 0V-6h24V0Z" fill="${color}" opacity=".85"/>
          <path d="M5 -6a9 9 0 0 1 18 0Z" fill="${accent}" opacity=".9"/>
          <circle cx="14" cy="-9" r="3.4" fill="#18253f" stroke="${color}" stroke-width="1.2"/>
          <circle cx="13" cy="-10" r="1.1" fill="#fff" opacity=".8"/>`;
      case 'plaza': // Starcore clocktower pediment
        return `<path d="M-1 0L14 -12L29 0Z" fill="${color}"/>
          <rect x="9" y="-16" width="10" height="8" rx="1.5" fill="${color}"/>
          <circle cx="14" cy="-12" r="3.1" fill="#13223e" stroke="${accent}" stroke-width="1"/>
          <path d="M14 -14v2.1l1.5 1" stroke="${accent}" stroke-width=".9" stroke-linecap="round" fill="none"/>`;
      case 'lab': // Geodesic research dome + twin antennae
        return `<rect x="2" y="-7" width="11" height="7" rx="1" fill="${color}" opacity=".88"/>
          <path d="M12 -4a7 7 0 0 1 14 0V0H12Z" fill="${accent}" opacity=".9"/>
          <path d="M7 -7v-9M19 -11v-7" stroke="${accent}" stroke-width="1.2" stroke-linecap="round"/>
          ${active ? `<circle cx="7" cy="-16.5" r="1.5" fill="${accent}"/>` : ''}`;
      case 'tower': // Stepped supertall spire + halo ring
        return `<rect x="4" y="-8" width="20" height="8" fill="${color}" opacity=".9"/>
          <rect x="8" y="-15" width="12" height="7" fill="${accent}" opacity=".85"/>
          <path d="M14 -15v-10" stroke="${accent}" stroke-width="1.5" stroke-linecap="round"/>
          <ellipse cx="14" cy="-18.5" rx="9" ry="2.2" fill="none" stroke="${accent}" stroke-width="1" opacity=".85"/>
          ${beacon}`;
      case 'power': // Prism reactor crown + energy ring
        return `<path d="M4 0L14 -15L24 0Z" fill="${color}" opacity=".9"/>
          <path d="M9 0L14 -11L19 0Z" fill="${accent}"/>
          <ellipse cx="14" cy="-17" rx="7.5" ry="2" fill="none" stroke="${accent}" stroke-width="1.2"/>`;
      case 'port': // Harbor lighthouse + warm lantern beam
        return `<path d="M4 0V-5h11V0Z" fill="${color}" opacity=".75"/>
          <path d="M16 0L18 -13h6l2 13Z" fill="${color}"/>
          <rect x="18" y="-17" width="6" height="4" rx=".8" fill="#ffe7a6"/>
          <path d="M17 -17l4 -4 4 4Z" fill="${accent}"/>
          ${active ? '<path d="M24 -15l18 -5v9Z" fill="#ffe7a6" opacity=".2"/>' : ''}`;
      case 'radar': // Deep-space telemetry dish
        return `<rect x="5" y="-5" width="18" height="5" fill="${color}" opacity=".85"/>
          <path d="M14 -5v-5" stroke="${accent}" stroke-width="1.6"/>
          <path d="M5 -16Q14 -7 23 -16" fill="none" stroke="${accent}" stroke-width="2.2" stroke-linecap="round"/>
          <path d="M14 -11.5l3 -5.5" stroke="#fff" stroke-width="1" stroke-linecap="round"/>
          <circle cx="17.2" cy="-17.4" r="1.4" fill="${accent}"/>`;
      case 'library': // Pitched glass hall
      default:
        return `<path d="M-1 0L14 -13L29 0Z" fill="${color}"/>
          <path d="M5 0L14 -8L23 0Z" fill="${accent}" opacity=".85"/>
          <path d="M14 -13v13" stroke="#18253f" stroke-width="1" opacity=".45"/>`;
    }
  }

  function buildingSvg(lot, i, city, sky, isSel, idPrefix) {
    const [n, , at, recent7] = rowOf(city, lot.id);
    const lv = tierOf(n);
    const x = 12 + i * 42;
    const baseY = 162;
    const active = n > 0 && (recent7 > 0 || (Date.now() / 1000 - at <= 604800));

    // Selection spotlight behind the building
    const beam = isSel
      ? `<rect x="${x - 3}" y="16" width="38" height="${baseY - 16}" fill="url(#${idPrefix}sel)" opacity=".75"/>`
      : '';

    // Blueprint foundation for Lv.0 (planned / unstarted)
    if (!n) {
      return `${beam}<g transform="translate(${x} ${baseY})">
        <rect x="0" y="-6" width="28" height="6" rx="1" fill="${sky.body}" stroke="${lot.color}" stroke-width="1" stroke-dasharray="3 2" opacity=".75"/>
        <path d="M6 -6v-10h12M15 -16l3 4" stroke="${lot.color}" stroke-width="1.1" fill="none" opacity=".6" stroke-linecap="round"/>
        ${isSel ? `<rect x="-2" y="1" width="32" height="2.6" rx="1.3" fill="${lot.color}"/>` : ''}
      </g>`;
    }

    const h = 20 + lv * 9;
    const y = baseY - h;
    const rows = Math.max(1, Math.min(11, Math.floor((h - 8) / 9)));
    let windows = '';
    for (let r = 0; r < rows; r++) {
      const wy = 6 + r * 9;
      for (let c = 0; c < 3; c++) {
        const wx = 4 + c * 7.5;
        const lit = active ? ((r * 5 + c * 3 + i) % 4 !== 0) : ((r + c + i) % 5 === 0);
        const fill = lit ? ((r + c) % 3 === 0 ? sky.winWarm : lot.accent) : sky.winOff;
        const op = lit ? (sky.isLight ? '.78' : '.92') : '.45';
        windows += `<rect x="${wx.toFixed(1)}" y="${wy}" width="4.8" height="4.4" rx=".8" fill="${fill}" opacity="${op}"/>`;
      }
    }

    // Golden landmark star for 100+ items
    const monument = n >= 100
      ? `<g transform="translate(14 -30)"><circle r="6" fill="#ffd977" opacity=".24"/><path d="M0-4.2L1.2-1.2L4.2 0L1.2 1.2L0 4.2L-1.2 1.2L-4.2 0L-1.2-1.2Z" fill="#ffe699"/></g>`
      : '';

    return `${beam}<g transform="translate(${x} ${y})">
      ${roofSvg(lot.id, lot.color, lot.accent, active)}
      <path d="M0 0h28v${h}H0Z" fill="${sky.body}" stroke="${lot.color}" stroke-width="${isSel ? '1.35' : '.85'}" stroke-opacity="${isSel ? '1' : '.72'}"/>
      <path d="M28 0l5.5 4.2v${h - 4.2}l-5.5 0Z" fill="${sky.bodySide}"/>
      <path d="M28 0l5.5 4.2v3.5l-5.5-4.2Z" fill="${lot.color}" opacity=".35"/>
      <path d="M1 1h26v2.2H1Z" fill="${lot.accent}" opacity=".22"/>
      ${windows}
      ${monument}
      ${isSel ? `<rect x="-2" y="${h + 1}" width="35" height="2.8" rx="1.4" fill="${lot.accent}"/>` : ''}
    </g>`;
  }

  function reflectionsSvg(city, sky) {
    return LOTS.map((lot, i) => {
      const [n, , at, recent7] = rowOf(city, lot.id);
      if (!n) return '';
      const x = 14 + i * 42;
      const active = recent7 > 0 || (Date.now() / 1000 - at <= 604800);
      const len = Math.min(24, 5 + tierOf(n) * 1.9);
      return `<rect x="${x}" y="176" width="24" height="${len.toFixed(1)}" rx="3" fill="${active ? lot.accent : lot.color}" opacity="${sky.isLight ? '.16' : active ? '.22' : '.1'}"/>
        <path d="M${x + 3} ${(179 + len * 0.45).toFixed(1)}h18" stroke="${lot.accent}" stroke-width="1.2" stroke-linecap="round" opacity="${active ? '.42' : '.16'}"/>`;
    }).join('');
  }

  function skylineSvg(city, sky) {
    const id = `hc${++uid}`;
    const total = totalOf(city);
    const rand = seeded(97);

    // Sky atmosphere: clouds in day, stars in dusk/night
    let skyDecor = '';
    if (sky.isLight) {
      skyDecor = `<g fill="#ffffff" opacity=".42">
        <path d="M24 54q8-11 21-7q9-11 22-2q11-2 14 9Z"/>
        <path d="M236 52q7-9 18-6q8-9 20-1q9-2 11 7Z" opacity=".75"/>
      </g>
      <circle cx="176" cy="36" r="30" fill="url(#${id}sun)"/>
      <circle cx="176" cy="36" r="11" fill="#fff6d6"/>`;
    } else {
      let stars = '';
      const count = sky === SKIES.night ? 46 : 20;
      for (let k = 0; k < count; k++) {
        const sx = (rand() * 352 + 4).toFixed(1);
        const sy = (rand() * 92 + 6).toFixed(1);
        const sr = (0.45 + rand() * 0.95).toFixed(2);
        const op = (0.25 + rand() * 0.65).toFixed(2);
        stars += `<circle cx="${sx}" cy="${sy}" r="${sr}" fill="#eef5ff" opacity="${op}"/>`;
      }
      const orb = sky === SKIES.night
        ? `<circle cx="182" cy="36" r="24" fill="url(#${id}sun)" opacity=".45"/>
           <path d="M186 25a11 11 0 1 0 9.4 16.5A9.2 9.2 0 0 1 186 25Z" fill="#fff2c2"/>`
        : `<circle cx="180" cy="116" r="54" fill="url(#${id}sun)" opacity=".7"/>
           <circle cx="180" cy="116" r="18" fill="#ffe1a8" opacity=".88"/>`;
      skyDecor = `<g>${stars}</g>${orb}`;
    }

    // 300+ aurora arc
    const aurora = total >= 300
      ? `<path d="M24 38Q130 8 220 34T346 22" fill="none" stroke="url(#${id}au)" stroke-width="10" stroke-linecap="round" opacity=".55"/>`
      : '';

    // 50+ waterfront lights, 150+ harbor light-rail & ferry
    const shoreLights = total >= 50
      ? Array.from({ length: 12 }, (_, k) => `<circle cx="${18 + k * 30}" cy="166.5" r="1.2" fill="#ffe8a8" opacity=".85"/>`).join('')
      : '';
    const bayExtras = total >= 150
      ? `<path d="M0 172H360" stroke="#7dd8e8" stroke-width="1.2" opacity=".5"/>
         <g transform="translate(248 188)" opacity=".9">
           <path d="M-12 0h24l-4 4.5h-16Z" fill="#e6f4ff"/>
           <rect x="-5" y="-3.5" width="9" height="3.5" rx="1" fill="#7dd8e8"/>
           <path d="M-24 4.5h11" stroke="#b9f0ff" stroke-width="1" stroke-linecap="round" opacity=".55"/>
         </g>`
      : '';

    return `<svg viewBox="0 0 360 206" role="img" aria-label="数字城市天际线，共 ${total} 项建设">
      <defs>
        <linearGradient id="${id}sky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="${sky.top}"/>
          <stop offset=".58" stop-color="${sky.mid}"/>
          <stop offset="1" stop-color="${sky.low}"/>
        </linearGradient>
        <radialGradient id="${id}sun">
          <stop offset="0" stop-color="#ffeab0" stop-opacity=".8"/>
          <stop offset="1" stop-color="#ffeab0" stop-opacity="0"/>
        </radialGradient>
        <linearGradient id="${id}sea" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="${sky.waterTop}"/>
          <stop offset="1" stop-color="${sky.waterLow}"/>
        </linearGradient>
        <linearGradient id="${id}sel" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="${LOTS[selected].accent}" stop-opacity="0"/>
          <stop offset="1" stop-color="${LOTS[selected].accent}" stop-opacity=".24"/>
        </linearGradient>
        <linearGradient id="${id}au">
          <stop offset="0" stop-color="#58c49a" stop-opacity="0"/>
          <stop offset=".45" stop-color="#58c49a" stop-opacity=".75"/>
          <stop offset=".75" stop-color="#74b9ff" stop-opacity=".65"/>
          <stop offset="1" stop-color="#c78ef0" stop-opacity="0"/>
        </linearGradient>
      </defs>
      <rect width="360" height="172" fill="url(#${id}sky)"/>
      ${skyDecor}
      ${aurora}
      <path d="M0 134L54 96L108 122L178 78L252 118L312 88L360 112V165H0Z" fill="${sky.mtFar}" opacity=".62"/>
      <path d="M0 148L76 116L144 138L216 106L292 136L360 118V165H0Z" fill="${sky.mtNear}" opacity=".84"/>
      <rect y="160" width="360" height="12" fill="${sky.ground}"/>
      ${LOTS.map((lot, i) => buildingSvg(lot, i, city, sky, i === selected, id)).join('')}
      <rect y="162" width="360" height="10" fill="${sky.road}"/>
      <path d="M0 167H360" stroke="#9ec9fa" stroke-width=".9" stroke-dasharray="10 8" opacity=".4"/>
      ${shoreLights}
      <rect y="172" width="360" height="34" fill="url(#${id}sea)"/>
      ${reflectionsSvg(city, sky)}
      ${bayExtras}
      <path d="M22 186h46M140 194h64M276 182h52" stroke="#ffffff" stroke-width=".9" stroke-linecap="round" opacity=".16"/>
    </svg>`;
  }

  function districtOf(total) {
    let cur = DISTRICTS[0];
    let next = null;
    for (const d of DISTRICTS) {
      if (total >= d.min) cur = d;
      else if (!next) next = d;
    }
    return { cur, next };
  }

  function summary() {
    if (!lastCity) return '';
    const total = totalOf(lastCity);
    return total ? `${total} 项` : '';
  }

  function render(city) {
    const box = document.getElementById('cityBox');
    const meta = document.getElementById('deckCityMeta');
    if (!box) return;
    const key = city ? JSON.stringify(city) : '';
    if (key === lastKey && city === lastCity) return;
    lastCity = city;
    lastKey = key;

    if (!city) {
      box.innerHTML = '<div class="city-empty">解锁管理员后可查看已同步的数字城市。</div>';
      if (meta) meta.textContent = '';
      box.onclick = null;
      return;
    }

    if (!skyMode) skyMode = defaultSky();
    const total = totalOf(city);
    if (meta) meta.textContent = `${total} 项建设`;

    function paint() {
      const sky = SKIES[skyMode] || SKIES.night;
      const lot = LOTS[selected] || LOTS[3];
      const [n, repairs, at, recent7] = rowOf(city, lot.id);
      const lv = tierOf(n);
      const prevCap = LEVELS[lv] || 0;
      const nextCap = LEVELS[lv + 1];
      const ratio = nextCap ? Math.min(1, Math.max(0, (n - prevCap) / Math.max(1, nextCap - prevCap))) : 1;
      const active = n > 0 && (recent7 > 0 || (Date.now() / 1000 - at <= 604800));
      const { cur: dist, next: nextDist } = districtOf(total);
      const distRatio = nextDist ? Math.min(1, (total - dist.min) / Math.max(1, nextDist.min - dist.min)) : 1;

      const statusBadge = !n
        ? '<span class="city-pill is-idle">规划待建</span>'
        : recent7 > 0
          ? `<span class="city-pill is-live">近 7 天 +${recent7}</span>`
          : active
            ? '<span class="city-pill is-live">建设中</span>'
            : '<span class="city-pill is-quiet">静谧休整</span>';

      const segs = LOTS.map((l) => {
        const cnt = rowOf(city, l.id)[0];
        if (!cnt || !total) return '';
        const pct = Math.max(2, (cnt / total) * 100);
        return `<i style="width:${pct.toFixed(1)}%;background:${l.color}" title="${l.project} ${cnt} 项"></i>`;
      }).join('');

      box.innerHTML = `<div class="city-stage">
        <div class="city-scene">
          ${skylineSvg(city, sky)}
          <div class="city-hud-top">
            <span class="city-badge"><b>${dist.name}</b><i>${total} 项</i></span>
            <button type="button" class="city-sky-btn" data-sky title="切换天空光影：当前${sky.label}" aria-label="切换天空光影，当前${sky.label}">${sky.icon}<span>${sky.label}</span></button>
          </div>
          <div class="city-hit">${LOTS.map((l, i) => `<button type="button" data-lot="${i}" aria-label="${l.project} · ${l.name}" aria-pressed="${i === selected}"></button>`).join('')}</div>
        </div>
        <button type="button" class="city-ledger-btn" data-ledger aria-expanded="${ledgerOpen}">
          <span>城市档案 · ${nextDist ? `距${nextDist.name}还差 ${nextDist.min - total} 项` : '已晋升星际都会'}</span>
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </button>
        ${ledgerOpen ? `<div class="city-ledger">
          <div class="city-dist-row">
            ${DISTRICTS.map((d) => `<span class="${total >= d.min ? 'is-done' : ''}">${d.name}</span>`).join('')}
          </div>
          <span class="city-bar is-dist" aria-hidden="true"><i style="width:${(distRatio * 100).toFixed(1)}%"></i></span>
          <div class="city-share" role="img" aria-label="各项目建设占比">${segs}</div>
          <p class="city-note">按已完成建议自动累计，维修数依标题估算；连续 7 天未更新的楼宇进入静谧休整，单楼满 100 项点亮金色地标星芒。</p>
        </div>` : ''}
      </div>
      <div class="city-panel">
        <div class="city-lots" role="group" aria-label="选择城市建筑">${LOTS.map((l, i) => {
          const lvI = tierOf(rowOf(city, l.id)[0]);
          return `<button type="button" class="city-lot${i === selected ? ' is-on' : ''}${lvI === 0 ? ' is-empty' : ''}" data-lot="${i}" aria-pressed="${i === selected}" style="--lot-c:${l.color}">
            <span class="city-lot-top"><span class="city-lot-dot" aria-hidden="true"></span><span class="city-lot-lv">${lvI ? `Lv.${lvI}` : '待建'}</span></span>
            <span class="city-lot-name">${l.short}</span>
          </button>`;
        }).join('')}</div>

        <div class="city-detail" style="--lot-c:${lot.color}">
          <div class="city-detail-head">
            <div class="city-detail-title">
              <b>${lot.project} · ${lot.name}</b>
              <small>${lot.role} · Lv.${lv}</small>
            </div>
            ${statusBadge}
          </div>
          <div class="city-metrics">
            <div class="city-metric"><span>已完成</span><b>${n}</b></div>
            <div class="city-metric"><span>估算维修</span><b>${repairs}</b></div>
            <div class="city-metric"><span>最近更新</span><b>${relTime(at)}</b></div>
          </div>
          <div class="city-prog">
            <div class="city-prog-row">
              <span>${nextCap ? `下一级 Lv.${lv + 1}` : '城市地标已落成'}</span>
              <b>${nextCap ? `还差 ${nextCap - n} 项` : `${n} 项`}</b>
            </div>
            <span class="city-bar" aria-hidden="true"><i style="width:${(ratio * 100).toFixed(1)}%"></i></span>
          </div>
        </div>
      </div>`;
    }

    paint();
    box.onclick = (e) => {
      const btn = e.target.closest('button');
      if (!btn) return;
      const keepFocus = btn.matches(':focus-visible');
      let selector = '';
      if (btn.hasAttribute('data-sky')) {
        skyMode = (SKIES[skyMode] || SKIES.night).next;
        try { localStorage.setItem('bh_city_sky', skyMode); } catch {}
        selector = '[data-sky]';
      } else if (btn.hasAttribute('data-ledger')) {
        ledgerOpen = !ledgerOpen;
        selector = '[data-ledger]';
      } else if (btn.dataset.lot !== undefined) {
        selected = Number(btn.dataset.lot);
        selector = `.city-lots [data-lot="${selected}"]`;
      } else {
        return;
      }
      paint();
      if (keepFocus && selector) box.querySelector(selector)?.focus();
    };
  }

  return { render, summary };
})();
