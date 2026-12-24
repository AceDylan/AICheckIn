/* 点选改界面：在本站页面或四个内嵌服务的页面上点一个元素、写一句话，拼成一条派给 runner 的需求。
 *
 * 内嵌页是别的站，这边读不到里面：把点的位置换成框内坐标去问它（host.ask），它回那个元素和外面各层的标签、
 * 名字、位置，高亮框、「选大一层」和拼文字仍在这边做。需求里写明是哪个项目的仓库，runner 就在那里干活。
 *
 * 只负责「选中」和「拼文字」：不改页面样式、不发请求。需求经 host.send 走「发送到 AI 聊天」那条路，
 * HaloWebUI 只把它填进输入框，由人看过再点发送。runner 照 docs/DESIGN_REQUEST.md 做。
 *
 * 带走的只有元素的结构（标签、id、类名）、标题 / 按钮上的字和窗口环境；输入框的值、普通正文一律不取
 * （签到配置里点开过的令牌就是一段普通正文）。
 */
(function (root) {
  'use strict';

  const VIEW_NAMES = { bookmarks: '收藏库', chat: 'AI 聊天', vault: '笔记', fleet: '监控', gateway: '网关', checkin: '签到中心', configs: '签到中心 服务配置', history: '签到中心 运行记录', settings: '系统设置' };
  // 与后端 CHAT_REDIRECT_MAX 同一条线：「/?q=…&models=…」超过它，对面整条丢掉。给模型名留 220。
  const PROMPT_BUDGET = 2048 - 4 - 220;
  // 内嵌视图 → 它自己的项目和在 runner 主机上的仓库（写了路径，Hermes 就在那个仓库里派活，不靠认名字）。
  const FRAME_PROJECTS = {
    chat: ['HaloWebUI', '/root/HaloWebUI'], vault: ['WebObsidian', '/root/work/webobsidian'],
    fleet: ['CFSM-SAO', '/root/work/cfsm-sao'], gateway: ['llm-gateway', '/root/work/llm-gateway'],
  };
  const MODES = {
    plan: '先出 3 个方案的效果图，我选定后再改代码，并按发布流程做。',
    direct: '直接改，按发布流程做。',
  };
  const NAMED = 'button, a, summary, label, h1, h2, h3, h4, h5, h6, legend, th, [role="tab"], [role="menuitem"]';

  function tidy(text, max) {
    const chars = Array.from(String(text == null ? '' : text).replace(/\s+/g, ' ').trim());
    return chars.length > max ? chars.slice(0, max - 1).join('') + '…' : chars.join('');
  }
  // 后端用 quote(safe="") 编码，比 encodeURIComponent 多编这几个字符。
  function encodedLength(text) {
    return encodeURIComponent(text).replace(/[!'()*]/g, '%00').length;
  }
  function ownName(el) {
    const label = el.getAttribute('aria-label') || el.getAttribute('title');
    if (label) return tidy(label, 20);
    if (el.matches(NAMED)) return tidy(el.textContent, 20);
    const by = el.getAttribute('aria-labelledby'), head = (by && document.getElementById(by.split(' ')[0])) || el.querySelector('h1, h2, h3, h4');
    return head ? tidy(head.textContent, 20) : '';
  }
  function step(tag, id, classes) {
    return tag + (id ? '#' + id : '') + classes.slice(0, 3).map(name => '.' + name).join('');
  }
  // 从元素往上写到最近一个有 id 的祖先为止（最多 4 层），够在源码里搜到它。
  function path(el) {
    const steps = [];
    for (let node = el; node && node !== document.body && node !== document.documentElement && steps.length < 4; node = node.parentElement) {
      steps.push(step(node.localName, node.id, Array.from(node.classList)));
      if (node.id) break;
    }
    return tidy(steps.join(' < ') || 'body', 150);
  }
  // 点到图标的线条、图片这类碎片时，选它外面那个真正的控件。
  function pickable(el) {
    if (!el || el.nodeType !== 1) return null;
    const svg = el.closest('svg');
    const node = svg ? svg.parentElement : el;
    return !node || node === document.documentElement ? document.body : node;
  }
  function describe(el, view) {
    const names = [VIEW_NAMES[view] || view || '页面'];
    const side = el.closest('.sidebar'), modal = el.closest('.modal-mask');
    if (side) names[0] = '侧栏 / 底栏';
    if (modal) names.push('弹窗');
    const chain = [];
    for (let node = el; node && node !== document.body && !node.matches('.view, .sidebar, main'); node = node.parentElement) {
      const name = ownName(node);
      if (name && !chain.includes(name)) chain.unshift(name);
    }
    names.push(...chain.slice(-2));
    const box = el.getBoundingClientRect();
    return { where: names.join(' › '), path: path(el), size: `${Math.round(box.width)}×${Math.round(box.height)}` };
  }
  // 内嵌页的回答来自另一个站：只留长得对的字段，字里的换行和多余长度去掉，别的不进需求。
  function frameChain(data) {
    const plain = (value, max) => typeof value === 'string' ? tidy(value, max) : '';
    const word = value => typeof value === 'string' && /^[\w:.\/[\]%()#,!-]{1,60}$/.test(value) ? value : '';
    return (data && Array.isArray(data.chain) ? data.chain.slice(0, 24) : [])
      .filter(item => item && [item.x, item.y, item.w, item.h].every(Number.isFinite) && word(item.tag))
      .map(item => ({
        tag: word(item.tag), id: word(item.id), name: plain(item.name, 20),
        // svelte-xxxxx 是编译时加的，源码里搜不到
        cls: (Array.isArray(item.cls) ? item.cls : []).map(word).filter(name => name && !name.startsWith('svelte-')),
        x: item.x, y: item.y, w: item.w, h: item.h,
      }));
  }
  function describeFrame(pick) {
    const levels = pick.chain.slice(pick.level).filter(item => item.tag !== 'body'), names = [];
    for (const item of levels) if (item.name && !names.includes(item.name) && names.length < 2) names.unshift(item.name);
    const steps = [];
    for (const item of levels.slice(0, 4)) { steps.push(step(item.tag, item.id, item.cls)); if (item.id) break; }
    const box = pick.chain[pick.level], page = pick.page && pick.page !== '/' ? ' ' + pick.page : '';
    return {
      where: [(VIEW_NAMES[pick.view] || pick.view) + page, ...names].join(' › '),
      path: tidy(steps.join(' < ') || 'body', 150), size: `${Math.round(box.w)}×${Math.round(box.h)}`, view: pick.view,
    };
  }
  // 再往外一层：跟里面一样大的壳子跳过，不然点了「选大一层」框没有变化。
  function outerLevel(chain, level) {
    const now = chain[level];
    for (let i = level + 1; i < chain.length; i++) if (Math.abs(chain[i].w - now.w) > 1 || Math.abs(chain[i].h - now.h) > 1) return i;
    return level;
  }
  // 内嵌页：先写它自己有多大、用的什么主题，再写整个窗口。
  function environment(pick, theme) {
    const touch = root.matchMedia && root.matchMedia('(pointer: coarse)').matches ? '触屏' : '鼠标', windowSize = `${root.innerWidth}×${root.innerHeight}`;
    if (pick) return `${pick.frame.clientWidth}×${pick.frame.clientHeight}（内嵌，整个窗口 ${windowSize}） ${touch} 主题 ${theme}`;
    const html = document.documentElement, wall = html.classList.contains('wall-on') || html.classList.contains('wall-day');
    return [windowSize, touch, html.getAttribute('data-theme') === 'light' ? '浅色' : '深色', wall ? '开壁纸' : '不开壁纸'].join(' ');
  }
  // 「/officlaude」后面不能以「改」「补充」「继续」「停止」这些词开头：Hermes 会把它当成对正在跑的任务说话，而不是新任务。
  function compose(info, want, mode) {
    const [name, dir] = FRAME_PROJECTS[info.view] || ['Hub'];
    return [
      `/officlaude ${name} 界面需求，照${dir ? ` ${dir} ` : ''}仓库 docs/DESIGN_REQUEST.md 做。${MODES[mode] || MODES.plan}`,
      '要求：' + String(want || '').replace(/\s*\n\s*/g, ' ').trim(),
      '位置：' + info.where,
      `元素：${info.path}（${info.size}）`,
      '环境：' + info.env,
    ].join('\n');
  }
  // 还能写多少个汉字（负数 = 超了）。
  function room(info, want) {
    return Math.floor((PROMPT_BUDGET - encodedLength(compose(info, want, 'plan'))) / 9);
  }

  // host: { view(): 当前视图名, frame(): 当前视图的内嵌框（没有就 null）, theme(): 内嵌页此刻的主题,
  //         ask(x, y): 问内嵌页那个位置是什么（不回话就 null）, onPick(info), onStop() }
  function create(host) {
    const $ = id => document.getElementById(id);
    const bar = $('designBar'), frame = $('designFrame'), hint = $('designHint');
    const EVENTS = ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'auxclick', 'contextmenu', 'touchstart', 'touchend', 'dragstart'];
    // 选中的东西二选一：el = 本站元素；pick = 内嵌页回的 { view, frame, page, chain, level }。
    let on = false, paused = false, el = null, pick = null, press = null, asking = 0;
    const chosen = () => el || pick;
    const chosenInfo = () => pick ? describeFrame(pick) : describe(el, host.view());
    function chosenBox() {
      if (!pick) return el.getBoundingClientRect();
      const outer = pick.frame.getBoundingClientRect(), at = pick.chain[pick.level];
      const left = Math.max(outer.left, outer.left + at.x), top = Math.max(outer.top, outer.top + at.y);
      const right = Math.min(outer.right, outer.left + at.x + at.w), bottom = Math.min(outer.bottom, outer.top + at.y + at.h);
      return { left, top, right, bottom, width: Math.max(0, right - left), height: Math.max(0, bottom - top) };
    }

    function dockBar() {
      const foot = document.querySelector('.sidebar').getBoundingClientRect();
      const taken = foot.top > innerHeight / 2 ? innerHeight - foot.top : 0;   // 手机底栏占掉的高度
      bar.style.setProperty('--dock', Math.max(0, taken) + 'px');
    }
    function place() {
      if (!on) return;
      dockBar();
      if ((el && !el.isConnected) || (pick && pick.frame !== host.frame())) { select(null); return; }   // 重绘把它换掉了，或换了页、换了框
      frame.hidden = !chosen() || paused;
      if (!chosen()) { bar.classList.remove('is-top'); return; }
      const box = chosenBox();
      Object.assign(frame.style, { left: box.left + 'px', top: box.top + 'px', width: box.width + 'px', height: box.height + 'px' });
      // 选中的东西压在操作条底下就把操作条挪到顶上；整页那么高的不挪。
      bar.classList.remove('is-top');
      const own = bar.getBoundingClientRect();
      const covered = box.bottom > own.top && box.top < own.bottom && box.right > own.left && box.left < own.right;
      bar.classList.toggle('is-top', covered && box.top > own.height + 24);
    }
    function sync(text) {
      hint.textContent = text || (paused ? '先操作页面，摆到要改的样子再点「继续选」'
        : chosen() ? chosenInfo().where : '点一下要改的地方');
      bar.classList.toggle('is-paused', paused);
      $('designPause').textContent = paused ? '继续选' : '先操作页面';
      $('designUp').hidden = $('designNext').hidden = paused || !chosen();
      document.documentElement.classList.toggle('design-picking', on && !paused);
      place();
    }
    function select(next) { asking++; el = next; pick = null; sync(); }
    // 内嵌页可能正忙，也可能是还不会回答的旧版或登录页：等到 host.ask 说没有为止；期间又点了别处，晚到的回答作废。
    async function askFrame(inner, x, y) {
      const view = host.view(), outer = inner.getBoundingClientRect();
      select(null);
      const mine = asking;
      sync('正在看这是哪里…');
      const data = await host.ask(x - outer.left, y - outer.top);
      if (!on || mine !== asking) return;
      const chain = frameChain(data);
      if (!chain.length) { sync('这一页没有回应，选不了：可能还没加载好，或者要刷新页面用上新版'); return; }
      pick = { view, frame: inner, page: typeof data.page === 'string' ? tidy(data.page, 40) : '', chain, level: 0 };
      sync();
    }
    function hit(x, y) {
      const node = pickable(document.elementFromPoint(x, y));
      if (!node) return;
      // 选的时候框不吃指针（不然点击进了框里，这边收不到），所以点到的是它外面的容器：看这一点在不在框里。
      const inner = host.frame(), box = inner && node.contains(inner) && inner.getBoundingClientRect();
      if (box && box.width && x >= box.left && x <= box.right && y >= box.top && y <= box.bottom) askFrame(inner, x, y);
      else select(node);
    }
    function act(id) {
      if (id === 'designQuit') stop();
      else if (id === 'designPause') { paused = !paused; if (paused) select(null); else sync(); }
      else if (id === 'designUp' && pick) { pick.level = outerLevel(pick.chain, pick.level); sync(); }
      else if (id === 'designUp') { if (el && el !== document.body && el.parentElement) select(pickable(el.parentElement)); }
      else if (id === 'designNext' && chosen()) { const info = Object.assign(chosenInfo(), { env: environment(pick, host.theme()) }); stop(); host.onPick(info); }
    }
    // 挂在 window 的捕获阶段，页面自己的监听一个都收不到：选元素时不会误开链接、误触发按钮或拖拽。
    function onEvent(e) {
      const inBar = e.target instanceof Element && bar.contains(e.target);
      if (paused && !inBar) return;
      e.stopImmediatePropagation();
      if (inBar) {
        if (e.type === 'mousedown') e.preventDefault();   // 不抢焦点：正开着的下拉、菜单不会因为点操作条而收起
        const button = e.type === 'click' && e.target.closest('button');
        if (button) act(button.id);
        return;
      }
      if (e.type !== 'pointerdown' && e.type !== 'pointerup' && e.cancelable && !e.type.startsWith('touch')) e.preventDefault();   // 触摸滚动照常
      if (e.type === 'pointerdown') press = e.isPrimary !== false && !e.button ? { x: e.clientX, y: e.clientY } : null;
      else if (e.type === 'pointerup' && press) {
        const moved = Math.hypot(e.clientX - press.x, e.clientY - press.y);
        press = null;
        if (moved < 10) hit(e.clientX, e.clientY);   // 用 pointerup 而不是 click：禁用的按钮不发 click
      } else if (e.type === 'click' && e.detail === 0) select(pickable(e.target));   // 键盘：Tab 到控件按回车
    }
    function onKey(e) {
      if (e.key !== 'Escape' || (paused && document.querySelector('.modal-mask.show'))) return;
      e.stopImmediatePropagation();
      stop();
    }
    function cancelPress() { press = null; }
    // 窗口变了，内嵌页自己重新排过，记下的位置作废。
    function resized() { if (pick) select(null); else place(); }
    function listen(method) {
      EVENTS.forEach(type => root[method](type, onEvent, { capture: true, passive: type.startsWith('touch') }));
      root[method]('pointercancel', cancelPress, true);
      root[method]('keydown', onKey, true);
      root[method]('scroll', place, true);
      root[method]('resize', resized);
    }
    function start() {
      if (on) return;
      on = true; paused = false; el = pick = null;
      listen('addEventListener');
      bar.hidden = false;
      sync();
    }
    function stop() {
      if (!on) return;
      on = false; el = pick = null; asking++;
      listen('removeEventListener');
      bar.hidden = frame.hidden = true;
      bar.classList.remove('is-top');
      document.documentElement.classList.remove('design-picking');
      host.onStop();
    }
    return { start, stop, active: () => on };
  }

  root.HubDesign = { create, compose, room, describe, pickable, frameChain, describeFrame, outerLevel };
})(typeof window === 'undefined' ? globalThis : window);
