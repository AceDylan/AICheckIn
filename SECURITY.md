# 安全说明与凭据处置

本服务把第三方平台的登录凭据（签到用的 `access_token`、收藏站点接口的
`Authorization` / `Cookie` 请求头）保存在 `data/config.json` 里，并把一个
可公网访问的页面挂在前面。因此「谁能读到什么」需要明确约定。

---

## 1. 必须立刻处理：曾经明文入库的管理密码

`docker-compose.yml` 自 **first commit** 起就把 `GYQD_ADMIN_PASSWORD` 的值
硬编码在文件里，而本仓库在 GitHub 上是 **public**。也就是说：

- 该密码对任何人可见，且**存在于 git 历史中**——从当前文件删掉并不会让历史里的那份消失；
- 知道密码的人可以解锁管理面板，进而读取全部真实 token 与接口请求头。

### 处置步骤（按顺序）

1. **换一个新的管理密码**（旧的一律视为已泄漏）：

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(24))"
   ```

2. **写进 `.env`，不要再写回 `docker-compose.yml`**：

   ```bash
   cd /root/AICheckIn
   cp .env.example .env
   chmod 600 .env
   vi .env            # 填入 GYQD_ADMIN_PASSWORD=<上一步生成的值>
   ```

   `.env` 已在 `.gitignore` 内；`docker-compose.yml` 现在用
   `${GYQD_ADMIN_PASSWORD:?...}` 引用它，没设置时 compose 会直接报错退出，
   不会出现「以为设了、其实全开放」。

3. **轮换所有已存的第三方凭据**。页面此前对未解锁访问者也下发过收藏站点的
   完整接口配置，必须假设它们已经泄漏：

   - 每组签到配置的 `access_token`：去对应平台重新签发，在「配置管理」里逐条更新；
   - 每个收藏站点字段里的 `Authorization` / `Cookie`：在对应站点退出登录 / 重置 API Key，
     再重新用「Copy as cURL」粘贴一份新的；
   - `proxy_url` 若形如 `http://user:pass@host`，一并换掉代理口令。

4. **让已签发的会话 Cookie 全部失效**。会话签名密钥 = 持久随机串 + 当前管理密码，
   所以第 1 步改密码后旧 Cookie 自动失效，无需额外操作。
   若还想连持久随机串一起换：删除 `data/.session_secret` 后重启容器
   （代价：所有浏览器需要重新解锁一次）。

5. **（可选，需你自己决定）清理 git 历史**。彻底移除历史里的那份明文需要改写历史
   （`git filter-repo` / BFG）并强制推送，会让所有已有 clone 与 fork 失效。
   鉴于密码已经轮换，这一步属于「清理痕迹」而非「止血」，优先级低于上面 4 步。
   本次改动**没有**执行任何历史改写或强制推送。

---

## 2. 当前的权限模型

设置了 `GYQD_ADMIN_PASSWORD` 后：

| 能力 | 未解锁访客 | 已解锁（管理） |
|---|---|---|
| 打开首页、看收藏库网址分组 | ✅ | ✅ |
| 看收藏站点的名称 / 网址 / 字段展示值（余额、到期时间…） | ✅ | ✅ |
| 看签到配置的名称 / base_url / user_id / token 掩码 | ✅ | ✅ |
| 收藏字段的 curl / 请求头 / 接口 URL / JSON 路径 | ❌ | ✅（`/api/bookmarks/<i>/secret`） |
| 签到 token 原文 | ❌ | ✅（`/api/configs/<i>/secret`） |
| 代理地址原文 | ❌（只回「是否已配置」） | ✅ |
| 执行签到 / 单站签到 / 测试连接（`/api/checkin`、`/api/checkin/<i>`、`/api/test/<i>`） | ❌ | ✅ |
| 运行历史（`/api/history`） | ❌ | ✅ |
| 增删改配置 / 收藏 / 分组、定时设置 | ❌ | ✅ |
| 取数失败「先不管」几天 / 恢复提醒（`/api/bookmarks/<i>/fields/<id>/snooze`） | ❌ | ✅ |
| 导出 / 导入整份配置（`/api/configs/export`、`/api/configs/import`） | ❌ | ✅ |
| 部署自检（`/api/diagnostics`） | ❌ | ✅ |
| 死链检查（`/api/link_groups/<id>/check`） | ❌ | ✅ |
| 查看 / 恢复配置备份（`/api/backups`、`/api/configs/restore`） | ❌ | ✅ |
| 网址的上传图标（`/api/link_icon/<分组>/<网址>`） | ✅（私密模式未解锁时 403） | ✅ |
| 加载壁纸（全部页面共用；内置 `/static/wallpapers/*`、自定义 `GET /api/wallpaper`） | ✅（私密模式未解锁时自定义壁纸不可见，回落到内置） | ✅ |
| 上传 / 移除自定义壁纸（`PUT` / `DELETE /api/wallpaper`） | ❌ | ✅ |
| 首页待办、戒烟打卡、天气城市（及已下架的倒数日 / 便签）的读写（`/api/todos*`、`/api/deck*`） | ❌（`/api/configs` 里也不下发） | ✅ |
| 稍后看、存下的正文、回收站、备注与备用地址、归类规则、搜索直达、订阅、在线监测、全库体检、书签文件导入导出、批量整理（`/api/later*`、`/api/pages*`、`/api/trash*`、`/api/links/*`、`/api/tags/rename`、`/api/library/*`、`/api/watch`、`/api/feeds*`） | ❌（`/api/configs` 里只回 `library: {locked: true}`，条数也不给） | ✅ |
| 数字城市收星币、取最新预览（`POST /api/city/collect`、`/api/city/refresh`：本站用免登录票据换来的 HaloWebUI 会话去办，令牌不下发给浏览器，只回收了多少和预览用的摆放） | ❌（`/api/configs` 里也不下发） | ✅ |
| 首页日历、到期提醒（浏览器里现算，只用上面已经公开的字段；已同步的放假安排随 `/api/configs` 下发） | ✅ | ✅ |
| 同步放假安排：去中国政府网检查 / 确认保存（`/api/holidays/check`、`/api/holidays/apply`） | ❌ | ✅ |
| 监控页的 home-vps 线路卡：读最新快照（`GET /api/route-status`） | ❌ | ✅ |

**未设置 `GYQD_ADMIN_PASSWORD` 时上表整列放开**——这是给本地 / 内网部署留的口子，
公网部署务必设置。

### 私密模式（默认开启）

「未解锁访客」那一列本来还能看到收藏库的网址清单——首页曾经是设计给人直接打开的导航页。
现在**设了管理密码就默认私密**：收藏、看板、AI 聊天的入口统统登录后才出现，接口同样不给数据。

- 未解锁时 **所有** 接口都回 403，`/api/configs` 只回一个不含任何数据的空壳（`locked: true`，`chat: null`），
  页面据此只渲染时钟、搜索框和一张「收藏已锁定」卡片（点它去系统设置的解锁面板）——起始页被锁上时网页搜索照常能用，
  但分组导航、全局搜索、签到、聊天的入口都收起，地址栏手敲别的收藏页 / 签到页也只回到这张卡片；设置页里定时签到、
  自动刷新、代理、部署自检、配置恢复这几节也收起（空壳里的数值只是占位，不显示出来误导人）；
- 仍然开放的只有应用外壳（`/`、`/static/*`、`/sw.js`）、`/api/health`
  （容器 HEALTHCHECK 在调，堵掉会让容器被反复重启）与 `/api/auth`、`/api/logout`；
  另有 `/vault/open`（「笔记」框的第一页）、`/monitor/open`、`/gateway/open`（「监控」「网关」框的第一页，规则相同），它自己把关：未解锁只回一张「请先解锁」的说明页，不签票；
  路由器上报线路快照的 `POST /api/route-status` 也不看会话：只认 `HUB_ROUTE_REPORT_SECRET` 的 Bearer 密钥，白名单收字段、最大 32 KB，写的只是一份状态快照；
- 确实要把首页当公开导航页给路人看的，显式设 `HUB_PUBLIC_LIBRARY=1`。旧开关 `GYQD_PRIVATE=1` 仍然强制私密
  （压过 `HUB_PUBLIC_LIBRARY`）；`GYQD_PRIVATE=0` 不再有任何作用——部署里的 `.env` 多半原样留着这一行，
  继续认它就等于「默认公开」；
- 没设管理密码时私密模式不生效（无从校验），启动日志与部署自检都会明确告警。

### 「AI 聊天」标签页：嵌入自己的 HaloWebUI（可选）

方向：**本站是外层页面，HaloWebUI 在 iframe 里**。反过来（HaloWebUI 嵌本站）的那一版已整体撤掉，
本站自己不再被任何页面嵌入。

**1. iframe 的口子 `HUB_CHAT_URL`**

- 页面 CSP 的 `frame-src` 只为这一个源开口（`default-src 'self'` 下外站一律嵌不进来）；不配就没有这个标签页。
- **只接受完整的源**：`*`、`https://*.example.com`、带路径的地址、裸域名都会被丢弃并在启动日志里点名。
  `http://` 只放行 `localhost` / `127.0.0.1`（本机调试）。
- 地址只随 `/api/configs` 发给已解锁的人；未解锁连「有没有 AI 聊天、它在哪」都不说。
- iframe 带 `sandbox`（不给 `allow-top-navigation`：框里的页面无论如何不能把外层的本站整个带走）与
  `referrerpolicy="no-referrer"`。页面脚本只把指向 `HUB_CHAT_URL` 的地址放进框里，别的一概不放。
- HaloWebUI 那边要在自己的 `frame-ancestors` 里写上本站（它的 HUB_URL），否则浏览器拒绝渲染——页面会提示。

**2. 免登录 `HUB_TRUSTED_EMBED_ADMIN_SECRET`**

让「本站管理员已解锁」等于「HaloWebUI 已登录」。方向单向：本站 → HaloWebUI。两个站不同主机，Cookie 互相读不到，
靠一张签名票据过桥。

- 密钥流转：管理员部署时现场生成一个随机值（`python3 -c "import secrets; print(secrets.token_hex(32))"`），
  分别写进**两台机器各自的 `.env`**（本站与 HaloWebUI 用同名变量）。它**绝不入库**，不下发给浏览器，
  不出现在任何 URL、日志或接口响应里；少于 32 个字符会被忽略（视同未配置）。
- 票据：已解锁的管理员打开标签页时，页面 `POST /api/chat/ticket`，本站签一张
  `v2.<用途>.<过期时间戳>.<nonce>.<签发方源>.<接收方源>.<HMAC-SHA256>`（两个源 base64url；密钥经
  `sha256("hub-chat-admin|" + 共享密钥)` 派生，与已撤掉的反方向用不同前缀，旧票据在哪边都不认）。
  iframe 指向 `<HUB_CHAT_URL>/auth#hub_ticket=…`——票据放在 `#` 后面，不进反代日志，也不进 Referer。
  HaloWebUI 依次验签名、用途、有效期（本站签 60 秒，它最长认 120 秒）、签发方 = 它配置的 HUB_URL、
  接收方 = 浏览器填的 `Origin`、nonce 未用过，全部通过才签发它自己的（较短的）会话。每次打开都是新票。
- **绝不签票的情况**（标签页照样能打开，只是要在框里自己登录，页面顶部说明原因）：
  没设管理密码（人人都是「管理员」）；管理密码短于 12 位；**管理密码曾以明文出现在本仓库的公开历史里**
  （代码里只存它的 SHA-256 用来比对，明文早就在历史里，这里不增加任何信息）——那个密码等于人尽皆知，
  换掉之前它只配打开本站，不配替 HaloWebUI 开门；换掉 `GYQD_ADMIN_PASSWORD` 后自动恢复免登录。
- 启动握手：本站后台向 HaloWebUI `POST /api/v1/hub/handshake` 送一张 `probe` 用途的票据，只问「你认不认我们的票」
  并拿回它的白名单，用来把「密钥不一致 / 对面没配 / 白名单没写本站」说成人话；换不到任何凭据，从不阻塞启动。
  明确失败时不再签票（签了也是白送对面一次「验签失败」的计数）；连不上（`unreachable`）照签——管理员的浏览器是自己直连的。
- `HUB_PUBLIC_ORIGIN`：本站对外的源，写进票据的「签发方」。通常不用配（取浏览器请求里的 `Origin`，页面脚本改不了）；
  反代改写了 Host / 协议、取出来不对时才需要。配了它，启动时就能握手；没配就等第一个管理员打开标签页时再握。
- **持有这个密钥 + 本站管理密码的人就是 HaloWebUI 的管理员**。它的保管等级与 `GYQD_ADMIN_PASSWORD` 相同；
  怀疑泄露就两边同时换掉。

**3. 带着问题跳过去时指定模型 `HUB_CHAT_MODEL`**

- 只有「发送到 AI 聊天」生成的那条地址会多一个 `models=<模型>`（默认 `gpt-chat`）。不带问题地打开标签页
  不加这个参数，所以 HaloWebUI 的默认模型、新建对话、它自己的任何入口都不受影响。
- 值是整体百分号编码的，拆不散地址；进地址前先去掉空白与控制字符（对面的 `safeRedirectPath()`
  见到任何原样的控制字符会把整条 redirect 丢掉）。它不是凭据，进日志也无所谓。
- 地址有两条硬上限：整条 6000 字符，以及 `redirect` 解码后那一段 2048 字符（对面的
  `MAX_REDIRECT_LENGTH`，**超了是整条丢掉跳回首页，不是截断**）。模型名占掉的字符从问题的预算里扣。

### 「笔记」标签页：嵌入自己的 WebObsidian（可选）

与「AI 聊天」同一个方向（**本站是外层页面，WebObsidian 在 iframe 里**）、同一种票据，但票据的走法更严：
**不经过页面脚本，也不进任何 URL**。配了 `HUB_VAULT_URL` + `HUB_VAULT_EMBED_SECRET` 才有这个标签页。

- **密钥 `HUB_VAULT_EMBED_SECRET`**：部署时现场生成（`python3 -c "import secrets; print(secrets.token_hex(32))"`），
  本站写这个变量，WebObsidian 写 `WEBOBSIDIAN_HUB_EMBED_SECRET`，**两边同一个值、只进各自的 `.env`**，绝不入库、
  不下发浏览器、不出现在任何 URL / 日志 / 接口响应里；少于 32 个字符视同未配置。它与 HaloWebUI 那把
  （`HUB_TRUSTED_EMBED_ADMIN_SECRET`）**不是同一把**，派生前缀也不同（`sha256("hub-vault-admin|" + 密钥)`）：
  哪边泄露都不连累另一边，一边的票据在另一边验不过。
- **票据怎么走**：框先打开本站自己的 `GET /vault/open`。已解锁、且管理密码与密钥都合格时，后端签一张
  `v2.vault.<过期>.<nonce>.<本站源>.<WebObsidian 源>.<HMAC-SHA256>`（60 秒、一次性），渲染一个自动提交的表单，
  把它放在**隐藏字段**里 `POST` 给 `<HUB_VAULT_URL>/auth/hub/sso`。WebObsidian 依次验：请求的 `Origin` 是本站
  （只有本站的页面能提交这张表单——`Origin` 由浏览器填，页面改不了）、签名、用途、有效期（≤ 120 秒）、
  签发方 = 它配置的 `WEBOBSIDIAN_HUB_URL`、接收方 = 它自己、nonce 没用过，全部通过才给它**自己的** httpOnly、
  `SameSite=Lax` 会话 Cookie（默认 12 小时，`WEBOBSIDIAN_HUB_SESSION_TTL`），再 303 跳到 `?to=` 指的站内页面
  （两边都只许站内路径，不是开放重定向）。本站的会话 Cookie 从不离开本站。
- **`/vault/open` 自己的响应头**：`Cache-Control: no-store`；`Referrer-Policy: strict-origin`（全站的 `no-referrer`
  会让浏览器把跨源表单 POST 的 `Origin` 写成 `null`，对面就认不出本站；`strict-origin` 只多带出本站的源，不带路径）；
  `X-Frame-Options: SAMEORIGIN` +
  `frame-ancestors 'self'`（只能待在本站自己的框里，全站其余响应仍是 `DENY` / `'none'`）；
  `form-action` 只许 WebObsidian 的源；`script-src` 只许这一页带 nonce 的那一行；不做 gzip（页面里有票据、又回显 `to=`）。
  浏览器标明是别的站发起的（`Sec-Fetch-Site: cross-site`）一律拒绝。
- **绝不签票的情况**与「AI 聊天」相同：没设管理密码、管理密码短于 12 位、管理密码曾在本仓库公开历史里出现过、
  密钥不合格——框里只显示原因。未解锁时只有「请先解锁」的说明。
- **退出**：点「锁定」时页面顺带向 `<HUB_VAULT_URL>/auth/hub/logout` 发一次 no-cors 的 `POST`（`connect-src`
  为此多放行这一个源），WebObsidian 只认本站的 `Origin`，只清**由本站登录的**那种会话（它自己的密码会话不动）。
  会话过期（本站 Cookie 失效）时框被卸掉，同样顺带请对面退出。万一这一下没送到，那个会话也最多活 12 小时；
  两边任一侧换掉密钥、改掉地址，或关掉这座桥，所有由本站登录的会话立即失效。
- **WebObsidian 前面的 nginx**：原来整站只有 Basic Auth，而浏览器不会在跨源框里弹 Basic Auth 框。
  部署时要让「持有由本站登录的会话」也能过 nginx（`satisfy any` + `auth_request` 到 WebObsidian 的
  `/auth/hub/check`，它只认这种会话，不认受信代理头、不认密码会话），并给 `/auth/hub/sso`、`/auth/hub/logout`
  单开两个不带 Basic Auth、**不带受信代理头**的 `location`。直接打开 WebObsidian 仍然要 Basic Auth，与以前一样。
  完整配置见 WebObsidian 仓库的 `docs/HUB_EMBED.md`。
- **持有这个密钥 + 本站管理密码的人就能进 Vault**。它的保管等级与 `GYQD_ADMIN_PASSWORD` 相同；怀疑泄露就两边同时换掉。

### 「网关」标签页：嵌入自研 LLM 网关的管理页（可选）

与「笔记」「监控」同一套走法，配了 `HUB_GATEWAY_URL` + `HUB_GATEWAY_EMBED_SECRET` 才有这个标签页：

- **另起一把密钥**，派生前缀 `hub-gateway-admin|`（`sha256("hub-gateway-admin|" + 密钥)`），网关那边填同一个值。
  票据 `v2.gateway.<过期>.<nonce>.<本站源>.<网关源>.<HMAC-SHA256>`，60 秒、一次性。
- 框先打开本站的 `GET /gateway/open?target=hub-gateway-<序号>&theme=<dark|light|starcore>`，规则与 `/vault/open` 相同
  （跨站发起拒绝、未解锁 401 只回说明页、管理密码或密钥不合格 403 不签票、响应头同上、不做 gzip）。签得了票时用隐藏表单
  `POST <HUB_GATEWAY_URL>/auth/hub/sso#hub_theme=<主题>`，字段 `ticket` 和 `to`（固定 `/admin/`）。网关要验的项与 WebObsidian 相同：
  `Origin` 是本站、签名、用途 `gateway`、有效期、签发方 = 它配置的本站地址、接收方 = 它自己、nonce 没用过。
- 网关管理页能改上游、密钥和路由，**持有这把密钥 + 本站管理密码的人就能管网关**，保管等级同 `GYQD_ADMIN_PASSWORD`。
- 锁定 / 会话过期时页面同样顺带 `POST <HUB_GATEWAY_URL>/auth/hub/logout`（no-cors，`connect-src` 为此放行网关的源）；
  网关没实现这个接口也不碍事，由本站登录的会话按网关自己的有效期结束。
- 与框之间的消息：本站只收来自当前网关框、`origin` 等于配置的网关源、`source` 为 `llmgateway` 的消息
  （`ready` 撤加载层；可选 `beacon`、`reauth`）；发给框的 `theme` / `enter` / `leave` / `beacon` 目标源写死成网关源。

### 笔记（WebObsidian）：单向、只许写一个文件夹（可选）

本站可以把「速记」和一篇待办镜像写进自己的 Obsidian Vault，并替已解锁的管理员搜笔记。
走的是 WebObsidian 自带的 Agent API（`/api/v1`，API key + scope + 每 key 限流），与上面的「笔记」标签页
互不依赖：这两个接口是服务端之间的窄通道，标签页是整页嵌进来给人用的。

- **只有两个接口，都要管理权限**：`POST /api/vault/capture`（速记进收件箱）、
  `GET /api/vault/search`（搜笔记，只读）。
  没配 `HUB_VAULT_URL` / `HUB_VAULT_API_KEY` 时两个都 404，页面上也没有入口。
- **写入路径永远由后端自己拼**：速记进 `<收件箱>/<今天>.md`，待办镜像进 `<收件箱>/待办.md`。
  请求体里没有、也不会有「路径」这个参数；`vault_writable_path()` 是最后一道闸，
  只放行收件箱前缀下、不含 `..`、不含反斜杠与控制字符、不含点开头目录（`.git` / `.trash`）的相对路径。
- **为什么要这么小心**：给本站一把 `write` key 就等于「攻破本站的管理密码 = 能写整个 Vault」。
  把写入面缩到一个文件夹，最坏情况是收件箱被塞垃圾，而不是知识库被改写。
- **上线前先在 WebObsidian 打开 git 的自动提交**（`git.enabled` + `autoCommitOnSave`），
  否则误写没有版本可回滚。
- **方向单向**：只写未手改的待办镜像，使用正文校验和识别手改；它不是认证签名。
  已有镜像用 GET 的版本作条件写，新笔记先确认对端支持排他创建。手改、版本冲突或不支持的旧端都不盲写。
- **搜索是「回车才搜」**，不是边打边搜：跨机一次冷调用约 0.6 秒，而 gunicorn 只有 8 个线程。
  所有出站调用都带 `HUB_VAULT_TIMEOUT`（默认 5 秒）的硬超时。
- **key 的保管等级与 `GYQD_ADMIN_PASSWORD` 相同**：只写进部署机的 `.env`（0600），怀疑泄露就在
  WebObsidian 里吊销重建。对面的访问日志会记下被读写的笔记路径（`[api] <key 名> PATCH /notes/…`）。
- 反代前置时，Agent API 要能绕过网页版的 Basic Auth：给 `/api/v1/` 单独开一个
  `location`（`auth_basic off;`），并且**不要**在那里 `include` 受信代理头的片段——
  那个头本身就等于「不用 key 也算已登录」。

### 实现要点

- `/api/configs` 是首页唯一的开放读接口，走 `public_bookmark` / `public_config` 脱敏：
  剥掉 `headers` / `curl` / `body` / `url` / `method` / `json_path` / `balance_config`，
  token 只给首尾各 4 位的掩码。**解锁与否都走同一份脱敏视图**，凭据不随列表广播；
  编辑态需要的原文由 admin-only 的单条接口按需拉取。
- 字段错误文案会去掉附带的上游响应片段（`public_error`），避免上游返回体被转发到公开页面。
- 死链检查只在管理员点击时才跑，且只探测库里已有的网址（不接受任意 URL 参数）；
  单次有并发上限与时间预算，不会被拿来当端口扫描器或流量放大器。
- 收藏库扩展（`hub_library.py`）会让**服务端**去取网页，都沿用抓网站图标那套限制（只许 `http(s)`、限时、限量、走全局代理），另加一条：
  公网地址跳转到、或在页面里声明成内网 / 本机地址的，不跟、不要内容；自己填的内网地址照常能取（那是自建服务）。什么时候取：
  - 放进「稍后看」或点「读正文」时取那一个网页，提成纯文字存进 `data/pages/`。原网页的脚本、图片、样式一概不存，页面上也只当文字显示（逐段转义）；
  - 点了「开始检查」才跑全库体检，每条只探一次；换成新地址要自己确认，跳到登录页、首页的不算搬家；
  - **自己点名**的在线监测每 5 分钟一次、**自己添加**的订阅每小时一次。两张名单都空着时，这几项功能不做任何后台访问；`GYQD_SCHEDULER=0` 时也不跑。
- 备注可能写着账号线索：`data/library.json` 和 `config.json` 一样按机密文件对待，导出的整份配置里也有它。
- 「看网页存档」只是一个指向 web.archive.org 的普通链接，点了才在新标签页打开，不会替你把网址发出去。
- 配置恢复的备份标识只接受 `bak` 或 `YYYY-MM-DD` 两种形态，绝不把请求里的字符串
  拼进路径——否则就是一个任意文件读取、以及用任意文件覆盖 `config.json` 的洞。
  恢复前会校验备份本身能否解析，被覆盖的那份另存为 `config.json.corrupt-<时间戳>`。
- 壁纸（对全部页面生效）只从本站加载：CSP 保持 `img-src 'self' data:`，没有为它放行外链或 `blob:`。
  自定义壁纸上传要管理权限，类型按魔数判定且只收 PNG / JPEG / WebP（SVG 能内嵌脚本，不收），
  上限 2 MB，固定文件名落在 `data/wallpaper/`（请求里没有任何字符串会进路径）；回吐时带
  `nosniff` 与 `default-src 'none'; sandbox`。浏览器上报的「画面亮度」只接受 0~1 的数，
  不可信就丢弃并按最亮画面处理——它只影响遮罩深浅，不影响权限。
- 管理会话 Cookie（`gyqd_session`，HttpOnly + SameSite=Lax，HTTPS 下带 Secure）有效期 30 天，**滑动续期**：
  已登录的浏览器打开首页（`GET /api/configs`）时，令牌签发超过一天就换一张新的 30 天令牌，于是只有 30 天没打开过
  才需要重新输入密码。签名密钥里含当前管理密码，改密码仍让所有旧令牌立即失效、也不会被续上；只用
  `X-Admin-Password` 请求头鉴权的调用不发 Cookie、不续期。
- 网址的上传图标不随 `/api/configs` 下发（体积大，起始页每开一次都要取），改由 `GET /api/link_icon/<分组 id>/<网址 id>`
  单独回吐：只按存储里已有的分组 / 网址 id 查找（请求里的字符串不进任何路径），内容就是保存时已按魔数校验过的
  PNG / JPEG / GIF / WebP，带 `nosniff`；地址里带内容哈希 `?v=`，对得上时 `Cache-Control: private, max-age=31536000, immutable`，
  对不上只给 `private, no-cache`。私密模式下它和其它接口一样要先解锁。导出 / 备份里仍是完整的 data URL。
- 图标底板的明暗判定完全在浏览器里完成：把已经加载好的同源图标（`/api/favicon`、`/api/link_icon` 或刚选好的 `data:` 上传图）缩到 24px
  画到离屏 canvas 上读像素，不发新请求、不落盘、不进 Cookie，也不需要放宽 CSP；读不到像素就保持默认底板。
  导航形态沿用 Cookie `bh_home_nav`（值域白名单 `rail` / `full`），`<head>` 里只对它做固定字符串匹配。
- 首页待办比收藏更私人：`/api/todos*` 全部要管理权限，开放的 `/api/configs` 只在已解锁（或未设密码）时下发待办，
  私密模式的空壳里同样没有。内容存在 `data/todos.json`（不进 `config.json`，勾选待办不会重写装着凭据的那个文件），
  长度 ≤ 200 字、最多 200 条，渲染时一律转义。旧版的显示偏好 Cookie `bh_home_todo`（值域白名单 `open` / `closed` / `off`）现在只读不写，用来给首页组件推默认值。
  排序接口 `POST /api/todos/<id>/move` 同样要管理权限：只接受 `before` / `after` 二选一、值必须是另一条现存待办的 id，
  校验不过（缺参、两个都给、以自己为参照、参照物不存在）一律不落盘；它只改顺序，不接收也不回显任何新内容。
- 首页组件（日历 / 今日 / 待办 / 戒烟打卡；倒数日、便签的数据与接口仍在、页面已下架）：戒烟打卡、倒数日与便签和待办同一个待遇——`/api/deck*` 全部要管理权限，
  开放的 `/api/configs` 只在已解锁（或未设密码）时下发，私密模式的空壳里没有；内容存在 `data/deck.json`（不进 `config.json`，自带 `.bak`，
  随「导出 JSON」的 `deck` 键带走）。校验：名称 ≤ 40 字、日期必须是 1900–2200 年间真实存在的 `YYYY-MM-DD`、重复方式只认 `none` / `year` / `lunar`、
  最多 50 个；便签 ≤ 2000 字，去掉换行和制表符之外的控制字符；戒烟打卡只收真实存在的 `YYYY-MM-DD` 与布尔 `done`，不收未来的日期（留 14 小时时区余量），最多约十年；上一根和烟瘾记录要真实存在、不在未来的时刻，敲陨石的块数是 0–9999 的整数，小事只收当天那三件，盒子只能按顺序拆到已有的等级，装扮只能穿拆出来的、位置要对，愿望名称 ≤ 20 字、去掉控制字符。名称渲染时一律转义，便签内容只写进 `<textarea>` 的 `value`，不经过 HTML。
  日历、节日、农历全部在浏览器里现算（页面内置 1900–2100 年农历表与已知年份的放假安排），**浏览器不向任何外部服务发请求**，CSP 没有为它放宽；
  到期提醒只用看板本来就公开的字段，签到状态在未解锁时不显示（账号清单本来就不下发）。
  组件的布局是纯本机偏好：Cookie `bh_home_deck`（已添加的组件及顺序）、`bh_home_deck_fold`（右侧一列里收起的）、`bh_home_deck_open`（标签条里展开的那个），
  读取时按 `[a-z.]` 字符集整体匹配、再逐个按组件 id 白名单过滤，被改成别的内容就回落到默认值，不会被拼进页面。
- 日历的「同步放假安排」（管理员才看得到入口，两个接口都要管理权限）：由**服务端**去中国政府网取国务院办公厅的
  「关于 YYYY 年部分节假日安排的通知」，浏览器只和本站说话。出站请求只有两种地址——检索接口
  `https://sousuo.www.gov.cn/search-gov/data`（参数写死）和 `https://www.gov.cn/zhengce/(zhengceku|content)/…htm` 的通知正文；
  管理员粘贴的链接同样必须是后者（主机、端口、路径白名单，不带账号密码），跳转出白名单即失败，单次 12 秒超时、最多读 1MB，
  同一时间只跑一次、一分钟内重复点直接复用结果。它不是一个通用代理：任何别的地址在发请求之前就被拒绝。
  抓回来的 HTML 只当纯文本解析、从不下发给浏览器；解析结果逐条自检（括号里的星期几、「共 N 天」、七个节日齐全不重复、
  调休上班只在假期外的周末、元旦 / 劳动节 / 国庆节的假期分别含 1/1、5/1、10/1），任何一条不符就整份拒收。
  检查只预览；管理员点「保存」时凭预览的指纹写入 `data/holidays.json`（自带 `.bak`）——预览过期就按原条件重查，指纹不一致回 409、不写。
  读盘时同一套规则再验一遍，被改坏的年份直接丢掉（回落到页面内置的数据），来源链接不在白名单里的清空。放假安排是公开信息，
  所以随开放的 `/api/configs` 下发给访客（私密模式的空壳里没有）；页面渲染时节日名、文号一律转义，来源链接只认 `http(s)`。
- 待办里的网址可点，但只认 `http://` / `https://`（`javascript:`、`data:` 等不会被识别成链接，`safeUrl` 再兜一层），
  链接一律 `target="_blank" rel="noopener noreferrer nofollow"`：对方拿不到 `window.opener`，Referer 里也不会出现起始页地址。
  显示文字取自 `new URL()` 解析后的主机名 + 路径而不是原文，`https://银行@evil.example` 这类障眼法会如实显示成 `evil.example`；
  网址只取 ASCII 合法字符，非 ASCII 的同形异义域名不会被当成链接。拼进 HTML 的每一段（前后文、`href`、`title`、显示文字）都转义。
- 「常用一行」与「分组折叠」是纯本机功能，没有新增接口、不向服务端上报点击。项目约定不使用 Web Storage，记录放在 Cookie 里：
  `bh_home_hits`（`天数.哈希-次数…`，只含网址的 32 位哈希，不含网址）与 `bh_home_fold`（分组 id 列表）；两者读取时都按严格的
  字符集 / 格式白名单整体校验，被改成别的内容就整个作废，不会被拼进页面。「外观」里关闭「常用一行」会同时清掉已有记录。
- 「编辑首页」（拖动图标排序 / 移除）没有新增接口：排序复用 `POST /api/link_groups/<gid>/links/reorder` 与
  `POST /api/bookmarks/reorder`（都要管理权限、都要求是现有条目的一个全排列），移除复用既有的 `show_on_home` 开关；
  未解锁的访客看不到「添加 / 编辑」入口，直接调接口也会被 403 挡下。编辑状态下图标的名称进 `aria-label` 前同样转义，
  「自定义首页」弹窗里用于筛选的 `data-pick-text` / `data-pick-name` 也是转义后的属性值，不经过 `innerHTML` 之外的任何求值。
- 配置恢复接口的备份 id 白名单是 `bak`、`pre-import` 与 `YYYY-MM-DD`，全是固定字面量或严格格式，请求里的字符串不会进路径。
  `pre-import` 对应 `config.json.pre-import.bak`：那是一次性数据迁移（从 WeTab 备份迁入网址与待办）前留下的回溯点，
  本站自己不再生成它——迁移做完后，导入入口与 `POST /api/import/wetab` 接口都已移除，不留长期开放的批量写入口。
- 管理密码失败按「客户端 IP + 全局」双桶计数，窗口内超限回 `429` + `Retry-After`；
  登录框、`X-Admin-Password` 请求头（任何接口上带的，包括开放的 `/api/configs`）都算，锁定期内猜对也不放行。
  来源 IP 只在直连方是本机 / 内网反代时才看转发头：优先 nginx 写的 `X-Real-IP`，没有就取 `X-Forwarded-For` 最右一跳
  （最左一跳是客户端自己填的）；直连方是公网地址时头一律不信。全局桶再兜底一层。
- 改数据的请求（POST / PUT / PATCH / DELETE）只接受本站页面发起的：浏览器带 `Sec-Fetch-Site` 时必须是
  `same-origin` / `none`，否则比对 `Origin` 与 `Host`（或 `X-Forwarded-Host`）的主机名；两样都没有（curl、脚本）照常放行。
  别的网站（包括同一主域下的其他子站）借着你的登录 Cookie 发起的修改一律 `403`。
  只认 Bearer 密钥的 `POST /api/route-status` 与 `PUT /api/smoke/checkin` 不受此限。
- 会话 Cookie 为 `HttpOnly` + `SameSite=Lax`，https 下加 `Secure`；令牌是服务端 HMAC 签名，
  浏览器端不保存任何明文密码。
- 所有响应带 `X-Content-Type-Options` / `X-Frame-Options: DENY` / `Referrer-Policy: no-referrer`
  / `Cross-Origin-Opener-Policy` / CSP（`frame-ancestors 'none'`；`frame-src` 只为 `HUB_CHAT_URL` 与「笔记」「监控」「网关」配置的源开口，
  `connect-src` 另外只多放行「笔记」「监控」「网关」的源），`/api/*` 默认 `no-store`。唯一的例外是 `/vault/open`、`/monitor/open`、`/gateway/open`（`SAMEORIGIN` / `frame-ancestors 'self'`，见上）。
- 传输压缩：文本类响应（HTML / CSS / JS / JSON，≥ 1 KB）在客户端声明支持时用 gzip 压缩。**会回真实凭据的接口不压缩**
  （`/api/configs/<idx>/secret`、`/api/bookmarks/<idx>/secret`、`/api/configs/export`；有测试保证新增的 `*_secret` 端点必须进这张名单）：
  「压缩 + 可观测的密文长度」是 BREACH 一类攻击的前提。其余接口的响应里没有请求方可控的回显，会话 Cookie 又是 `SameSite=Lax`
  （跨站子请求不带 Cookie），本就不满足攻击条件；不压缩只是把这条路彻底关死。压缩结果只缓存带 ETag 的外壳文件（首页、静态文件），
  接口数据不进缓存，`no-store` 等响应头原样保留。
- 首页外壳（`/`）带内容哈希的 ETag，`Cache-Control: no-cache`（可以留存、但每次都要回源验证）。外壳里没有任何数据——收藏、待办、
  配置全部来自 `/api/*`（`no-store`）——所以让浏览器留着它不泄漏任何东西，私密模式下同样如此。
- 「`<head>` 里提前发出的数据请求」「回到页面时自动对一下数据」与「首次加载失败后重试」请求的都是同一个 `/api/configs`（固定地址、不带任何参数），权限与脱敏规则不变；
  会话在离开期间过期的话，回来后页面会如实回到未解锁状态。

---

## 3. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `GYQD_ADMIN_PASSWORD` | 空 | 管理密码。空 = 完全开放，公网必须设置 |
| `HUB_PUBLIC_LIBRARY` | `0` | 设 `1` 才把收藏库公开给未解锁的访客；默认设了管理密码就是私密模式 |
| `GYQD_PRIVATE` | `0` | 旧开关：`1` 强制私密（压过 `HUB_PUBLIC_LIBRARY`）；`0` 无作用 |
| `GYQD_CONFIG_FILE` | `/app/data/config.json` | 配置文件路径，其所在目录同时存放历史 / 指标 / 图标缓存 |
| `GYQD_HSTS` | `0` | 设 `1` 时在 https 请求上下发 HSTS（会波及整个域名） |
| `GYQD_SCHEDULER` | `1` | 设 `0` 关掉后台线程：定时签到、当日补签与站点数据自动刷新都不再跑 |
| `GYQD_CHECKIN_WORKERS` | `3` | 页面「运行全部签到」同时签几个站点（1–8）。同一站点的多个账户始终依次签 |
| `GYQD_RETRY_LIMIT` | `3` | 定时签到当日最多补签几次（只重跑当天未签成的账号）。`0` 关闭 |
| `GYQD_RETRY_DELAY_MINUTES` | `30` | 两次补签之间至少间隔多少分钟 |
| `GYQD_LOGIN_MAX_FAILS` | `8` | 单个来源 IP 在窗口内允许的管理密码失败次数 |
| `GYQD_LOGIN_GLOBAL_MAX_FAILS` | `40` | 全局失败上限，兜底伪造来源 IP |
| `GYQD_LOGIN_WINDOW` | `900` | 失败计数窗口 / 锁定时长（秒） |
| `GYQD_MAX_REQUEST_BYTES` | `4194304` | 请求体上限（字节）。超出回 413，防止大 body 撑爆单 worker 内存 |
| `GYQD_BACKUP_DAYS` | `7` | 配置文件每日留档保留天数。`0` 只保留一份 `.bak` |
| `HUB_CHAT_URL` | 空 | 「AI 聊天」标签页里嵌的 HaloWebUI（完整的源，不支持通配符）。空 = 没有这个标签页 |
| `HUB_TRUSTED_EMBED_ADMIN_SECRET` | 空 | 与 HaloWebUI 共享的密钥，≥ 32 字符，用来替已解锁的管理员签票免登录。部署时现场生成，**绝不入库**。空 = 框里自己登录 |
| `HUB_PUBLIC_ORIGIN` | 空 | 本站对外的源，写进票据的签发方。通常不用配（取浏览器的 `Origin`） |
| `HUB_CHAT_MODEL` | `gpt-chat` | 从本站**带着问题**跳过去时地址里指定的模型。只作用于那一条地址；光打开标签页不带，HaloWebUI 的默认模型不受影响。空 = 不指定 |
| `HUB_DESIGN_MODEL` | `hermes-agent` | 「点选改界面」的需求交给哪个模型（要能派发 `/officlaude`）。只作用于这一种地址；对面只填进输入框，由人点发送。空 = 关掉这个功能 |
| `HUB_VAULT_URL` | 空 | 笔记服务（WebObsidian）的完整源。空 = 笔记相关的三个接口全部 404，页面上也没有入口 |
| `HUB_VAULT_API_KEY` | 空 | 笔记服务的 API key。只进请求头，**绝不入库、不下发前端、不进地址**。速记要 `write`，待办镜像要 `read + write`，搜要 `search` |
| `HUB_VAULT_INBOX` | `收件箱` | 收件箱文件夹名。本站**只**往这个文件夹底下写；不合法的值会被忽略（= 功能关着） |
| `HUB_VAULT_TIMEOUT` | `5` | 调用笔记服务的超时秒数，夹在 1..15 之间 |
| `HUB_VAULT_TODO_MIRROR` | `0` | 设 `1` 时待办每次变动都在后台重写一遍镜像（key 要有 `read` + `write`）；默认不写 |
| `HUB_VAULT_EMBED_SECRET` | 空 | 「笔记」标签页：与 WebObsidian（`WEBOBSIDIAN_HUB_EMBED_SECRET`）共享的密钥，≥ 32 字符，替已解锁的管理员登录笔记。部署时现场生成，**绝不入库**。空 = 没有这个标签页 |
| `HUB_MONITOR_URL` | 空 | 「监控」标签页：CF-Server-Monitor 的完整源。空 = 没有这个标签页，`/monitor/open` 回 404 |
| `HUB_MONITOR_EMBED_SECRET` | 空 | 「监控」标签页：与 Worker 共享的免登录密钥，少于 32 个字符视为没配。不要与另外两把共用 |
| `HUB_GATEWAY_URL` | 空 | 「网关」标签页：自研 LLM 网关（llm-gateway）的完整源，框里打开它的 `/admin/`。空 = 没有这个标签页，`/gateway/open` 回 404 |
| `HUB_GATEWAY_EMBED_SECRET` | 空 | 「网关」标签页：与网关共享的免登录密钥，少于 32 个字符一律不签票（标签页照样在，框里说明原因）。不要与其它几把共用 |
| `HUB_ROUTE_REPORT_SECRET` | 空 | 监控页的 home-vps 线路卡：家里路由器上报快照用的 Bearer 密钥（路由器 `/root/HUB_REPORT_TOKEN.txt` 同一个值），少于 32 个字符视为没配。只能写入一份白名单字段的状态快照，不能改任何东西。空 = 没有这张卡，`/api/route-status` 两个方法都 404 |
| `HUB_ROUTE_DASHBOARD_URL` | 空 | 线路卡右上角「Zashboard」外链地址（不含凭据的 `http(s)` 地址，仅解锁后下发，点击新标签页打开）。空 = 不显示该按钮 |

| `HUB_SMOKE_TOKEN` | 空 | 戒烟打卡外部联动专用 Bearer 密钥，至少 32 字符。只授权读取和修改戒烟打卡数据（含上一根的时刻、烟瘾、小事、愿望、开始日），不是管理员密钥；留空或过短时外部接口不可用。只放在部署环境中，不入库。 |

---

## 4. 部署建议

- **不要把 5525 直接暴露到 0.0.0.0**。推荐 `ports: ["127.0.0.1:5525:5525"]`，
  由 nginx 反代并只对外开 https 端口。
- 反代需要转发真实来源 IP，否则防爆破会把所有人算成同一个来源：

  ```nginx
  proxy_set_header Host $host;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  proxy_set_header X-Forwarded-Proto $scheme;
  proxy_set_header X-Real-IP $remote_addr;   # 可选：没有它时取 X-Forwarded-For 最右一跳，结果一样
  ```

  `Host` 用来核对改数据的请求是不是本站页面发的（不带 `Sec-Fetch-Site` 的老浏览器才会用到）；
  没转发 `Host` 时也认 `X-Forwarded-Host`。

- **不要在没有 `.dockerignore` 的情况下构建镜像**。Dockerfile 里是 `COPY . .`，
  仓库内已提供 `.dockerignore` 把 `data/`、`.env`、`.git` 挡在构建上下文之外；
  缺了它，装着全部凭据的 `data/config.json` 和存管理密码的 `.env` 会被烘进镜像层
  （运行时被 bind mount 盖住，看不出异常，但镜像一旦导出或推送就是明文泄漏）。
- `data/` 目录含明文凭据，备份时按机密处理（加密存放，不要传到公开位置）。
- `data/config.json.bak` 是写入前的自动备份；`data/config.json.<日期>.bak` 是每天
  第一次改动前的留档（默认保留 7 天）。**它们同样含明文凭据**，删除或外传前请留意。
  `todos.json`、`deck.json`、`holidays.json` 也一样留 `.bak` 和按天的 `<文件名>.<日期>.bak`；
  这三份不在「配置恢复」里列出，要回退时停服后手工把对应快照拷回原名。
- 配置落盘走「同目录临时文件 + fsync + 原子替换」，写到一半被中断也不会留下半截
  JSON；新建的配置文件按 `0600` 创建，已存在的文件沿用原权限。

---

## 5. 报告问题

发现安全问题请直接在仓库提 issue 前先私下联系维护者；不要在公开 issue 里粘贴
任何 token、Cookie、密码或完整 curl 命令。
