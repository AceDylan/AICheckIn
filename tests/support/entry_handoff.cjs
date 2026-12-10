/* 在隔离的 VM 里启动实际页面。重新加载 = 新的 JS / DOM，只保留该标签的地址与 sessionStorage。 */
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const { stub, script, responses } = JSON.parse(fs.readFileSync(0, 'utf8'));
const tick = () => new Promise(r => setTimeout(r, 8));
const hub = 'https://hub.example', halo = 'https://halo.example';
const config = locked => ({...responses['/api/configs'], locked, private: true, admin_unlocked: !locked,
  chat: locked ? null : {url: halo}, vault_embed: locked ? null : {url: 'https://vault.example'}});
function boot(url, store, initialLocked) {
  const calls = [], app = { locked: initialLocked, authOK: false, mode: 'ok', calls, landings: [] };
  const ctx = vm.createContext({console, URL, URLSearchParams, AbortController, clearTimeout, queueMicrotask,
    setTimeout: (fn, ...args) => setTimeout(fn, ...args).unref(), setInterval: (...a) => setInterval(...a).unref(),
    clearInterval, process: {on() {}}, __RESPONSES: responses, URL0: url, APP: app,
    sessionStorage: {getItem: k => store.get(k), setItem: (k,v) => store.set(k,v), removeItem: k => store.delete(k)}});
  function run(src) { return vm.runInContext(src, ctx); }
  run(stub);
  run(`
    location = new URL(URL0);
    delete navigator.serviceWorker;
    history.pushState = history.replaceState = (_, __, href) => { location = new URL(href, location); };
    const events = {};
    for (const id of ['adminForm', 'askForm', 'askCancel', 'linkCancel']) {
      el(id).addEventListener = (type, fn) => events[id + ':' + type] = fn;
    }
    const fire = (id, type) => events[id + ':' + type]({preventDefault(){}});
    for (const view of ['chat', 'vault']) {
      VIEWS.push(view);
      el('view-' + view).classList.toggle = function(cls, on) { if (cls === 'active' && on) activeView = view; origToggle.call(this,cls,on); };
    }
    el('askText').setSelectionRange = () => {};
    for (const id of ['chatStage', 'vaultStage']) {
      let frame;
      el(id).querySelector = () => frame || null;
      el(id).appendChild = child => { frame = child; frame.remove = () => {frame = null}; };
    }
    document.body.appendChild = child => { if (child.src && child.src.startsWith('/vault/open?')) APP.landings.push(child.src); };
  `);
  ctx.fetch = async (path, opts={}) => {
    const body = JSON.parse(opts.body || '{}'); calls.push({path, method: opts.method || 'GET', body});
    let data = responses[path] || {ok: true}, status = 200;
    if (path === '/api/configs') data = config(app.locked);
    if (path === '/api/auth') data = {ok: app.authOK};
    if (path === '/api/chat/ticket') {
      let src = halo + '/';
      if (body.prompt) src += 'auth?' + new URLSearchParams({redirect:'/?' + new URLSearchParams({q:body.prompt})});
      if (app.mode === 'offline') throw Error('offline');
      if (app.mode === '500') status = 500;
      if (app.mode === 'wait') await new Promise(r => { app.release = r; });
      if (app.mode === 'foreign') src = 'https://other.example/';
      if (app.mode === 'blank') src = halo + '/';
      data = {ok: app.mode !== 'rejected', sso: false, url: src, prompt: body.prompt || '', framed_ok: app.mode !== 'no-frame'};
      if (app.mode === 'json') return {ok: true, json: () => {throw Error('invalid json')}};
    }
    return {ok: status === 200, status, headers:{get:()=>null}, json: async () => data};
  };
  run(script);
  return {run,app};
}
async function chat() {
  const {run,app} = boot(hub+'/', new Map(), false);
  await tick();
  run("switchView('chat')"); await tick();
  run("globalThis.oldFrame = chatFrame(); switchView('bookmarks'); runHomeSearchRow({type:'ai',query:'original'})");
  const text = '保留 & # 文本\n第二行';
  run("el('askText').value = "+JSON.stringify(text));
  const sent = () => app.calls.filter(c => c.path === '/api/chat/ticket' && c.body.prompt);
  for (const mode of ['offline', '500', 'json', 'rejected', 'foreign', 'blank', 'no-frame']) {
    app.mode = mode;
    run("fire('askForm','submit')"); await tick();
    assert.equal(run("el('askText').value"), text, mode);
    assert.equal(run("oldFrame === chatFrame() && el('askModal').classList.contains('show')"), true, mode);
    assert.match(run("el('askSend').textContent"), /重试/, mode);
  }
  await run('loadConfigs()'); assert.equal(sent().length, 7);
  app.mode = 'wait';
  run("fire('askForm','submit'); fire('askForm','submit')");
  assert.equal(sent().length, 8);
  app.release(); await tick();
  assert.equal(run("currentViewName() === 'chat' && oldFrame !== chatFrame()"), true);
  const landed = new URL(run('chatFrame().src'));
  assert.equal(new URL(landed.searchParams.get('redirect'), halo).searchParams.get('q'), text);
  await run('loadConfigs()'); assert.equal(sent().length, 8);
  // 待返回期间取消：新票不能偷偷换框。光打开聊天时仍保留原先的降级。
  run("globalThis.oldFrame = chatFrame(); openAsk('取消的问题','search'); fire('askForm','submit'); fire('askCancel','click')");
  app.release(); await tick(); assert.equal(run("oldFrame === chatFrame()"), true);
  app.mode='offline'; await run("closeChat(); openChat()");
  assert.equal(new URL(run('chatFrame().src')).origin, halo);
  assert.equal(new URL(run('chatFrame().src')).searchParams.has('redirect'), false);
}
async function handoff(kind) {
  const url = hub + (kind === 'note' ? '/?note=' + encodeURIComponent('调研/计划 A.md') : '/?title=示例&url=https%3A%2F%2Fshare.example%2Fx');
  const store = new Map();
  const first = boot(url, store, true); await tick();
  const pending = first.run('location.href');
  assert.match(pending, /\?handoff=[0-9a-f-]+#settings$/);
  assert.equal(store.size,1);
  const {run,app} = boot(pending,store,true); await tick();
  await run("fire('adminForm','submit')"); assert.equal(store.size,1);
  app.authOK=true;
  await run("fire('adminForm','submit')"); assert.equal(store.size,1);
  assert.equal(app.landings.length,0);
  assert.equal(run("el('linkModal').classList.contains('show')"),false);
  app.locked=false;
  run("unlockFromHome()");
  await run("fire('adminForm','submit')");
  await tick();
  assert.equal(store.size,0);
  assert.equal(run('location.search'),'');
  if (kind==='note') {
    assert.equal(run('currentViewName()'),'vault');
    assert.equal(decodeURIComponent(new URL(app.landings[0], hub).searchParams.get('to')), '/note/调研/计划 A.md');
  } else {
    assert.equal(run("el('lk_name').value"),'示例'); assert.equal(run("el('lk_url').value"),'https://share.example/x');
    assert.equal(run("el('linkModal').classList.contains('show')"),true);
    run("fire('linkCancel','click')");
  }
  await run('loadConfigs()');
  assert.equal(app.landings.length,kind==='note'?1:0);
  assert.equal(run("el('linkModal').classList.contains('show')"), false);
  assert.equal(app.calls.some(c=>c.method!=='GET' && c.path.includes('/api/link')),false);
  // 已消费的旧入口、过期 / 损坏的暂存：均不能重放。
  for (const bad of ['gone','expired','invalid']) {
    const key = new URL(pending).searchParams.get('handoff');
    if (bad !== 'gone') store.set('bh.entry-handoff.v1', JSON.stringify({id:key, expires:Date.now()+(bad==='expired'?-1:60000), intent:
      bad==='expired'?{kind:'note',path:'test.md'}:{kind:'share',url:'https://user:password@fake.example',name:'bad'}}));
    const next = boot(pending,store,false); await tick();
    assert.equal(next.app.landings.length,0); assert.equal(next.run("el('linkModal').classList.contains('show')"),false);
    assert.equal(store.size,0);
  }
}
(async () => { await chat(); await handoff('note'); await handoff('share'); console.log('entry handoffs passed'); })()
  .catch(e => {console.error(e); process.exitCode=1});
