/* 在隔离的 VM 里启动实际页面。重新加载 = 新的 JS / DOM，只保留该标签的地址与 sessionStorage。 */
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const { stub, script, responses, scenario } = JSON.parse(fs.readFileSync(0, 'utf8'));
const tick = () => new Promise(r => setTimeout(r, 8));
const hub = 'https://hub.example', halo = 'https://halo.example';
const config = locked => ({...responses['/api/configs'], locked, private: true, admin_unlocked: !locked,
  chat: locked ? null : {url: halo}, vault_embed: locked ? null : {url: 'https://vault.example'}});
function boot(url, store, initialLocked, options = {}) {
  const calls = [], app = { locked: initialLocked, authOK: false, mode: 'ok', calls, landings: [], options };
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
    for (const id of ['adminForm', 'askForm', 'askCancel', 'linkCancel', 'linkSave', 'shareAsk', 'shareNote', 'askVault', 'askText', 'copyGroupMarkdown', 'libMore', 'bmSearch']) {
      el(id).addEventListener = (type, fn) => events[id + ':' + type] = fn;
    }
    const fire = (id, type, extra={}) => events[id + ':' + type]({preventDefault(){}, ...extra});
    el('copyGroupMarkdown').click = () => fire('copyGroupMarkdown','click');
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
    const create = document.createElement;
    document.createElement = tag => {
      const node = create(tag);
      node.querySelector = sel => sel === 'button' && node.className === 'toast has-action' ? makeEl('action') : null;
      return node;
    };
    document.body.appendChild = child => { if (child.src && child.src.startsWith('/vault/open?')) APP.landings.push(child.src); };
  `);
  ctx.fetch = async (path, opts={}) => {
    const body = JSON.parse(opts.body || '{}'); calls.push({path, method: opts.method || 'GET', body});
    let data = responses[path] || {ok: true}, status = 200;
    if (path === '/api/configs') data = {...config(app.locked), ...(app.locked ? {} : app.options)};
    if (path === '/api/vault/capture') data = {ok:true, path:'收件箱/测试.md'};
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
const sampleUrl = 'https://docs.example/计划(x)?a=1&b=2#段落', title = '有 [括号] 的原始标题'.repeat(7);
const entry = hub + '/?' + new URLSearchParams({url:sampleUrl, title});
const writes = app => app.calls.filter(c => c.method !== 'GET' || c.path.startsWith('/api/link_title?'));
const vault = {url:'https://vault.example', inbox:'收件箱'};
async function shareActions() {
  // 无分组不能收藏，但有写入服务就能预览；嵌入笔记网页本身不是写入服务。
  for (const groups of [[], responses['/api/configs'].link_groups]) {
    for (const hasChat of [false,true]) for (const hasVault of [false,true]) {
      const {app,run} = boot(entry, new Map(), false,
        {link_groups:groups, chat:hasChat?{url:halo}:null, vault:hasVault?vault:null});
      await tick();
      const offered = !!(groups.length || hasChat || hasVault);
      assert.equal(run("el('linkModal').classList.contains('show')"), offered);
      if (!offered) continue;
      assert.equal(run("el('shareAsk').hidden"), !hasChat);
      assert.equal(run("el('shareNote').hidden"), !hasVault);
      assert.equal(run("el('linkSave').hidden"), !groups.length);
      assert.equal(run("el('lk_url').value"), sampleUrl);
      assert.equal(run("el('lk_name').value"), title.slice(0,60));
      if (!groups.length) assert.equal(run("el('sharePreview').textContent"), title+'\n'+sampleUrl);
      assert.deepEqual(writes(app),[]);
      if (hasChat || hasVault) {
        run("fire(" + JSON.stringify(hasVault?'shareNote':'shareAsk') + ",'click')");
        assert.equal(run("el('askModal').classList.contains('show')"),true);
        assert.ok(run("el('askText').value").includes(title+'\n'+sampleUrl));
        assert.equal(run("el('askSend').hidden"),hasVault);
        assert.equal(run("el('askVault').hidden"),!hasVault);
        run("fire('askCancel','click')");
      } else run("fire('linkCancel','click')");
      await run('loadConfigs()');
      assert.equal(run("el('askModal').classList.contains('show') || el('linkModal').classList.contains('show')"),false);
      assert.deepEqual(writes(app),[]);
    }
  }
  // 分享地址没有标题，也不查标题；解锁前、选择之前、进入编辑框之后都没有发给对面。
  const noTitle = boot(hub+'/?url='+encodeURIComponent(sampleUrl), new Map(), false, {vault});
  await tick(); assert.deepEqual(writes(noTitle.app),[]);
  const store = new Map(), locked = boot(entry,store,true); await tick();
  assert.equal(locked.run("el('askModal').classList.contains('show') || el('linkModal').classList.contains('show')"),false);
  const next = boot(locked.run('location.href'), store, true, {link_groups:[],vault});
  await tick(); next.app.locked=false; await next.run('loadConfigs()'); assert.equal(store.size,0);
  next.run("fire('shareAsk','click')"); assert.deepEqual(writes(next.app),[]);
  next.app.locked=true; await next.run('loadConfigs()');
  assert.equal(next.run("el('askModal').classList.contains('show')"),false);
  next.run("fire('askForm','submit')"); await tick();
  assert.equal(writes(next.app).filter(c=>c.body.prompt || c.path==='/api/vault/capture').length,0);
  // 真正提交时只走选中的接口。笔记即使按 Ctrl+Enter 也不能签聊天票据。
  for (const choice of ['chat','vault','bookmark']) {
    const {run,app} = boot(entry,new Map(),false,{vault});
    await tick(); assert.deepEqual(writes(app),[]);
    if (choice === 'bookmark') {
      run("el('lk_group').value = 'daily'; fire('linkSave','click')"); await tick();
      assert.equal(writes(app).length,1);
      assert.equal(writes(app)[0].path,'/api/link_groups/daily/links');
      assert.equal(writes(app)[0].body.url,sampleUrl);
      continue;
    }
    run("fire(" + JSON.stringify(choice==='chat'?'shareAsk':'shareNote') + ",'click')");
    assert.deepEqual(writes(app),[]);
    const text = '我改过的正文：\n'+sampleUrl;
    run("el('askText').value = "+JSON.stringify(text));
    if (choice === 'chat') run("fire('askForm','submit')");
    else run("fire('askText','keydown',{ctrlKey:true,key:'Enter'})");
    await tick();
    const calls = writes(app);
    assert.equal(calls.length,1);
    assert.equal(calls[0].path,choice==='chat'?'/api/chat/ticket':'/api/vault/capture');
    assert.deepEqual(calls[0].body,choice==='chat'?{prompt:text}:{text,source:'link'});
  }
}
async function markdown() {
  const links = [
    {id:'p',name:'置顶 [第1项]\n*内文*',url:'https://a.example/x(y)?a=1&b=2',pinned:true,tags:['内部标签'],desc:'查询词 甲'},
    {id:'e',name:'第二项',url:'https://b.example/z',check:{status:'error'},desc:'查询词 乙'},
    {id:'f',name:'第三项',url:'https://c.example/',desc:'备注',check:{status:'error'}},
    {id:'c',name:'不复制带凭据的地址',url:'https://person:pass@c.example/'},
    {id:'n',name:'没有网址',url:''},
  ];
  const groups=[{id:'docs',name:'分组',links}, {id:'other',name:'其他',links:[{id:'x',name:'别组',url:'https://other.example/'}]}];
  const {run,app}=boot(hub+'/#links/docs',new Map(),false,{link_groups:groups});
  await tick();
  const lines=['- [置顶 \\[第1项\\] \\*内文\\*](https://a.example/x\\(y\\)?a=1&amp;b=2)','- [第二项](https://b.example/z)','- [第三项](https://c.example/)'];
  app.clip=''; app.messages=[];
  run("window.isSecureContext = true; navigator.clipboard = {writeText: async t => { APP.clip=t; }}; toast = (msg,tone) => APP.messages.push([msg,tone])");
  const callsBefore=app.calls.length;
  await run("fire('copyGroupMarkdown','click')"); assert.equal(app.clip,lines.join('\n'));
  assert.equal(app.messages.at(-1)[0],'已复制 3 条网址（Markdown）');
  run("el('bmSearch').value='查询词'; fire('bmSearch','input')");
  assert.equal(run("el('copyGroupMarkdown').textContent"), '复制筛选结果为 Markdown');
  run("fire('libMore','click',{target:{closest:()=>({dataset:{libMore:'copyGroupMarkdown'}})}})"); await tick();
  assert.equal(app.clip,lines.slice(0,2).join('\n'));
  run("linkAlertFilter='error'; renderLinks()"); await run("fire('copyGroupMarkdown','click')"); assert.equal(app.clip,lines[1]);
  run("el('bmSearch').value='无匹配'; fire('bmSearch','input')");
  assert.equal(run("el('copyGroupMarkdown').disabled && el('copyGroupMarkdownMore').disabled"),true);
  await run("fire('copyGroupMarkdown','click')"); assert.equal(app.clip,lines[1]);
  run("LIB.page='other'; el('bmSearch').value=''; renderLinks()");
  await run("fire('copyGroupMarkdown','click')"); assert.equal(app.clip,'- [别组](https://other.example/)');
  run("navigator.clipboard.writeText=async()=>{throw Error('unavailable')}");
  await run("fire('copyGroupMarkdown','click')"); assert.match(app.messages.at(-1)[0], /复制失败/);
  assert.equal(app.calls.length,callsBefore,'复制不写配置、不拉接口或调用模型');
}
(async () => {
  if (scenario === 'share') await shareActions();
  else if (scenario === 'markdown') await markdown();
  else { await chat(); await handoff('note'); await handoff('share'); }
  console.log('entry handoffs passed');
})().catch(e => {console.error(e); process.exitCode=1});
