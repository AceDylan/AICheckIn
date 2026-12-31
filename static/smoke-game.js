/* 戒烟星球的玩法：离上一根烟多久（前 72 小时按小时到站）、经验和等级、成就、每天三件小事、拆盒子和换装扮。
 *
 * 在 smoke-planet.js 之前加载，只往外露一个 HubGame；星球本身怎么画在 smoke-planet.js，文案和数值在 smoke-catalog.js。
 * 经验、等级、成就都没有存档，全由 deck.json 的 smoke 现算；算法和 hub_smoke.py 的 metrics() / game() 一样，改一边要改另一边
 *（tests/test_smoke_planet.py 会拿同一批数据对两边的结果）。
 */
globalThis.HubGame = (() => {
  'use strict';
  const CAT = Object.assign({ stops: [], series: [], tasks: [], gifts: [], eggs: [], stages: [], exp: null }, globalThis.SMOKE_CATALOG);
  const el = (id) => document.getElementById(id);
  const e = (text) => escapeHtml(text);
  const smoke = () => (STATE.deck && STATE.deck.smoke) || {};
  const planet = () => globalThis.HubPlanet;
  const CLOCK_END = 4320, LONG_STOP = 480;      // 前 72 小时大字是小时；8 小时以上的站每次走到都算数

  // ===== 时间 =====
  const p2 = (n) => String(n).padStart(2, '0');
  function stampOf(t) { return `${t.getFullYear()}-${p2(t.getMonth() + 1)}-${p2(t.getDate())}T${p2(t.getHours())}:${p2(t.getMinutes())}:${p2(t.getSeconds())}`; }
  function stamp() { return stampOf(CAL.now()); }
  function timeOf(at) { const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)$/.exec(at || ''); return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null; }
  function minutesSince(at) { const t = timeOf(at); return t ? Math.max(0, Math.floor((CAL.now() - t) / 60000)) : 0; }
  function span(min) {
    if (min < 60) return `${min} 分钟`;
    if (min >= CLOCK_END) return `${Math.floor(min / 1440)} 天`;
    return `${Math.floor(min / 60)} 小时${min % 60 ? ` ${min % 60} 分` : ''}`;
  }
  // 现在这段「没抽」从什么时候算起；说不准时回空串。和 hub_smoke.run_since() 一样。
  function runSince(m) {
    const last = smoke().last || '';
    if (last && last <= stamp()) return last;
    if (m.st.streak) return dayKey(m.today - (m.st.done ? m.st.streak - 1 : m.st.streak)) + 'T00:00:00';
    return m.start && m.today >= m.start && m.today - m.start <= 1 ? dayKey(m.start) + 'T00:00:00' : '';   // 约好的开始日到了：零点起自动计时
  }
  function dayNumOf(key) { const t = parseDayKey(key); return t ? dayNum(t.y, t.m, t.d) : 0; }
  function runsOf(days) {
    const out = [];
    let prev = NaN;
    for (const n of days.slice().sort((a, b) => a - b)) { if (n === prev + 1) out[out.length - 1]++; else out.push(1); prev = n; }
    return out;
  }
  const stopsUntil = (min, low) => CAT.stops.filter(x => x.min >= (low || 0) && x.min <= min).length;

  // ===== 经验、等级、成就 =====
  function metrics(m) {
    const raw = smoke(), days = Array.from(m.set), tasks = Object.values(raw.tasks || {});
    const far = Math.max(raw.far || 0, m.minutes, Math.max(0, ...runsOf(days.filter(n => n < m.today))) * 1440), won = {};
    for (const c of m.cravings) if (c.ok) { const d = String(c.at).slice(0, 10); won[d] = (won[d] || 0) + 1; }
    return {
      far, streak: m.st.best, total: m.st.total, won: m.won, wonday: Math.max(0, ...Object.values(won)), hits: Math.max(0, ...m.cravings.map(c => c.hit || 0)),
      stops: Math.max((raw.laps || 0) + stopsUntil(m.minutes, LONG_STOP), stopsUntil(far, LONG_STOP)), avoided: m.avoided || 0, saved: m.saved || 0,
      tasks: tasks.reduce((sum, x) => sum + x.length, 0), full: tasks.filter(x => x.length >= 3).length,
      back: Math.max(0, runsOf(days).length - 1), got: m.got.length, opened: raw.opened || 0, eggs: m.eggs.length };
  }
  function medalText(series, need) { return series.text.replace('{t}', `${Math.floor(need / 60)} 小时`).replace('{n}', need.toLocaleString('en-US')); }
  function levelOf(exp) {
    let level = 1, need = CAT.exp.level[0];
    while (exp >= need) { exp -= need; level++; need += CAT.exp.level[1]; }
    return { level, have: exp, need };
  }
  // 往星球的 model() 里补上玩法这一份。
  function extend(m) {
    m.since = runSince(m);
    m.minutes = m.since ? minutesSince(m.since) : 0;
    m.reached = m.since ? stopsUntil(m.minutes) : 0;
    m.clock = !!m.since && m.minutes < CLOCK_END;
    if (m.since) m.wait = 0;                    // 已经在计时就不倒数了：提前开始也是开始
    m.wear = {};
    for (const [slot, key] of Object.entries(smoke().wear || {})) { const gift = CAT.gifts.find(g => g.key === key && g.slot === slot); if (gift) m.wear[slot] = gift; }
    const v = m.values = metrics(m), x = CAT.exp;
    m.medals = []; m.nears = []; m.missing = [];
    if (!x) return Object.assign(m, { exp: 0, level: 1, have: 0, need: 1, boxes: 0 });
    let exp = x.stop * stopsUntil(v.far) + x.lap * v.stops + x.day * v.total + x.task * v.tasks + x.full * v.full + x.egg * v.eggs + x.wish * v.got;
    const byDay = {};
    for (const c of m.cravings) if (c.ok) { const d = String(c.at).slice(0, 10); byDay[d] = (byDay[d] || 0) + 1; if (byDay[d] <= x.cravingsPerDay) exp += x.won; }
    for (const s of CAT.series) {
      const got = s.tiers.filter(([need]) => v[s.key] >= need).length, next = s.tiers[got];
      for (let i = 0; i < got; i++) { m.medals.push(s.tiers[i][1]); exp += x.medal + x.medalStep * i; }
      if (next && v[s.key]) m.nears.push({ name: next[1], text: medalText(s, next[0]), ratio: v[s.key] / next[0] });
    }
    m.nears.sort((a, b) => b.ratio - a.ratio);
    // 计时跨过、却没打卡的整天：卡片上给一个「补上」
    m.missing = [];
    if (m.since) for (let n = Math.max(dayNumOf(m.since.slice(0, 10)) + (m.since.endsWith('T00:00:00') ? 0 : 1), m.today - 31); n < m.today; n++) if (!m.set.has(n)) m.missing.push(n);
    Object.assign(m, { exp }, levelOf(exp));
    m.boxes = Math.max(0, Math.min(m.level - 1, CAT.gifts.length) - v.opened);
    return m;
  }
  function gains(a, b) {
    return { exp: b.exp - a.exp, levels: Math.max(0, b.level - a.level), medals: b.medals.filter(x => !a.medals.includes(x)), eggs: b.eggs.filter(x => !a.eggs.includes(x)),
      stage: b.st.total > a.st.total && b.stage && b.stage !== a.stage ? b.stage : null };
  }

  // ===== 伴星和天空（装扮里要画的）=====
  const PAL_ART = {
    astro: '<rect x="-7" y="-1" width="14" height="13" rx="5" fill="#e6ebf2"/><rect x="-9" y="1" width="4" height="8" rx="2" fill="#c3cddb"/><rect x="5" y="1" width="4" height="8" rx="2" fill="#c3cddb"/><circle cy="-6" r="8.500" fill="#f5f8fc"/><rect x="-6" y="-10" width="12" height="8" rx="4" fill="#33507a"/><path d="M-3.500-8.500h3" stroke="#8fd8ff" stroke-width="1.400" stroke-linecap="round"/><rect x="-3" y="4" width="6" height="3" rx="1" fill="#e2604f"/>',
    donut: '<circle r="12" fill="#c98f5f"/><path d="M0-10.500C7-10.500 10.500-6 10.500 0S6 9 1 10-5 8.500-8 7-10.500 3-10.500-1-7-10.500 0-10.500Z" fill="#f28fb0"/><circle r="4" fill="#23283a"/><path d="M-6-5l2 1M4-7l1 2M7 1l-2 1M-7 2l2 1M2 7l-1-2" stroke="#ffe08a" stroke-width="1.500" stroke-linecap="round"/>',
    disc: '<circle r="12" fill="#22252e"/><circle r="9" fill="none" stroke="#3b404d" stroke-width="1"/><circle r="6.500" fill="none" stroke="#3b404d" stroke-width="1"/><circle r="4.200" fill="#e2604f"/><circle r="1.100" fill="#f5f8fc"/><path d="M-9-5A10 10 0 0 1-3-9.500" stroke="#8b93a5" stroke-width="1.200" fill="none" stroke-linecap="round"/>',
    duck: '<path d="M-12 3C-13 10-6 12 1 12S13 8 12 1C9 4 5 2 4-1C-2 0-10-3-12 3Z" fill="#ffd34d"/><circle cx="4" cy="-5" r="6.500" fill="#ffd34d"/><path d="M9-5l6 1.500-5.500 2Z" fill="#ff9d4a"/><circle cx="5.500" cy="-6.500" r="1.200" fill="#2a2d36"/><path d="M-6 5C-3 8 2 8 4 5" stroke="#e8b62f" stroke-width="1.500" fill="none" stroke-linecap="round"/>',
    egg: '<path d="M-12 1C-14-8-5-12 1-10S13-9 12-1 9 11 1 11-10 9-12 1Z" fill="#fdfaf2" stroke="#e5dcc6" stroke-width=".8"/><circle cx="1" r="5.200" fill="#ffc23d"/><path d="M-1.500-2.500a3 3 0 0 1 2.500-1" stroke="#fff3c9" stroke-width="1.300" fill="none" stroke-linecap="round"/>',
    catstar: '<path d="M-11-4L-10-13L-3-9H3L10-13L11-4C12 6 6 11 0 11S-12 6-11-4Z" fill="#6b7280"/><path d="M-5-1h3M2-1h3" stroke="#ffe08a" stroke-width="2" stroke-linecap="round"/><path d="M-1.500 3H1.500L0 4.500Z" fill="#f0b3ae"/><path d="M-9 3h-5M-9 5.500l-4.500 1M9 3h5M9 5.500l4.500 1" stroke="#c3cad6" stroke-width=".8"/>',
    robot: '<path d="M0-9V-13" stroke="#8b97ab" stroke-width="1.500"/><circle cy="-13.500" r="1.800" fill="#e2604f"/><rect x="-10" y="-9" width="20" height="15" rx="4" fill="#9fb4cf"/><rect x="-7" y="-6" width="14" height="8" rx="3" fill="#22304a"/><circle cx="-3" cy="-2" r="1.600" fill="#7ce0c0"/><circle cx="3" cy="-2" r="1.600" fill="#7ce0c0"/><rect x="-6" y="7" width="12" height="5" rx="2" fill="#7f94b2"/>',
    candy: '<path d="M2 4L10 14" stroke="#e6ebf2" stroke-width="2" stroke-linecap="round"/><circle cx="-2" cy="-3" r="10" fill="#f28a7c"/><path d="M-2-3C-2-7 3-8 5-4S2 5-3 4-11-3-7-8" stroke="#fff3e6" stroke-width="2.200" fill="none" stroke-linecap="round"/>',
    pumpkin: '<path d="M0-9C1-13 4-13 5-13" stroke="#5f8f4a" stroke-width="2" fill="none" stroke-linecap="round"/><ellipse cx="-5.500" cy="1" rx="6.500" ry="9.500" fill="#e07f2e"/><ellipse cx="5.500" cy="1" rx="6.500" ry="9.500" fill="#e07f2e"/><ellipse cy="1" rx="6" ry="10" fill="#ef9340"/><path d="M-6-2l3-3 1 4ZM6-2L3-5 2-1ZM-6 4Q0 9 6 4L3 5 1 4-1 5-3 4Z" fill="#ffe08a"/>',
    teapot: '<path d="M9-1C15-3 15 6 8 6" stroke="#d9786a" stroke-width="2" fill="none"/><path d="M-9 1L-15-5" stroke="#d9786a" stroke-width="3" stroke-linecap="round"/><path d="M-10 0C-10-7-6-8 0-8S10-7 10 0 7 10 0 10-10 7-10 0Z" fill="#ec9385"/><path d="M-5-8Q0-12 5-8Z" fill="#d9786a"/><circle cy="-11.500" r="1.600" fill="#ffe2a0"/><path d="M-4 1a4 4 0 0 1 8 0" stroke="#fff3e6" stroke-width="1.200" fill="none"/>',
    cube: '<path d="M0-12L11-6V6L0 12L-11 6V-6Z" fill="#23283a"/><path d="M0-11L10-5.500L0 0L-10-5.500Z" fill="#ffd34d"/><path d="M-10.500-4.500L-.6 1V11L-10.500 5.500Z" fill="#e2604f"/><path d="M10.500-4.500L.6 1V11L10.500 5.500Z" fill="#4a8fd6"/><path d="M-5-8.300L5-2.700M5-8.300L-5-2.700M-5.500-1.700V8.300M-10.500.5L-.6 6M5.500-1.700V8.300M10.500.5L.6 6" stroke="#23283a" stroke-width="1"/>',
    dumpling: '<path d="M-13 5C-13-5-6-10 0-10S13-5 13 5C8 9-8 9-13 5Z" fill="#f6ecd8"/><path d="M-11 0C-9-6-4-9 0-9S9-6 11 0" stroke="#d9c6a0" stroke-width="1.400" fill="none"/><path d="M-6-6l1.500 3M-2-8l.6 3.400M2.500-8L2-4.600M6.500-6L5-3" stroke="#d9c6a0" stroke-width="1.200" stroke-linecap="round"/><path d="M-4 2h2M2 2h2" stroke="#5a5046" stroke-width="1.500" stroke-linecap="round"/><path d="M-1.500 4.500Q0 5.800 1.500 4.500" stroke="#5a5046" stroke-width="1" fill="none"/>',
  };
  const WHALE = 'M0 8L9 1L22 0L34 5L42 14L52 8M42 14L50 20M34 5L30 15L14 17L0 8';
  const whale = (at) => `<g transform="${at}"><path d="${WHALE}" fill="none" stroke="var(--pl-line)" stroke-width=".8" opacity=".55"/>${[[0, 8], [9, 1], [22, 0], [34, 5], [42, 14], [52, 8], [50, 20], [30, 15], [14, 17]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="1.700" fill="var(--pl-line)"/>`).join('')}</g>`;
  const streaks = (list) => list.map(([x, y, n]) => `<path d="M${x} ${y}l${n} ${-n * .45}" stroke="var(--pl-line)" stroke-width="1.500" stroke-linecap="round" opacity=".45"/><circle cx="${x}" cy="${y}" r="1.700" fill="var(--pl-line)"/>`).join('');
  // 画在星球后面的天空；q 是固定种子的伪随机数。
  function skyArt(key, q) {
    if (key === 'meteor') return streaks([[-140, -70, 26], [-104, -98, 20], [-146, 40, 22], [96, -84, 22], [104, 62, 28], [70, 108, 18]]);
    if (key === 'whalesky') return whale('translate(-146 -84) scale(1.150)');
    let s = '';
    if (key === 'galaxy') {
      s = '<g transform="rotate(-32)"><ellipse rx="176" ry="34" fill="#8f7bff" opacity=".16"/><ellipse rx="150" ry="17" fill="#7cc8f5" opacity=".2"/>';
      for (let i = 0; i < 70; i++) s += `<circle cx="${(q() * 330 - 165).toFixed(1)}" cy="${((q() + q() - 1) * 26).toFixed(1)}" r="${(.4 + q() * .9).toFixed(1)}" fill="var(--pl-line)" opacity="${(.35 + q() * .6).toFixed(2)}"/>`;
      return s + '</g>';
    }
    if (key === 'snow') for (let i = 0; i < 46; i++) s += `<circle cx="${(q() * 296 - 148).toFixed(1)}" cy="${(q() * 232 - 118).toFixed(1)}" r="${(1 + q() * 1.6).toFixed(1)}" fill="var(--pl-white)" opacity="${(.5 + q() * .5).toFixed(2)}"/>`;
    if (key === 'lamps') for (const [x, y, k] of [[-128, -60, 1], [-98, -96, .7], [-138, 26, .8], [104, -70, .9], [134, -14, .7], [112, 58, 1], [-104, 88, .8]]) s += `<g transform="translate(${x} ${y}) scale(${k})"><circle r="13" fill="#ffb35c" opacity=".2"/><path d="M-5 5L-6-4C-6-8-3-9 0-9S6-8 6-4L5 5Z" fill="#ff9d4a"/><rect x="-5" y="5" width="10" height="2" rx="1" fill="#a05a45"/></g>`;
    return s;
  }
  function giftIcon(g) {
    const box = (inner) => `<svg viewBox="-17 -17 34 34" aria-hidden="true">${inner}</svg>`;
    if (g.slot === 'pal') return box(PAL_ART[g.key]);
    if (g.slot === 'sky') return `<svg viewBox="-150 -118 300 236" aria-hidden="true">${skyArt(g.key, seeded(7))}<circle r="60" fill="#3a86b4"/></svg>`;
    if (g.slot === 'sea') return box(`<circle r="13" fill="${g.v[0]}"/><path d="M-8-2q2-2 4 0t4 0 4 0M-5 4q2-2 4 0t4 0" stroke="#fff" stroke-width="1.400" fill="none" stroke-linecap="round" opacity=".75"/>`);
    if (g.slot === 'land') return box(`<circle r="13" fill="#3a86b4"/><path d="M-12-4Q-8-13 1-12T9-3Q3 2-3-1T-12-4ZM-4 11Q2 1 11 5Q6 13-4 11Z" fill="${g.v[0]}" stroke="${g.v[1]}" stroke-width="1.200"/>`);
    if (g.slot === 'air') return box(`<circle r="16" fill="${g.v[0]}" opacity=".3"/><circle r="12.500" fill="${g.v[0]}" opacity=".5"/><circle r="8.500" fill="#3a86b4"/>`);
    return box(`<circle r="8" fill="#3a86b4"/><g transform="rotate(-18)" fill="none" stroke-width="2">${ringArt(g.v[0], 15, 4.6)}</g>`);
  }
  // 星环的几圈线（不画正反面，装扮列表里用；星球上由 smoke-planet.js 分前后半圈）。
  const RAINBOW = ['#f28a7c', '#ffb35c', '#ffe08a', '#7fce7a', '#7cc8f5', '#b59bff'];
  function ringArt(color, rx, ry) {
    if (color === 'rainbow') return RAINBOW.map((c, i) => `<ellipse rx="${rx - i * .9}" ry="${ry - i * .5}" stroke="${c}" stroke-width="1"/>`).join('');
    if (color === 'double') return `<ellipse rx="${rx}" ry="${ry}" stroke="#e8c98a"/><ellipse rx="${rx - 4}" ry="${ry - 2}" stroke="#e8c98a" opacity=".6"/>`;
    return `<ellipse rx="${rx}" ry="${ry}" stroke="${color}"/>`;
  }
  function seeded(seed) { let s = seed; return () => (s = (s * 16807) % 2147483647) / 2147483647; }

  // ===== 卡片上的几行 =====
  function levelHtml(m) { return `<b>Lv.${m.level}</b><i aria-hidden="true"><i style="width:${(m.have / m.need * 100).toFixed(0)}%"></i></i>`; }
  const bar = (ratio) => `<span class="game-bar" aria-hidden="true"><i style="width:${(Math.min(1, ratio) * 100).toFixed(1)}%"></i></span>`;
  function clockText(at) { const t = timeOf(at), n = dayNumOf(at.slice(0, 10)), d = dayOf(n), today = todayNum(); return `${n === today ? '' : n === today - 1 ? '昨天 ' : `${d.m} 月 ${d.d} 日 `}${p2(t.getHours())}:${p2(t.getMinutes())}`; }
  function stopsHtml(m) {
    const near = m.nears[0], hint = (near ? `<button type="button" class="planet-near" data-game-act="medals"><b>快到手「${near.name}」</b><span>${near.text} ›</span></button>` : '')
      + (m.missing.length ? `<button type="button" class="planet-near is-fill" data-game-act="fill"><b>有 ${m.missing.length} 天没打卡</b><span>计时没断，都补上 ›</span></button>` : '');
    if (m.clock) {
      const next = CAT.stops[m.reached], prev = m.reached ? CAT.stops[m.reached - 1].min : 0;
      const pips = CAT.stops.map((x, i) => `<i class="${i < m.reached ? 'is-on' : i === m.reached ? 'is-next' : ''}"${i === m.reached ? ` style="--fill:${((m.minutes - prev) / (x.min - prev) * 100).toFixed(0)}%"` : ''}></i>`).join('');
      return `<div class="planet-pips" role="img" aria-label="前 72 小时 ${CAT.stops.length} 站，到了 ${m.reached} 站">${pips}</div>
        <div class="planet-stop-line"><b>下一站 ${next.name}</b><span id="planetStopWait">再 ${span(next.min - m.minutes)}</span></div>${hint}`;
    }
    if (!m.since && !m.st.streak) return `<button type="button" class="planet-clock" data-game-act="last"><b>从上一根开始计时</b><span>20 分钟就到第一站 ›</span></button>${m.st.total ? hint : ''}`;
    if (!m.nextStage) return hint;
    const from = m.stage ? m.stage.days : 0, left = m.nextStage.days - m.st.total;
    return `${bar((m.st.total - from) / (m.nextStage.days - from))}<div class="planet-stop-line"><b>再 ${left} 天整颗变样</b><span>成为「${m.nextStage.title}」</span></div>${hint}`;
  }
  function picks(n) { return CAT.tasks.length ? [0, 1, 2].map(i => CAT.tasks[(n * 3 + i) % CAT.tasks.length]) : []; }
  function doneTasks() { return (smoke().tasks || {})[dayKey(todayNum())] || []; }
  function tasksHtml(m) {
    const done = doneTasks();
    return picks(m.today).map(t => `<button type="button" class="planet-task" data-game-task="${t.key}" aria-pressed="${done.includes(t.key)}"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.500 4.500 4.500L19 7.500"/></svg>${t.name}</button>`).join('');
  }
  const BOX = '<svg viewBox="-24 -26 48 48" aria-hidden="true"><g><rect x="-16" y="-6" width="32" height="24" rx="3" fill="#e2604f"/><rect x="-3" y="-6" width="6" height="24" fill="#ffe2a0"/></g><g><rect x="-19" y="-13" width="38" height="9" rx="3" fill="#f0796a"/><rect x="-3" y="-13" width="6" height="9" fill="#ffe2a0"/><path d="M0-13C-12-26-17-14 0-13ZM0-13C12-26 17-14 0-13Z" fill="none" stroke="#ffe2a0" stroke-width="3"/></g></svg>';
  function boxHtml(m) { return m.boxes ? `${BOX}<b>有 ${m.boxes} 个盒子没拆</b><span>拆开 ›</span>` : ''; }

  // smoke-planet.js 画完星球以后调这里。
  function render(m) {
    el('planetLevel').innerHTML = levelHtml(m);
    el('planetLevel').setAttribute('aria-label', `${m.level} 级，再 ${m.need - m.have} 经验升级。看成就`);
    el('planetStops').innerHTML = stopsHtml(m);
    el('planetTasks').innerHTML = tasksHtml(m);
    el('planetBox').innerHTML = boxHtml(m);
    el('planetBox').hidden = !m.boxes;
    for (const id of ['planetLevel', 'planetStops', 'planetTasks']) el(id).hidden = false;
    el('planetLast').hidden = !LAST.open;
    el('planetLastStop').hidden = !smoke().last;
    const at = el('planetLastBtn');
    at.hidden = !m.clock;
    if (m.clock) at.textContent = smoke().last ? `上一根 ${clockText(m.since)} ›` : '上一根是几点 ›';
  }

  // 每分钟更新一次；正按着里面的按钮就先不动它。
  function tick(m) { if (!el('planetStops').contains(document.activeElement)) el('planetStops').innerHTML = stopsHtml(m); }

  // ===== 报上一根 =====
  const LAST = { open: false };
  function openLast(open) {
    LAST.open = open;
    if (open) { el('planetLastAt').max = stamp().slice(0, 16); el('planetLastAt').value = (smoke().last || stamp()).slice(0, 16); }
    planet().redraw();
    if (open) el('planetLast').querySelector('button').focus();
  }
  async function saveLast(last) {
    if (SMOKE.busy || deckLocked()) return;
    SMOKE.busy = true;
    const before = planet().model(), data = await deckApi('/api/deck/smoke/last', 'PUT', { last, at: stamp() });
    SMOKE.busy = false;
    if (!(data.ok && data.deck)) { toast('没记上：' + (data.error || '网络错误'), 'err'); return; }
    STATE.deck = data.deck;
    LAST.open = false;
    planet().redraw();
    const m = planet().model(), next = CAT.stops[m.reached];
    if (celebrate(before)) return;
    if (last === null) toast('不计时了，到过的站和经验都留着');
    else toast(next ? `开始计时，再 ${span(next.min - m.minutes)}到「${next.name}」` : '记好了', 'ok');
  }

  // ===== 三件小事 =====
  async function toggleTask(key) {
    if (SMOKE.busy || deckLocked()) return;
    SMOKE.busy = true;
    const before = planet().model(), date = dayKey(todayNum()), done = !doneTasks().includes(key), deck = STATE.deck;
    const tasks = Object.assign({}, smoke().tasks);
    tasks[date] = done ? doneTasks().concat(key) : doneTasks().filter(k => k !== key);
    STATE.deck = Object.assign({}, deck, { smoke: Object.assign({}, smoke(), { tasks }) });
    planet().redraw();
    const data = await deckApi('/api/deck/smoke/task', 'PUT', { date, key, done });
    SMOKE.busy = false;
    STATE.deck = data.ok && data.deck ? data.deck : deck;
    planet().redraw();
    if (!data.ok) { toast('没记上：' + (data.error || '网络错误'), 'err'); return; }
    if (done && !celebrate(before)) toast(doneTasks().length >= 3 ? '三件全做完了，+20 经验' : '+10 经验', 'ok');
  }

  // ===== 收获 =====
  function gainText(before, m) {
    const g = gains(before, m), quote = (list) => list.map(x => `「${x}」`).join('');
    return [g.medals.length ? `成就${quote(g.medals)}` : '', g.eggs.length ? `彩蛋${quote(g.eggs.map(k => CAT.eggs.find(x => x.key === k).name))}` : '', g.levels ? `升到 Lv.${m.level}` : ''].filter(Boolean).join('，');
  }
  // 打卡以后（给了 head）弹「今天的收获」；别的动作只在升级或得了成就时说一句，lead 是这个动作自己要说的话。
  // 回 true = 已经告诉过了，调用的地方不用再提示。
  function celebrate(before, head, lead) {
    const m = planet().model(), g = gains(before, m), text = gainText(before, m);
    if (!text && !(head && g.stage)) return false;
    if (head) { openWin(m, g, head); return true; }
    const line = [lead, text].filter(Boolean).join('，');
    if (g.levels && m.boxes) toastAction(line, '拆盒子', openBox, 9000); else toast(line, 'ok');
    return true;
  }
  async function fillDays() {
    const before = planet().model(), days = before.missing;
    for (const n of days) if (!(await setSmokeDay(n, true))) return;
    if (days.length && !celebrate(before, `补上了 ${days.length} 天`)) toast(`补上了 ${days.length} 天，+${planet().model().exp - before.exp} 经验`, 'ok');
  }
  const REWARD = { mode: '', busy: false };
  function openWin(m, g, head) {
    const latest = CAT.items && CAT.items[m.st.total - 1];
    const row = (mark, title, text) => `<li><i>${mark}</i><div><b>${title}</b><span>${text}</span></div></li>`;
    REWARD.mode = 'win';
    el('rewardTitle').textContent = head;
    el('rewardStage').className = 'reward-stage';
    el('rewardStage').innerHTML = burst() + planet().planetSvg(m, {});
    el('rewardSay').textContent = `+${g.exp} 经验`;
    el('rewardList').innerHTML = [
      g.stage ? row(MEDAL(3), `星球变样了：${g.stage.name}`, `你现在是「${g.stage.title}」`) : '',
      latest ? row(planet().iconSvg(latest.key), latest.did, latest.say) : '',
      ...g.eggs.map(k => { const x = CAT.eggs.find(i => i.key === k); return row(planet().iconSvg(k), `彩蛋：${x.name}`, x.say); }),
      ...g.medals.map(name => { const s = CAT.series.find(x => x.tiers.some(t => t[1] === name)), i = s.tiers.findIndex(t => t[1] === name); return row(MEDAL(i), `成就：${name}`, medalText(s, s.tiers[i][0])); }),
      g.levels ? row(BOX, `升到 Lv.${m.level}`, m.boxes ? `有 ${m.boxes} 个盒子等你拆` : '离下一级又近了') : ''].join('');
    el('rewardMain').textContent = m.boxes ? '拆盒子' : '收下';
    el('rewardOther').textContent = '先收着';
    el('rewardOther').hidden = !m.boxes;
    show();
  }
  function burst() { return `<span class="reward-burst" aria-hidden="true">${Array.from({ length: 12 }, (_, i) => `<i style="--a:${i * 30}deg"></i>`).join('')}</span>`; }
  function show() { el('rewardModal').classList.add('show'); el('rewardMain').focus(); }
  function hide() { el('rewardModal').classList.remove('show'); }
  function openBox() {
    const m = planet().model();
    if (!m.boxes || deckLocked()) { hide(); return; }
    REWARD.mode = 'box';
    el('rewardTitle').textContent = `第 ${m.values.opened + 1} 个盒子`;
    el('rewardStage').className = 'reward-stage is-box';
    el('rewardStage').innerHTML = BOX;
    el('rewardSay').textContent = '轻轻晃了一下，里面有东西。';
    el('rewardList').innerHTML = '';
    el('rewardMain').textContent = '拆开';
    el('rewardOther').textContent = '等会儿再拆';
    el('rewardOther').hidden = false;
    show();
  }
  async function unwrap() {
    if (REWARD.busy) return;
    REWARD.busy = true;
    const before = planet().model(), n = before.values.opened + 1, gift = CAT.gifts[n - 1], data = await deckApi('/api/deck/smoke/open', 'PUT', { n });
    REWARD.busy = false;
    if (!(data.ok && data.deck)) { toast('没拆开：' + (data.error || '网络错误'), 'err'); return; }
    STATE.deck = data.deck;
    planet().redraw();
    const m = planet().model();
    m.wear[gift.slot] = gift;                   // 先试穿给人看，点「换上」才存
    REWARD.mode = 'gift';
    REWARD.gift = gift;
    el('rewardTitle').textContent = gift.name;
    el('rewardStage').className = 'reward-stage is-open';
    el('rewardStage').innerHTML = burst() + planet().planetSvg(m, { pop: ['pal'] });
    el('rewardSay').textContent = gift.say;
    el('rewardMain').textContent = '换上';
    el('rewardOther').textContent = m.boxes ? `先收着，拆下一个（${m.boxes}）` : '先收着';
    el('rewardOther').hidden = false;
    show();
    const g = gains(before, m);
    if (g.medals.length) toast(`成就${g.medals.map(x => `「${x}」`).join('')}`, 'ok');
  }
  async function saveWear(slot, key) {
    const data = await deckApi('/api/deck/smoke/wear', 'PUT', { slot, key });
    if (!(data.ok && data.deck)) { toast('没换上：' + (data.error || '网络错误'), 'err'); return false; }
    STATE.deck = data.deck;
    planet().redraw();
    return true;
  }
  async function rewardMain() {
    if (REWARD.mode === 'win') { if (planet().model().boxes) openBox(); else hide(); return; }
    if (REWARD.mode === 'box') { unwrap(); return; }
    if (REWARD.busy) return;
    REWARD.busy = true;
    const ok = await saveWear(REWARD.gift.slot, REWARD.gift.key);
    REWARD.busy = false;
    if (ok) { if (planet().model().boxes) openBox(); else hide(); }
  }
  function rewardOther() { if (REWARD.mode === 'gift' && planet().model().boxes) openBox(); else hide(); }

  // ===== 图鉴里的「成就」「装扮」=====
  function MEDAL(i) { const c = i >= 5 ? ['#ffd977', '#c8942f'] : i >= 2 ? ['#dfe6ef', '#8b97ab'] : ['#e0a878', '#a2683c']; return `<svg viewBox="-12 -13 24 26" aria-hidden="true"><path d="M-6-12H-1L1-4L-3-2ZM6-12H1L-1-4L3-2Z" fill="#6f8fd6"/><circle cy="4" r="8" fill="${c[0]}" stroke="${c[1]}" stroke-width="1.300"/><path d="M0-1.500L1.500 2.300L5.500 2.500L2.400 5L3.500 9L0 6.800L-3.500 9L-2.400 5L-5.500 2.500L-1.500 2.300Z" fill="${c[1]}"/></svg>`; }
  function medalsHtml(m) {
    const all = CAT.series.reduce((sum, s) => sum + s.tiers.length, 0);
    const row = (s) => {
      const value = m.values[s.key], got = s.tiers.filter(([need]) => value >= need).length, next = s.tiers[got];
      const now = s.key === 'far' ? Math.floor(value / 60) : Math.floor(value), goal = next && (s.key === 'far' ? next[0] / 60 : next[0]);
      return `<li class="medal-row${got ? '' : ' is-none'}"><i>${MEDAL(Math.max(0, got - 1))}</i><div><b>${s.name}<span>${got} / ${s.tiers.length}</span></b>
        ${got ? `<p class="medal-names">${s.tiers.slice(0, got).map(([need, name], i) => `<span class="${i >= 5 ? 'is-gold' : i >= 2 ? 'is-silver' : ''}" title="${medalText(s, need)}">${name}</span>`).join('')}</p>` : ''}
        ${next ? `${bar(value / next[0])}<small>下一枚「${next[1]}」：${medalText(s, next[0])}<span>${now.toLocaleString('en-US')} / ${goal.toLocaleString('en-US')}</span></small>` : '<small>全部拿到了</small>'}</div></li>`;
    };
    return `<div class="game-level"><b>Lv.${m.level}</b>${bar(m.have / m.need)}<span>再 ${m.need - m.have} 经验升级</span></div>
      <p class="dex-facts"><span>成就 ${m.medals.length} / ${all}</span><span>一共 ${m.exp.toLocaleString('en-US')} 经验</span></p><ul class="medal-list">${CAT.series.map(row).join('')}</ul>
      <p class="dex-body-tip">经验来自到站、无烟日、扛过烟瘾、三件小事、成就和彩蛋。升一级得一个盒子。</p>`;
  }
  const SLOT_NAME = { pal: '伴星', sea: '海', land: '陆地', air: '光晕', ring: '星环', sky: '天空' };
  function wearHtml(m) {
    const owned = CAT.gifts.slice(0, m.values.opened);
    return `<p class="dex-facts"><span>拆出 ${owned.length} / ${CAT.gifts.length} 件</span>${m.boxes ? `<button type="button" class="deck-link" data-game-act="box">还有 ${m.boxes} 个盒子没拆 ›</button>` : `<span>升到 Lv.${m.level + 1} 得下一个盒子</span>`}</p>
      ${Object.entries(SLOT_NAME).map(([slot, name]) => {
        const mine = owned.filter(g => g.slot === slot), rest = CAT.gifts.filter(g => g.slot === slot).length - mine.length, on = m.wear[slot];
        const option = (key, label, icon, active, say) => `<button type="button" class="dex-cell" data-game-wear="${slot}:${key}" aria-pressed="${active}" title="${say}">${icon}<span>${label}</span></button>`;
        return `<h4 class="dex-head">${name}<span>${rest ? `还有 ${rest} 件在盒子里` : '齐了'}</span></h4><div class="dex-grid">${option('', slot === 'pal' || slot === 'sky' ? '不放' : '原来的', '<svg viewBox="-17 -17 34 34" aria-hidden="true"><circle r="11" fill="none" stroke="currentColor" stroke-width="1.500" stroke-dasharray="3 3"/></svg>', !on, '换回原来的样子')}${mine.map(g => option(g.key, g.name, giftIcon(g), on === g, g.say)).join('')}</div>`;
      }).join('')}`;
  }

  // ===== 接线 =====
  function act(name) {
    if (name === 'medals') planet().openDex('medals');
    else if (name === 'box') openBox();
    else if (name === 'last') openLast(!LAST.open);
    else if (name === 'fill') fillDays();
  }
  function bind(id, type, fn) { const node = el(id); if (node) node.addEventListener(type, fn); }
  function onAct(ev) {
    const btn = ev.target.closest('[data-game-act], [data-game-wear]');
    if (!btn) return;
    if (btn.dataset.gameAct) { act(btn.dataset.gameAct); return; }
    const id = btn.dataset.gameWear, [slot, key] = id.split(':');
    saveWear(slot, key || null).then((ok) => {
      if (!ok) return;
      const gift = CAT.gifts.find(g => g.key === key && g.slot === slot), again = el('planetDexBody').querySelector(`[data-game-wear="${id}"]`);
      if (gift) el('planetDexSay').textContent = `${gift.name}：${gift.say}`;
      if (again) again.focus();
    });
  }
  bind('planetLevel', 'click', () => act('medals'));
  bind('planetStops', 'click', onAct);
  bind('planetDexBody', 'click', onAct);
  bind('planetBox', 'click', openBox);
  bind('planetLastBtn', 'click', () => openLast(!LAST.open));
  bind('planetLastCancel', 'click', () => openLast(false));
  bind('planetLastStop', 'click', () => saveLast(null));
  bind('planetLast', 'click', (ev) => { const btn = ev.target.closest('[data-last-ago]'); if (btn) saveLast(stampOf(new Date(CAL.now() - btn.dataset.lastAgo * 60000))); });
  bind('planetLastForm', 'submit', (ev) => { ev.preventDefault(); const at = el('planetLastAt').value; if (at) saveLast(at.length === 16 ? at + ':00' : at); });
  bind('planetTasks', 'click', (ev) => { const btn = ev.target.closest('[data-game-task]'); if (btn) toggleTask(btn.dataset.gameTask); });
  bind('rewardMain', 'click', rewardMain);
  bind('rewardOther', 'click', rewardOther);
  bind('rewardClose', 'click', hide);

  return { extend, render, tick, gains, gainText, celebrate, span, stamp, timeOf, picks, skyArt, whale, streaks, palArt: PAL_ART, ringColors: RAINBOW, medalsHtml, wearHtml, openBox, saveLast };
})();
