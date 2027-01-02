/* Bookmark Hub 的 Service Worker：只缓存应用外壳，绝不缓存接口数据。
 *
 * 为什么接口一律不缓存：/api/* 的响应里有收藏、签到配置与运行状态，属于账号
 * 主人的私有数据。把它们留在 CacheStorage 里，等于在磁盘上多留一份不受管理
 * 密码保护的副本——换个人打开同一台设备的浏览器就能读到。
 *
 * 外壳（/ 与 /static/*）走 stale-while-revalidate：先用缓存秒开，后台再更新，
 * 下一次访问就是新版本。CACHE_VERSION 改了会清掉所有旧缓存。
 *
 * 内置壁纸（/static/wallpapers/*）例外，走 cache-first：起始页每开一个标签页都要用它，
 * 文件几乎不变，没必要每次都回源校验；重画了壁纸就把 CACHE_VERSION +1。壁纸不预热，
 * 用到哪张缓存哪张。上传的自定义壁纸在 /api/wallpaper，和其它接口一样不经过这里，
 * 由带内容哈希的地址 + HTTP 长缓存负责。
 */
// v69：⌘K 面板（侧栏搜索按钮）和首页搜索同一套：网页搜索 / AI / 笔记 / 打开网址；切分组页有转场；去掉舱窗导轨与扫描线。
// v68：内置壁纸地址带 ?v=<WALL_ASSET_VER>（星核重画后有设备一直拿着 HTTP 缓存里的旧图）；SW 先认壁纸再处理带查询串的请求。
// v17：外壳新增「AI 聊天」标签页（HaloWebUI 的 iframe），响应头里多了 frame-src、frame-ancestors 回到 'none'。
// 缓存里的旧外壳带着旧的 CSP 头，不换版本号的话，框会被旧头挡住。
// v18：外壳新增「发送到 AI 聊天 / 存入笔记」的编辑框与笔记搜索。外壳走的是
// stale-while-revalidate，不换号也会在下一次访问更新；换掉只是让部署后第一次打开就是新的。
// v19：「AI 聊天」的框声明 color-scheme: light dark，HaloWebUI 的深浅色改为跟随浏览器（不再被壁纸带成深色）。
// v20：外壳新增「笔记」标签页（WebObsidian 的 iframe），响应头的 frame-src / connect-src 多了笔记的源。
// v23：设置页改成设置行、状态图标换成线条图标；外壳走 stale-while-revalidate，换号只是让部署后第一次打开就是新的。
// v24：界面换成 v4 设计系统（中性色 + 靛蓝强调色、倒 L 画布、壁纸里的浮动玻璃侧栏、轻页头）。
// v25：「纸与墨」配色（黑白界面 + 信号蓝、暖中性色）、网址面板化、手机浮动底栏。
// v26：图标（favicon / PWA / 主屏）换成墨色方块 + 纸色书签，和侧栏品牌标一致。
// v27：设置页分节（左标题右内容）、弹窗操作条贴底、按压 / 弹出动效。
// v28：首页工具条收进一条胶囊、搜索下拉选中行改中性色。
// v29：键盘选中行的回车提示、标题 / 说明文字的换行均衡。
// v30：分组 / 看板页头左侧的分组图标块。
// v31：签到中心分段标签与列表视图、命令面板命令、拖链接收藏、运行记录与设置页整理（0925 体验打磨）。
// v32：「AI 聊天」标签上的回复状态点（正在回复 / 有回复还没看）与标签页标题前缀。
// v33：上传图标独立缓存、加载 / 断网状态、看板提醒与列表视图、锁定时的首页（0926 体验评估）。
// v34：部署后第一次打开时提示「有新版本 · 刷新」、待办列表淡出提示、看板显示自动刷新节奏。
// v35：起始页设置按当前浏览器给步骤、手机看板列表一站一行、列表 / 首页小组件也能「不再提醒…」。
// v36：取数失败可「先不管 7 天」。
// v37：看板金额走势与日均用量、空站点的「添加字段」、刷新进度。
// v38：搜到的笔记、刚存进收件箱的那篇、AI 聊天回复里点到的笔记，都在「笔记」标签页里打开。
// v52：Halo 墨色——配色换成 HaloWebUI 同一套墨色 + 离子蓝，时钟 / 标题用自托管的 Mona Sans。
// v53：光环只给 AI——「用 AI 回答」这一行、AI 聊天标签正在回复、正在打开 HaloWebUI。
// v54：AI 聊天 / 笔记在壁纸上浮成玻璃面板；开着壁纸时框跟着深色（眼睛看到的场景）。
// v62：科幻特效——深空星场、霓虹搜索框、全息时钟、HUD 卡角、切页跃迁、开场（最多每 6 小时一次）。
// v63：蓝紫等离子星核壁纸、轨道动画、流星、HUD 舱窗与全息时钟环；更新缓存中的旧壁纸。
// v64：星核重画（多普勒吸积盘、引力透镜光弧、喷流、行星弧光、镜头光斑）；吸积盘粒子流 / 冲击波 / 电弧 / 遥测读数、
// 色差跃迁、HUD 扫描线与时钟彗星。壁纸重画了，换号让 cache-first 的旧星核失效。
// v65：首页分组全部展开后刷新不再被同步的旧折叠列表盖回去（全部展开写 none）。
// v66：选了星核壁纸时「AI 聊天」框给深色、「笔记」框给 neural（WebObsidian 黑金主题）。
// v76：科幻层 III「电影镜头」——胶片暗角与颗粒、切页 / 开场 / 回到页面的遮幅切镜与镜头光束、滚动推镜与图标浮现、电脑搜索聚焦遮幅。
// （v74 / v75 已回退，换号跳过它们，客户端里残留的旧缓存一并作废。）
// v77：手机收藏首页滚动防抖——壁纸 / 星场 / 胶片这几层固定背景高度锁 100lvh（地址栏伸缩不再缩放壁纸、不重建画布），
// 手机不再画跟随时钟的画布星核，滚动推镜与分组浮现只在电脑上。
// v84：折叠屏内屏 / 平板上光圈接力照亮时不再整屏每帧重画暗幕（孔一次开好、暗幕淡出），辉光不用滤色叠加。
// v87：聊天框的入口带版本参数，绕过引用旧版 HaloWebUI 哈希脚本的缓存 HTML。
// v88：光圈接力落到监控站的星核上（监控框回答 beacon），回首页也从星核起飞。
// v89：侧栏只留一级入口，收藏库分组挪进页面顶上的分段条；搜索框输入法组字时的回车交给输入法（不再偶发 te → tete）。
// v90：首页图标「···」菜单不再被搜索框 / 提醒条 / 相邻分组压住；接口字段的取值路径支持四则运算算式。
// v91：手机 / 折叠屏的 Chrome 地址栏露着时，聊天 / 笔记 / 监控框、全屏搜索不再比屏幕高一截（100vh → dvh / svh）。
// v92：监控页顶上加 home-vps 线路卡（策略、新连接走哪条、旧连接为什么还在别的线路上；只显示不切换）。
// v93：线路卡改成星核风 HUD 玻璃卡（小星核弧段 = 各地区状态、发光胶囊、明细面板带连接分段条）。
// v98：看板告警、签到待处理和分享/首页入口同步更新外壳。
// v99：笔记目标不存在保留原框；只有会话失效等情况才重新登录。
// v100：起始页提醒条提示今天没签上的账号；单个签到改为后台跑；配置恢复也能恢复待办 / 首页组件 / 放假安排。
// v101：外壳新增「网关」标签页（自研 LLM 网关管理页的 iframe），响应头的 frame-src / connect-src 多了网关的源；
// 手机底栏把网关收进「更多」。旧外壳缓存带着旧 CSP，不换号新框会被挡。
// v102：光圈接力的落点只采信框里看得见的光圈（圆心在框内、在视口内），否则落到舞台中央；网关页也回答 beacon。
// v107：进笔记的光圈落在星图的星核上（笔记框也回答 beacon）；框 ⇄ 框热切换的光环也从目的框的光圈上扩开；换页后舞台入场直接到位，落点不再偶尔偏十几像素。
// v108：浅色主题与白昼星核对齐 Starcore Light v1（靛蓝主操作与 2px 焦点、紧凑页首与醒目搜索、全站卡片 / 表单 / 状态标签图标 / 运行记录空态统一）。
// v111：外壳新增「改界面」（点选元素提需求，脚本 design-pick.js）。
// v115：home-vps 线路卡防请求卡死（8 秒超时）、拉取期间显示「正在同步…」且支持点击时间手动刷新。
// v116：home-vps 线路卡新增外链按钮，可点击新标签页打开 Zashboard 监控页。
// v118：首页组件新增「官方额度」（复用 HaloWebUI 通道，点击手动刷新，不自动请求）。
// v119：官方额度按本地时钟更新倒计时，保留不足 1% 的余量。
// v120：浅色星核升级为 Starcore Light v2（瓷白 + 蓝宝石 + 香槟金细线）：时钟换成白瓷表盘，白昼底图重画（壁纸资源版本 4）。
// v121：Starcore Light v3：时钟换成蓝宝石盘面，分组图标收成墨灰，告警不再铺色，下一个节日改深蓝卡。
// v122：Starcore Light v4：分组页 / 看板 / 签到中心 / 设置的页头换成蓝宝石条，输入框聚焦改内描边加柔光，看板告警卡改短色标。
// v123：手机上的线路卡收成一行标题，Zashboard 只留箭头，给监控页让出高度。
// v124：部署后开着的页面空闲时自己换新版（版本写在页面里，换之前清掉这里的旧外壳）。
// v125：替「AI 聊天」里的 HaloWebUI 打开置顶小窗（浏览器只许最外层的网页开）。
// v126：收藏库扩展（library.js）：稍后看、阅读、多选整理、回收站、标签、体检、在线监测、订阅、搜索直达、归类规则、书签文件。
// v127：戒烟卡片换成会长大的星球（smoke-planet.js + smoke-catalog.js）：愿望火箭、烟头陨石、记根数、图鉴、开始日倒数。
// v128：戒烟星球二期（smoke-game.js）：前 72 小时按小时到站、等级和盒子、成就、三件小事、装扮、能敲的陨石；去掉记根数，目标一根不抽，约好的开始日零点自动计时。
// v129：数字城市
// v130：数字城市视觉与交互重制（三时段天际线、8 座专属地标、近 7 天活跃度与城市档案）
// v131：数字城市双行建筑卡片、日月中置构图与折叠屏双列对齐精修
// v132：数字城市全景海湾科幻底图、全息地标柱与霓虹玻璃态仪表盘重制
// v133：数字城市重做成能玩的等距小岛（city-rules.js / city-room.js / city-merge.js）：楼高仍按真实完成数，新增收金币、布置、填海、居民心愿、今日三件事和「开荒」。
// v134：官方额度卡片升级为燃料舱风格（与 HaloWebUI 燃料舱一致，含立绘、玻璃油箱与补给船航线）。
// v135：首页与组件取消居中限制，改用全宽响应式比例布局与卡片容器查询（燃料舱 / 日历 / 数字城市自适应多列）。
// v136：统一折叠屏 / 小平板书签与网址卡片网格按可用宽度排布，消除深浅色 600–760px 列数差异。
// v137：首页改成上下结构——图标与时钟同一条中轴，组件在下面整行铺成看板（收起的一条、展开的自动拼版），燃料舱按宽度换排法。
// v138：数字城市并入 HaloWebUI 的星港建设，这里只留卡片预览和直达入口（进城 / 开荒 / 去收星币），去掉城市小屋与写存档接口。
// v139：星核 / 表盘底座从固定的星场画布挪进首页，和时钟一起滚，滚动时不再一个先走一个后追；矮窗口的浅色首页不画没有盘面的半个底座。
// v140：数字城市卡片照 HaloWebUI 的星港重画（甲板 + 桥 + 城区同一张图、同一套天色和按钮），电脑上伙伴会散步。
// v141：数字城市卡片上点哪栋楼就进哪栋；收星币的按钮写着攒了多少，攒满 12 小时会说。
// v142：数字城市在首页就能收星币；进城、开荒、点楼在首页上开窗口，不切到「AI 聊天」。
const CACHE_VERSION = 'bh-shell-v142';
const SHELL = [
  '/',
  '/static/app-v3.css',
  '/static/halo-motion.js',
  '/static/library.js',
  '/static/smoke-catalog.js',
  '/static/city.js',
  '/static/smoke-game.js',
  '/static/smoke-planet.js',
  '/static/design-pick.js',
  '/static/fonts/Mona-Sans.woff2',
  '/static/manifest.webmanifest',
  '/static/icon-192.png',
  '/static/icon-512.png',
];

self.addEventListener('install', (event) => {
  // 预热失败（比如某个文件 404）不该让整个 SW 装不上，逐个忽略错误。
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => Promise.all(SHELL.map((url) => cache.add(url).catch(() => null))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// 既没缓存又断网时必须回一个真正的 Response：respondWith(undefined) 会抛
// TypeError，控制台里看到的是一个和「断网」无关的报错，徒增排查成本。
function offlineResponse() {
  return new Response('离线：该资源尚未缓存。', {
    status: 503,
    statusText: 'Offline',
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
}

function isShellRequest(url) {
  return url.pathname === '/' || url.pathname.startsWith('/static/');
}

function isWallpaperRequest(url) {
  return url.pathname.startsWith('/static/wallpapers/');
}

// 外壳先给缓存、后台再更新，所以部署后的第一次打开看到的仍是旧界面。导航请求取回的外壳和缓存里的
// ETag 不一样（部署过），就告诉发起这次导航的页面，由它挑空闲的时候换上。只比 ETag，不比正文。
function etagOf(response) {
  return String((response && response.headers.get('ETag')) || '').replace(/^W\//, '');
}
function notifyShellUpdated(event) {
  const id = event.resultingClientId || event.clientId;
  if (!id) return Promise.resolve();
  return self.clients.get(id).then((client) => { if (client) client.postMessage({ type: 'bh-shell-updated' }); });
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  // 跨域、接口、图标代理一律交给网络，SW 不插手也不留痕。
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;
  if (!isShellRequest(url)) return;

  // 带查询串的导航（分享目标 / 书签小工具带 ?url=…）：每次都是不同的 URL，
  // 写进缓存就等于分享一次多一条，缓存会无限长。这里只读不写，
  // 离线时回退到已缓存的外壳。
  // 内置壁纸带 ?v=<版本>：按完整地址（含版本号）cache-first，要排在下面「带查询串只走网络」之前。
  if (isWallpaperRequest(url)) {
    event.respondWith(
      caches.open(CACHE_VERSION).then((cache) => cache.match(request).then((cached) => cached
        || fetch(request).then((response) => {
          if (response && response.ok && response.type === 'basic') cache.put(request, response.clone());
          return response;
        }).catch(() => offlineResponse())))
    );
    return;
  }

  if (url.search) {
    event.respondWith(fetch(request).catch(() => caches.match('/').then((r) => r || offlineResponse())));
    return;
  }

  // 有缓存先给缓存（秒开），同时后台刷新；没缓存就等网络。后台那一趟（写缓存、发通知）要让 SW 活到它做完。
  let finish = () => {};
  event.waitUntil(new Promise((resolve) => { finish = resolve; }));
  event.respondWith(
    caches.open(CACHE_VERSION).then((cache) => cache.match(request).then((cached) => {
      const network = fetch(request).then((response) => {
        if (response && response.ok && response.type === 'basic') {
          const changed = !!cached && request.mode === 'navigate' && !!etagOf(cached) && !!etagOf(response) && etagOf(cached) !== etagOf(response);
          Promise.all([cache.put(request, response.clone()), changed ? notifyShellUpdated(event) : null]).then(finish, finish);
        } else {
          finish();
        }
        return response;
      }).catch(() => { finish(); return cached || offlineResponse(); });
      return cached || network;
    })).catch((err) => { finish(); throw err; })
  );
});
