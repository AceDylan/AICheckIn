/* 数字城市：把你长期维护的项目变成一座随真实进度成长的海湾天际线。
 *
 * 每块地皮由服务端校验后的纯整数数组驱动：[completed, estimated_repairs, latest_at, recent_7d?]，
 * 所有文案、光效与样式均来自静态目录，不含任何任务正文。全息天际线层静态绘制，无无限重绘动画。
 */
globalThis.HubCity = (() => {
  'use strict';

  const LOTS = [
    { id: 'studio',  short: '摄影棚', name: '摄影棚',   project: 'HaloCamera',  role: '影像创作', color: '#f472b6', accent: '#fbcfe8' },
    { id: 'plaza',   short: '广场',   name: '城市广场', project: 'Hub',         role: '起始页与中枢', color: '#fbbf24', accent: '#fef08a' },
    { id: 'lab',     short: '研究所', name: '研究所',   project: 'Hermes',      role: '自主代理系统', color: '#34d399', accent: '#a7f3d0' },
    { id: 'tower',   short: '指挥塔', name: '指挥塔',   project: 'HaloWebUI',   role: '主力 AI 工作台', color: '#38bdf8', accent: '#bae6fd' },
    { id: 'power',   short: '能源站', name: '能源核心', project: 'llm-gateway', role: '模型路由网关', color: '#a78bfa', accent: '#ddd6fe' },
    { id: 'port',    short: '自由港', name: '自由港',   project: '综合与基建',  role: '跨项与运维建设', color: '#fb923c', accent: '#fed7aa' },
    { id: 'radar',   short: '雷达站', name: '雷达站',   project: 'cfsm-sao',    role: '专项探测工具', color: '#60a5fa', accent: '#bfdbfe' },
    { id: 'library', short: '图书馆', name: '图书馆',   project: 'WebObsidian', role: '长期知识沉淀', color: '#e879f9', accent: '#f5d0fe' }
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
      label: '白昼', next: 'dusk', img: '/static/city/sky-day.webp', isLight: true,
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3.6" fill="currentColor"/><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>'
    },
    dusk: {
      label: '暮色', next: 'night', img: '/static/city/sky-dusk.webp', isLight: false,
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 13.5h14M5 16h10M6 13.5a4 4 0 0 1 8 0" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><path d="M10 4.5v2M5.2 6.8l1.3 1.3M14.8 6.8l-1.3 1.3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>'
    },
    night: {
      label: '夜景', next: 'day', img: '/static/city/sky-night.webp', isLight: false,
      icon: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M15.4 12.2A5.8 5.8 0 0 1 7.8 4.6a5.8 5.8 0 1 0 7.6 7.6Z" fill="currentColor"/></svg>'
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

  function holoSpireSvg(lot, i, city, isSel, idPrefix) {
    const [n, , at, recent7] = rowOf(city, lot.id);
    const lv = tierOf(n);
    const cx = 24 + i * 44.5;
    const baseY = 148;
    const active = n > 0 && (recent7 > 0 || (Date.now() / 1000 - at <= 604800));

    if (!n) {
      return `<g transform="translate(${cx.toFixed(1)} ${baseY})">
        <line x1="0" y1="0" x2="0" y2="-16" stroke="${lot.color}" stroke-width="1" stroke-dasharray="2.5 2.5" opacity="${isSel ? '.9' : '.45'}"/>
        <circle cy="-16" r="2.2" fill="none" stroke="${lot.accent}" stroke-width="1" opacity="${isSel ? '1' : '.5'}"/>
        ${isSel ? `<ellipse cy="1" rx="11" ry="2.6" fill="none" stroke="${lot.accent}" stroke-width="1.2"/>` : ''}
      </g>`;
    }

    const h = 18 + lv * 7.2;
    const y = baseY - h;
    const w = isSel ? 11 : 7;
    const refl = Math.min(28, 7 + lv * 1.9);

    const beam = isSel
      ? `<rect x="${(cx - 22).toFixed(1)}" y="24" width="44" height="${baseY - 24}" fill="url(#${idPrefix}sel)" mask="url(#${idPrefix}bm${i})" opacity=".95"/>`
      : '';

    const monument = n >= 100
      ? `<g transform="translate(0 -14)"><circle r="6" fill="#fde68a" opacity=".28"/><path d="M0-4.2L1.2-1.2L4.2 0L1.2 1.2L0 4.2L-1.2 1.2L-4.2 0L-1.2-1.2Z" fill="#fef08a"/></g>`
      : '';

    return `${beam}<g transform="translate(${cx.toFixed(1)} ${baseY})">
      <!-- Water reflection shimmer -->
      <rect x="${(-w * 0.55).toFixed(1)}" y="4" width="${(w * 1.1).toFixed(1)}" height="${refl.toFixed(1)}" rx="2.5" fill="url(#${idPrefix}r${i})" opacity="${isSel ? '.85' : active ? '.52' : '.28'}"/>
      <!-- Holographic elevation prism -->
      <path d="M${(-w / 2).toFixed(1)} 0L${(-w / 2).toFixed(1)} ${(-h + 4).toFixed(1)}L0 ${(-h).toFixed(1)}L${(w / 2).toFixed(1)} ${(-h + 4).toFixed(1)}L${(w / 2).toFixed(1)} 0Z" fill="url(#${idPrefix}p${i})" stroke="${isSel ? lot.accent : lot.color}" stroke-width="${isSel ? '1.1' : '.65'}" stroke-opacity="${isSel ? '.95' : active ? '.68' : '.42'}"/>
      <!-- Inner energy core spine -->
      <line x1="0" y1="-2" x2="0" y2="${(-h + 2).toFixed(1)}" stroke="${lot.accent}" stroke-width="${isSel ? '1.3' : '.75'}" opacity="${isSel ? '.95' : active ? '.6' : '.32'}"/>
      <!-- Base holographic node -->
      <ellipse cy="0" rx="${isSel ? '12' : '6.5'}" ry="${isSel ? '2.8' : '1.7'}" fill="${lot.color}" opacity="${isSel ? '.38' : '.18'}"/>
      <ellipse cy="0" rx="${isSel ? '12' : '6.5'}" ry="${isSel ? '2.8' : '1.7'}" fill="none" stroke="${lot.accent}" stroke-width="${isSel ? '1.1' : '.65'}" opacity="${isSel ? '.95' : '.48'}"/>
      <!-- Summit beacon -->
      <g transform="translate(0 ${(-h).toFixed(1)})">
        ${isSel ? `<circle r="7.5" fill="${lot.color}" opacity=".32"/><ellipse rx="9.5" ry="2.6" fill="none" stroke="${lot.accent}" stroke-width=".9" opacity=".82"/>` : ''}
        <path d="M0 -4.2L3.2 0L0 3.2L-3.2 0Z" fill="${isSel || active ? lot.accent : lot.color}" opacity="${isSel ? '1' : active ? '.92' : '.65'}"/>
        ${monument}
      </g>
    </g>`;
  }

  function overlaySvg(city, sky) {
    const id = `hc${++uid}`;
    const total = totalOf(city);
    const selLot = LOTS[selected] || LOTS[3];

    const defs = LOTS.map((lot, i) => `
      <linearGradient id="${id}p${i}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="${lot.accent}" stop-opacity="${i === selected ? '.72' : '.48'}"/>
        <stop offset=".55" stop-color="${lot.color}" stop-opacity="${i === selected ? '.34' : '.18'}"/>
        <stop offset="1" stop-color="${lot.color}" stop-opacity=".06"/>
      </linearGradient>
      <linearGradient id="${id}r${i}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="${lot.accent}" stop-opacity=".65"/>
        <stop offset="1" stop-color="${lot.color}" stop-opacity="0"/>
      </linearGradient>`).join('');

    const auroraArc = total >= 300
      ? `<path d="M20 34Q140 8 230 30T346 20" fill="none" stroke="url(#${id}au)" stroke-width="5" stroke-linecap="round" opacity=".68"/>`
      : '';

    return `<svg class="city-holo" viewBox="0 0 360 202" role="img" aria-label="数字城市全息天际线，共 ${total} 项建设">
      <defs>
        ${defs}
        <linearGradient id="${id}bf" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#000"/>
          <stop offset=".35" stop-color="#fff"/>
          <stop offset=".65" stop-color="#fff"/>
          <stop offset="1" stop-color="#000"/>
        </linearGradient>
        <mask id="${id}bm${selected}" maskContentUnits="objectBoundingBox">
          <rect width="1" height="1" fill="url(#${id}bf)"/>
        </mask>
        <linearGradient id="${id}sel" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="${selLot.accent}" stop-opacity="0"/>
          <stop offset=".68" stop-color="${selLot.color}" stop-opacity=".22"/>
          <stop offset="1" stop-color="${selLot.accent}" stop-opacity=".42"/>
        </linearGradient>
        <linearGradient id="${id}au" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#34d399" stop-opacity="0"/>
          <stop offset=".42" stop-color="#34d399" stop-opacity=".85"/>
          <stop offset=".75" stop-color="#38bdf8" stop-opacity=".8"/>
          <stop offset="1" stop-color="#e879f9" stop-opacity="0"/>
        </linearGradient>
      </defs>
      ${auroraArc}
      <!-- Subtle waterfront holographic datum rail -->
      <line x1="10" y1="148" x2="350" y2="148" stroke="${sky.isLight ? '#ffffff' : '#bae6fd'}" stroke-width=".75" stroke-dasharray="4 4" opacity="${sky.isLight ? '.45' : '.3'}"/>
      ${LOTS.map((lot, i) => holoSpireSvg(lot, i, city, i === selected, id)).join('')}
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
        <div class="city-scene is-${skyMode}" style="--lot-c:${lot.color};--lot-a:${lot.accent}">
          <img class="city-bg" src="${sky.img}" alt="" decoding="async" />
          <div class="city-vignette" aria-hidden="true"></div>
          ${overlaySvg(city, sky)}
          <div class="city-hud-top">
            <span class="city-badge"><i class="city-badge-dot" aria-hidden="true"></i><b>${dist.name}</b><em>${total} 项</em></span>
            <button type="button" class="city-sky-btn" data-sky title="切换天空光影：当前${sky.label}" aria-label="切换天空光影，当前${sky.label}">${sky.icon}<span>${sky.label}</span></button>
          </div>
          <div class="city-hud-bottom" aria-hidden="true">
            <span class="city-hud-focus"><i style="background:${lot.color};box-shadow:0 0 8px ${lot.color}"></i><b>${lot.project}</b><span>${lot.name}</span></span>
            <span class="city-hud-stat">Lv.${lv} · ${n} 项</span>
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
          <p class="city-note">按已完成建议永久累计，维修数依标题估算；连续 7 天未更新的楼宇进入静谧休整，单楼满 100 项点亮金色星芒皇冠。</p>
        </div>` : ''}
      </div>
      <div class="city-panel">
        <div class="city-lots" role="group" aria-label="选择城市建筑">${LOTS.map((l, i) => {
          const [cnt, , tAt, r7] = rowOf(city, l.id);
          const lvI = tierOf(cnt);
          const liveI = cnt > 0 && (r7 > 0 || (Date.now() / 1000 - tAt <= 604800));
          return `<button type="button" class="city-lot${i === selected ? ' is-on' : ''}${lvI === 0 ? ' is-empty' : ''}${liveI ? ' is-live' : ''}" data-lot="${i}" aria-pressed="${i === selected}" style="--lot-c:${l.color};--lot-a:${l.accent}">
            <span class="city-lot-top"><span class="city-lot-dot" aria-hidden="true"></span><span class="city-lot-lv">${lvI ? `Lv.${lvI}` : '待建'}</span></span>
            <span class="city-lot-name">${l.short}</span>
          </button>`;
        }).join('')}</div>

        <div class="city-detail" style="--lot-c:${lot.color};--lot-a:${lot.accent}">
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
