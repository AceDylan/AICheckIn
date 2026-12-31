// Each lot is backed by [completed, estimated repairs, latest suggestion timestamp].
// All labels and SVG attributes come from this catalogue or server-validated integers.
globalThis.HubCity = (() => {
  const lots = [
    ['studio', '摄影棚', 'HaloCamera', '#fbaab6'],
    ['plaza', '广场', 'Hub', '#ffc678'],
    ['lab', '研究所', 'Hermes', '#9be1ae'],
    ['tower', '指挥塔', 'HaloWebUI', '#8dedff'],
    ['power', '能源站', 'llm-gateway', '#b19aff'],
    ['port', '自由港', '其他与未归类', '#ffac91'],
    ['radar', '雷达站', 'cfsm-sao', '#82bfed'],
    ['library', '图书馆', 'WebObsidian', '#e8b0fb']
  ];
  const levels = [0, 1, 3, 6, 10, 16, 25, 40, 60, 85, 115, 150, 200];
  const tier = n => levels.filter(v => n >= v).length - 1;
  let selected = 3, last, day = false;
  function building([id, label, project, color], i, city) {
    const [n,, at] = city[id] || [0, 0, 0];
    const h = 9 + tier(n) * 10, x = 7 + i * 40, y = 159 - h;
    const quiet = Date.now()/1000 - at > 604800;
    const roof = [
      '<circle cx="14" cy="-6" r="8"/>', '<path d="M0 0L14 -9L28 0Z"/>',
      '<path d="M2 0V-9H10V0M17 0V-15H25V0Z"/>','<path d="M5 0L14 -23L23 0Z"/>',
      '<path d="M5 -10L14 -21L23 -10L14 -1Z"/>','<path d="M2 0V-9H26V0Z"/>',
      '<path d="M14 0V-9Q3 -9 3 -19H25Q25 -9 14 -9Z"/>','<path d="M-2 0L14 -12L30 0Z"/>'
    ][i];
    let windows = '';
    for (let j = 0; j < tier(n); j++) {
      windows += `<path d="M4 ${j*10+7}h5m3 0h5m3 0h4" stroke="${quiet ? '#668099' : j%3 ? color : '#fff9d7'}" stroke-width="4"/>`;
    }
    return `<g transform="translate(${x} ${y})" fill="${color}">
      ${n ? roof : ''}<path d="M0 0h28v${h}H0Z" fill="#233759" stroke="${color}"/>
      <path d="M28 0l6 5v${h}l-6 -5Z" opacity=".6"/>${windows}
      ${i===selected?'<path d="M9 -33h10l-5 6Z" fill="#fff"/>':''}
      ${n>=100?'<text y="-10" font-size="14">🏆</text>':''}</g>`;
  }
  function render(city) {
    const box = document.getElementById('cityBox'), meta = document.getElementById('deckCityMeta');
    if (!box || city === last) return;
    last = city;
    if (!city) { box.textContent = '解锁后可查看已同步的城市。'; meta.textContent = ''; box.onclick = null; return; }
    const total = Object.values(city).reduce((sum, row) => sum + row[0], 0);
    meta.textContent = total + ' 项建设';
    function paint() {
      const [key, name, project] = lots[selected];
      const [n, repairs, at] = city[key] || [0,0,0];
      const next = levels[tier(n)+1];
      const district = total>=300 ? '星际都会' : total>=150 ? '海湾新城' : total>=50 ? '工业街区' : '开拓营地';
      box.innerHTML = `<div class="city-scene">
        <svg viewBox="0 0 328 192" aria-hidden="true">
         <defs><linearGradient id="bhHorizon" x2="0" y2="1"><stop stop-color="${day?'#4c97c4':'#0b1945'}"/><stop offset="1" stop-color="${day?'#ffdfa2':'#9267b2'}"/></linearGradient></defs>
         <rect width="328" height="192" fill="url(#bhHorizon)"/>
         <circle r="17" cx="51" cy="38" fill="#fff0b1"/>
         ${day?'':'<circle r="16" cx="58" cy="32" fill="#23275a"/>'}
         ${Array.from({length:35},(_,i)=>`<circle cx="${i*47%328}" cy="${i*i%94}" r=".85" fill="white"/>`).join('')}
         <path d="M0 120L72 74L92 106L171 55L262 113L328 83V163H0Z" fill="#394278" opacity=".56"/>
         <path d="M0 157H328V192H0Z" fill="#112849"/>
         ${lots.map((lot,i)=>building(lot,i,city)).join('')}
         <path d="M0 170H328" stroke="#9ec9fa" stroke-dasharray="14 8"/>
         ${total>=150?'<path d="M0 184H328" stroke="#52cfdd" stroke-width="8"/><path d="M75 181H103L98 186H80Z" fill="#fff"/>':''}
        </svg>
        <div class="city-hit">${lots.map(([,label],i)=>`<button type="button" data-lot="${i}" aria-label="${label}" aria-pressed="${i===selected}"></button>`).join('')}</div>
      </div>
      <div class="city-title"><b>${district}</b><button type="button" data-sky>${day?'看夜景':'看白昼'}</button></div>
      <div class="city-lots">${lots.map(([,label],i)=>`<button type="button" data-lot="${i}" aria-pressed="${i===selected}">${label}</button>`).join('')}</div>
      <p><b>${project} · ${name} Lv.${tier(n)}</b>　${!n?'待开工':Date.now()/1000-at>604800?'休整中':'建设中'}</p>
      <p>${n} 项完成 · 约 ${repairs} 次维修 · ${next?'还差 '+(next-n)+' 项扩建':'地标已落成'}</p>
      <progress max="${next||n}" value="${n}"></progress>
      <details><summary>城市档案 · ${total>=300?'都会落成':'下一区 '+[50,150,300].find(v=>v>total)+' 项'}</summary>
      按已完成建议计数，维修按标题估算。七天没有新入选建议的楼宇熄灯。单楼满 100 项授予奖杯。${at?'最近一项提出于 '+new Date(at*1000).toLocaleDateString('zh-CN'):''}</details>`;
    }
    paint();
    box.onclick = e => {
      const btn=e.target.closest('button');
      if (!btn) return;
      if (btn.hasAttribute('data-sky')) day=!day;
      else selected=Number(btn.dataset.lot);
      const focus=btn.matches(':focus-visible');
      paint();
      if (focus) box.querySelector(btn.hasAttribute('data-sky')?'[data-sky]':'.city-lots [aria-pressed=true]').focus();
    };
  }
  return {render};
})();
