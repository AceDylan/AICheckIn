# -*- coding: utf-8 -*-
"""「AI 聊天」标签页的真实浏览器回归：收藏库登录后才出现、框里是 HaloWebUI、票据走 # 后面、外壳的响应头。

    python tests/browser/verify_chat.py [段名…]

这几件事只有真浏览器说了算：iframe 的 src / sandbox 由页面脚本拼、CSP 的 frame-src 与对面的
frame-ancestors 由浏览器执行、# 后面的票据到没到框里的页面、手机端的框会不会被底部标签栏盖住。

布置：一个隔离的本站实例（配了 HUB_CHAT_URL + 共享密钥），外加一个扮演 HaloWebUI 的假站——
它的 /auth 页把收到的地址片段写进页面（好让测试读出票据），响应头里放行本站嵌入，
/api/v1/hub/handshake 按文档里的格式独立验一张 probe 票。再起一个没配密钥的实例，看「签不了票」的退路。
共享密钥每次运行现生成，只活在本进程与子进程的环境变量里。
"""
import base64
import hashlib
import hmac
import http.server
import json
import os
import secrets
import sys
import threading
import time

from common import *   # noqa: F401,F403
from common import _free_port, DATA, WORK

RESULTS = []
SECRET = secrets.token_hex(32)
COLLECTED = []    # 假 HaloWebUI 收到的收星币请求
HANDSHAKES = []   # 假 HaloWebUI 收到的 probe 票据：(是否验签通过, 签发方, 接收方)


def relay_done(page):
    page.wait_for_timeout(200)
    page.wait_for_function("() => !document.querySelector('.hub-iris')", timeout=10000)


def check(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + ((" — " + str(detail)[:200]) if detail and not ok else ""), flush=True)


def _unb64(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("utf-8")


def verify_ticket(ticket):
    """按 SECURITY.md 里写的格式独立验票（不 import app）。通过返回各字段，否则 None。"""
    parts = str(ticket or "").split(".")
    if len(parts) != 7 or parts[0] != "v2":
        return None
    key = hashlib.sha256(("hub-chat-admin|" + SECRET).encode("utf-8")).digest()
    expected = hmac.new(key, ".".join(parts[:6]).encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts[6]):
        return None
    return {"purpose": parts[1], "exp": int(parts[2]), "nonce": parts[3], "issuer": _unb64(parts[4]), "audience": _unb64(parts[5])}


class _Halo(http.server.BaseHTTPRequestHandler):
    """假 HaloWebUI：/auth 与 / 各一页，把地址片段写进 <pre id="hash">；/api/v1/hub/handshake 验 probe 票。"""
    hub_origin = ""

    def _page(self, title):
        body = ('<!doctype html><meta charset="utf-8"><title>%s</title><body style="margin:0;font:14px sans-serif">'
                '<h1>%s</h1><pre></pre><script>document.querySelector("pre").textContent = location.hash;</script>'
                % (title, title)).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self' " + self.hub_origin)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/v1/hermes/orbit-state":
            return self._json(200, {"state": self._state()})
        self._page("halo-auth" if self.path.split("?")[0] == "/auth" else "halo-home")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        if self.path.startswith("/api/v1/hermes/orbit-collect"):
            return self._collect()
        try:
            ticket = json.loads(raw.decode("utf-8")).get("ticket", "")
        except ValueError:
            ticket = ""
        claims = verify_ticket(ticket)
        if self.path == "/api/v1/hub/session" and claims is not None:
            return self._json(200, {"token": "halo-session", "expires_at": time.time() + 3600})
        ok = self.path == "/api/v1/hub/handshake" and claims is not None and claims["purpose"] == "probe"
        HANDSHAKES.append((ok, claims and claims["issuer"], claims and claims["audience"]))
        payload = ({"ok": True, "frame_ancestors": [self.hub_origin], "session_ttl": 43200, "session_user_ready": True}
                   if ok else {"detail": {"error": "ticket_refused", "reason": "signature"}})
        self._json(200 if ok else 401, payload)

    def _collect(self):
        """第一次收到 12 小时的星币和两个礼包，之后没有了；存档的样子和 HaloWebUI 的 orbit_state 一样。"""
        if self.headers.get("Authorization") != "Bearer halo-session":
            return self._json(401, {})
        coins = 0 if COLLECTED else 4860
        COLLECTED.append(self.path)
        self._json(200, {"coins": coins, "gifts": 2 if coins else 0, "state": self._state()})

    @staticmethod
    def _state():
        now = int(time.time())
        return {"at": now, "n": {"coin.in": 4960, "gift.tower": 72, "base.at": now}, "own": [], "pref": {}, "doc": {"base": {"at": now, "v": "dock@2.2"}, "till": {"at": now, "v": "400"}}}

    def _json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def start_halo(hub_origin):
    _Halo.hub_origin = hub_origin
    server = http.server.ThreadingHTTPServer(("127.0.0.1", _free_port()), _Halo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % server.server_address[1]


def ready(page, base=None):
    page.goto((base or BASE) + "/")
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    page.wait_for_timeout(150)
    return page


def tab_hidden(page, view):
    return page.evaluate("(v) => { const t = document.querySelector(`.tab[data-view=\"${v}\"]`); return !t || t.hidden; }", view)


def active_view(page):
    return page.evaluate("() => (document.querySelector('.view.active') || {}).id")


def chat_frame(page, timeout=8000):
    """本站页面里 #chatStage 下的 iframe 元素，等它出现并且 src 已经指向假站。"""
    page.wait_for_function("() => { const f = document.querySelector('#chatStage iframe'); return !!(f && f.src); }", timeout=timeout)
    return page.query_selector("#chatStage iframe")


def framed_page(page, halo, timeout=8000):
    """iframe 里那份假 HaloWebUI 页面（被浏览器拒掉的话这里会超时，返回 None）。"""
    deadline = time.time() + timeout / 1000.0
    while time.time() < deadline:
        for frame in page.frames:
            if frame is not page.main_frame and frame.url.startswith(halo):
                try:
                    frame.wait_for_selector("pre", timeout=timeout)
                    return frame
                except Exception:
                    return None
        page.wait_for_timeout(100)
    return None


def locked_visitor(b, halo):
    ctx = new_context(b, 1280, 800, unlocked=False)
    page = ready(ctx.new_page())
    # 锁定时起始页仍是起始页：时钟 + 搜索框 + 「收藏已锁定」卡片（不含任何收藏数据），见 verify_0926。
    check("未解锁：落在首页的解锁卡片", active_view(page) == "view-bookmarks" and "收藏已锁定" in page.locator("#homeEmpty").inner_text(), active_view(page))
    check("未解锁：没有分组导航（「收藏库」入口只通到解锁卡片）", page.locator("#libChips").is_hidden() and page.locator(".sidebar [data-lib]").count() == 0)
    check("未解锁：侧栏没有「AI 聊天」", tab_hidden(page, "chat"))
    check("未解锁：侧栏没有「签到中心」", tab_hidden(page, "checkin"))
    state = page.evaluate("() => ({ locked: STATE.locked, private: STATE.private, n: STATE.bookmarks.length, g: STATE.link_groups.length, chat: STATE.chat })")
    check("未解锁：页面里一条收藏都没有，也不知道聊天在哪", state == {"locked": True, "private": True, "n": 0, "g": 0, "chat": None}, state)
    check("未解锁：页面文本里没有种子数据的网址", "dash.example" not in page.evaluate("() => document.body.innerText") and halo not in page.content())
    page.goto(BASE + "/#bookmarks")
    page.wait_for_timeout(300)
    check("未解锁：地址栏手敲 /#bookmarks 也只到解锁卡片", active_view(page) == "view-bookmarks" and page.evaluate("() => LIB.page") == "@home", active_view(page))
    page.evaluate("() => switchView('chat')")
    page.wait_for_timeout(200)
    check("未解锁：脚本里硬切 chat 也不放行", active_view(page) == "view-bookmarks" and page.evaluate("() => !document.querySelector('#chatStage iframe')"))
    status = ctx.request.post(BASE + "/api/chat/ticket").status
    check("未解锁：签票接口 403", status == 403, status)
    page.close()
    ctx.close()


def admin_desktop(b, halo):
    ctx = new_context(b, 1280, 800, unlocked=True)
    page = ready(ctx.new_page())
    check("已解锁：「收藏库」回来了", not tab_hidden(page, "bookmarks"))
    check("已解锁：「AI 聊天」出现", not tab_hidden(page, "chat"))
    check("已解锁：首页有收藏", page.evaluate("() => STATE.bookmarks.length + STATE.link_groups.length") > 0)

    page.click('.tab[data-view="chat"]')
    frame_el = chat_frame(page)
    check("点「AI 聊天」：切到聊天页、整块铺满", active_view(page) == "view-chat" and page.evaluate("() => document.documentElement.classList.contains('chat-on')"))
    src = frame_el.get_attribute("src")
    check("iframe 指向 HaloWebUI 的新入口，票据在 # 后面", src.startswith(halo + "/auth?hub_entry=20261105#hub_ticket=v2.chat."))
    # # 后面先是票据，再是本站此刻的深浅色（hub_theme=，框里的 HaloWebUI 在「跟随系统」时照它）。
    check("框地址带上本站此刻的深浅色", src.endswith("&hub_theme=dark"), src[-30:])
    claims = verify_ticket(src.split("#hub_ticket=", 1)[1].split("&", 1)[0])
    check("票据验签通过：签发方 = 本站，接收方 = HaloWebUI，60 秒内", bool(claims) and claims["issuer"] == BASE and claims["audience"] == halo and 0 < claims["exp"] - time.time() <= 61, claims)
    sandbox = (frame_el.get_attribute("sandbox") or "").split()
    check("sandbox 不给 allow-top-navigation", sandbox and "allow-top-navigation" not in sandbox and "allow-same-origin" in sandbox, sandbox)
    check("referrerpolicy=no-referrer", frame_el.get_attribute("referrerpolicy") == "no-referrer")
    framed = framed_page(page, halo)
    check("对面的 frame-ancestors 放行了本站：框里渲染出 HaloWebUI 的登录页", framed is not None and framed.title() == "halo-auth", framed and framed.url)
    if framed is not None:
        got = framed.evaluate("() => document.querySelector('pre').textContent")
        check("# 后面的票据完整到达框里的页面", got == "#" + "hub_ticket=" + src.split("#hub_ticket=", 1)[1])
    page.wait_for_timeout(300)
    check("免登录正常时没有提示条", page.evaluate("() => document.getElementById('chatNote').hidden"))
    box = frame_el.bounding_box()
    vw, vh = page.evaluate("() => [innerWidth, innerHeight]")
    # 开壁纸时框贴到视口底边；默认不开壁纸时内容区是一块四周留 8px 底色的画布，框到画布底边为止。
    gap = vh - (box["y"] + box["height"]) if box else -1
    check("框铺到视口底部（或画布底边）、不溢出", box and -1 < gap < 11 and box["x"] + box["width"] <= vw + 1 and box["height"] > vh * 0.7, box)
    check("页面没有纵向滚动条", page.evaluate("() => document.documentElement.scrollHeight <= innerHeight + 1"))

    # 握手：本站后台向假 HaloWebUI 送了一张 probe 票，假站按文档格式验过
    for _ in range(30):
        if HANDSHAKES:
            break
        page.wait_for_timeout(100)
    check("启动握手：HaloWebUI 收到 probe 票且验签通过", HANDSHAKES and HANDSHAKES[0][0] is True and HANDSHAKES[0][1] == BASE and HANDSHAKES[0][2] == halo, HANDSHAKES[:1])

    # 切走再切回：框不重建（聊到一半不丢）
    page.evaluate("() => { document.querySelector('#chatStage iframe').__hubKeep = 'kept'; }")
    page.click('.tab[data-view="bookmarks"]')
    relay_done(page)   # 科幻特效开着：先暗下去、光圈接力播完（halo-motion.js 的 iris）
    check("切到收藏库：聊天页收起、铺满态解除", active_view(page) == "view-bookmarks" and not page.evaluate("() => document.documentElement.classList.contains('chat-on')"))
    page.click('.tab[data-view="chat"]')
    relay_done(page)
    check("切回来：还是同一个框", page.evaluate("() => (document.querySelector('#chatStage iframe') || {}).__hubKeep") == "kept")

    # 框上方不再有工具条：框的上沿就是聊天页的上沿（等切页的入场动画放完再量，动画中途量到的是缩放过的位置）
    page.wait_for_timeout(600)
    gap = page.evaluate("() => { const v = document.getElementById('view-chat').getBoundingClientRect(); const f = document.querySelector('#chatStage iframe').getBoundingClientRect(); return f.top - v.top; }")
    check("聊天页没有工具条，框从页面最上沿开始", page.query_selector("#view-chat .chat-bar") is None and abs(gap) < 1, gap)

    # 锁定：入口与框一起收起
    page.evaluate("() => fetch('/api/logout', { method: 'POST' })")
    page.wait_for_timeout(200)
    page.evaluate("() => loadConfigs()")
    page.wait_for_function("() => STATE.locked === true")
    page.wait_for_timeout(200)
    check("锁定后：「AI 聊天」收起，框被卸掉，回到首页的解锁卡片",
          tab_hidden(page, "chat") and page.evaluate("() => !document.querySelector('#chatStage iframe')") and active_view(page) == "view-bookmarks",
          (tab_hidden(page, "chat"), active_view(page)))
    page.close()
    ctx.close()


def admin_mobile(b, halo):
    ctx = new_context(b, 390, 844, mobile=True, unlocked=True)
    page = ready(ctx.new_page())
    check("手机：底栏有「AI 聊天」", not tab_hidden(page, "chat"))
    page.click('.tab[data-view="chat"]')
    frame_el = chat_frame(page)
    page.wait_for_timeout(300)
    box = frame_el.bounding_box()
    bar_top = page.evaluate("() => document.querySelector('.sidebar').getBoundingClientRect().top")
    check("手机：框的下沿不被底部标签栏盖住", box and box["y"] + box["height"] <= bar_top + 1, (box, bar_top))
    check("手机：整页没被撑宽", page.evaluate("() => document.documentElement.scrollWidth") <= 390)
    check("手机：框里照样是 HaloWebUI", framed_page(page, halo) is not None)
    page.close()
    ctx.close()


def auto_reload(b, halo):
    """部署后本页自己刷新、框会跟着重开：聊天说「我在忙」就等，说「空闲」才刷，刷完回到原来的对话。"""
    ctx = new_context(b, 1280, 800, unlocked=True)
    page = ready(ctx.new_page())
    loads = []
    page.on("framenavigated", lambda f: loads.append(1) if f == page.main_frame else None)
    page.click('.tab[data-view="chat"]')
    chat_frame(page)
    framed = framed_page(page, halo)
    framed.evaluate("""() => { window.idle = false; window.heard = [];
        addEventListener('message', (e) => { if (!e.data || e.data.source !== 'hub') return; heard.push(e.data.type);
            if (e.data.type === 'idle') parent.postMessage({ source: 'halowebui', type: 'idle', id: e.data.id, idle: window.idle }, '*'); });
        parent.postMessage({ source: 'halowebui', type: 'ready' }, '*');
        parent.postMessage({ source: 'halowebui', type: 'place', path: '/c/abc-1' }, '*'); }""")
    relay_done(page)
    page.clock.install()
    page.route(BASE + "/", lambda r: r.fulfill(status=200, headers={"ETag": '"' + "1" * 32 + '"'}) if r.request.method == "HEAD" else r.continue_())
    loads.clear()
    page.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); }")
    for _ in range(14):
        page.clock.run_for(5000)
        page.wait_for_timeout(40)
    note = page.evaluate("() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join(' | ')")
    check("聊天说在忙：本页不刷新，等了一分钟提示一次", not loads and "空闲时会自动刷新" in note and "idle" in framed.evaluate("() => heard"), (loads, note))
    framed.evaluate("() => { window.idle = true; }")
    for _ in range(3):
        page.clock.run_for(5000)
        page.wait_for_timeout(100)
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    src = chat_frame(page).get_attribute("src")
    check("聊天说空闲：刷新一次，还在聊天页", len(loads) == 1 and active_view(page) == "view-chat", (len(loads), active_view(page)))
    check("刷新后聊天框回到原来的对话", "redirect=%2Fc%2Fabc-1" in src, src.split("#")[0])
    page.close()
    ctx.close()


def task_window(b, halo):
    """置顶小窗：框里点一下由本页代开（浏览器只许最外层的网页开），小窗里点的任务在聊天框里打开。"""
    ctx = new_context(b, 1280, 800, unlocked=True)
    page = ready(ctx.new_page())
    page.click('.tab[data-view="chat"]')
    chat_frame(page)
    framed = framed_page(page, halo)
    framed.evaluate("""() => { window.heard = [];
        addEventListener('message', (e) => { if (e.data && ['task-window', 'open'].includes(e.data.type)) heard.push(e.data); });
        parent.postMessage({ source: 'halowebui', type: 'ready' }, '*');
        const b = document.createElement('button'); b.textContent = '置顶小窗';
        b.onclick = () => parent.postMessage({ source: 'halowebui', type: 'task-window' }, '*'); document.body.append(b); }""")
    relay_done(page)
    with ctx.expect_page() as got:
        framed.click("text=置顶小窗")
    small = got.value
    small.wait_for_selector("iframe")
    inner = small.query_selector("iframe").content_frame()
    inner.wait_for_selector("pre")
    check("框里点一下：本页开出置顶小窗，里面是 HaloWebUI 的 /task-window", inner.url.startswith(halo + "/task-window") and "hub_theme=dark" in inner.url, inner.url)
    check("聊天框知道小窗开着", framed.evaluate("() => heard") == [{"source": "hub", "type": "task-window", "open": True}], framed.evaluate("() => heard"))
    check("小窗铺满、没有滚动条", small.evaluate("() => { const r = document.querySelector('iframe').getBoundingClientRect(); return r.width === innerWidth && r.height === innerHeight && document.documentElement.scrollHeight <= innerHeight; }"))
    page.click('.tab[data-view="bookmarks"]')
    relay_done(page)
    inner.evaluate("() => parent.postMessage({ source: 'halowebui', type: 'open', path: '/c/abc-1' }, '*')")
    page.wait_for_function("() => currentViewName() === 'chat'")
    framed.wait_for_function("() => heard.some(m => m.type === 'open')")
    check("小窗里点任务：切到聊天页，让框打开它", framed.evaluate("() => heard.at(-1)") == {"source": "hub", "type": "open", "path": "/c/abc-1"}, framed.evaluate("() => heard"))
    relay_done(page)
    with small.expect_event("close"):
        framed.click("text=置顶小窗")
    framed.wait_for_function("() => heard.at(-1).open === false")
    check("再点一下：小窗关掉，框也知道", page.evaluate("() => TASK_WINDOW.win === null"))
    page.close()
    ctx.close()


# 假星港：照 HaloWebUI 的说法做——收到 window: true 的 open 就说「开了」（城区要大窗口），请它离开就说「关了」。
PORT_JS = """() => { window.heard = [];
    const say = (data) => parent.postMessage({ source: 'halowebui', type: 'port', ...data }, '*');
    addEventListener('message', (e) => { const d = e.data || {};
        if (d.type === 'open') { heard.push([d.path, d.window === true]); if (d.window && !window.mute) say({ open: true, wide: !d.path.includes('reclaim') }); }
        if (d.type === 'port-leave') { heard.push(['leave']); if (!window.busy) say({ open: false }); } });
    document.body.style.cssText = 'margin:0;height:100vh;background:navy;color:white';
    parent.postMessage({ source: 'halowebui', type: 'ready' }, '*'); }"""
CITY_JAR = [{"name": k, "value": v, "url": BASE} for k, v in (("bh_home_deck", "city"), ("bh_home_deck_open", "city"))]


def city_snapshot():
    now = int(time.time())
    with open(os.path.join(DATA, "city.json"), "w", encoding="utf-8") as f:
        json.dump({"tower": [72, 13, now - 600, 40, 1], "yard": {"land": [], "map": {}, "gift": {"tower": 70}, "deck": {"size": 8, "map": {"2-2": "dock"}, "level": {"dock": 1}}, "look": {}, "coin": 100, "till": [400, now - 50000]}}, f)


def port_state(page):
    """窗口现在什么样：在不在、多大、中间那一点是不是它、背后的首页点不点得到。"""
    return page.evaluate("""() => { const v = document.getElementById('view-chat'), f = document.querySelector('#chatStage iframe'), r = document.getElementById('chatStage').getBoundingClientRect(), mid = r && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        const side = document.querySelector('.sidebar').getBoundingClientRect(), on = document.elementFromPoint(side.left + side.width / 2, side.top + Math.min(20, side.height / 2));
        return { open: v.classList.contains('port-window'), view: currentViewName(), w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left), y: Math.round(r.top), mid: mid === f, cover: !document.getElementById('portCover').hidden,
            inert: document.querySelector('.sidebar').inert && document.getElementById('view-bookmarks').inert, side: !!(on && on.closest('.sidebar')), over: document.documentElement.scrollWidth - innerWidth, frames: document.querySelectorAll('iframe').length }; }""")


def settled(page):
    page.wait_for_function("() => PORT.live && document.getElementById('portCover').hidden")
    page.wait_for_timeout(450)
    return port_state(page)


def city_entry(b, halo):
    """首页的数字城市卡片：星币当场收；进城 / 开荒 / 点楼在首页上开窗口，关、退、开不成都有着落。"""
    city_snapshot()
    ctx = new_context(b, 1280, 800, unlocked=True)
    ctx.add_cookies(CITY_JAR)
    page = ready(ctx.new_page())
    # 收星币：真的走一遍 本站 → HaloWebUI → 新的预览
    COLLECTED.clear()
    label = page.inner_text("#cityCollect")
    page.click("#cityCollect")
    page.wait_for_function("() => document.getElementById('cityCollect').innerText === '收星币'")
    hud = page.inner_text("#cityHud")
    told = page.evaluate("() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join()")
    check("「收」：按钮写着 12 小时的星币加两个礼包，点了当场收下，余额跟着变，人还在首页", label == "收 4,860" and "4,960" in hud and "收了 4,860 星币，含 2 个竣工礼包" in told and active_view(page) == "view-bookmarks" and not port_state_open(page), (label, hud, told))
    check("本站替管理员去收，只收了一次，带着浏览器的时区", len(COLLECTED) == 1 and COLLECTED[0].startswith("/api/v1/hermes/orbit-collect?offset="), COLLECTED)
    page.click("#cityCollect")
    page.wait_for_function("() => [...document.querySelectorAll('.toast')].some(t => t.innerText.includes('刚收过'))")
    check("刚收过再点：说一声，不打开别的", active_view(page) == "view-bookmarks" and not port_state_open(page))
    # 进城：聊天框还没开过，也在首页上开
    page.click('.city-acts [data-city="city"]')
    chat_frame(page)
    first = page.evaluate("() => [document.getElementById('portCover').hidden, portOpen(), document.activeElement.id]")
    check("「进城」：窗口立刻出来，盖子上说正在打开", first[0] is False and first[1] is True, first)
    framed = framed_page(page, halo)
    framed.evaluate("() => { const s = document.createElement('style'); s.textContent = 'h1,pre{display:none}'; document.head.append(s); }")
    framed.evaluate(PORT_JS)
    got = settled(page)
    check("框准备好后在窗口里打开城区，不切标签页", framed.evaluate("() => heard") == [["/port/city", True]] and got["open"] and got["view"] == "bookmarks" and got["mid"] and got["inert"] and not got["side"] and got["frames"] == 1, got)
    check("窗口居中、四边留着背后的首页", got["w"] == round(1280 * .94) and got["h"] == round(800 * .92) and got["over"] <= 0, got)
    page.screenshot(path=SHOTS + "/port-window-pc.png")
    # 玩到一半：框里说先不关，窗口就留着
    framed.evaluate("() => { window.busy = true; }")
    page.mouse.click(8, 400)
    page.wait_for_timeout(300)
    check("点窗口外面：请星港自己关，它没答应就不收", port_state(page)["open"] and framed.evaluate("() => heard.at(-1)") == ["leave"])
    framed.evaluate("() => { window.busy = false; }")
    page.evaluate("() => document.body.focus()")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !portOpen()")
    check("Esc：关上后回到首页，焦点回到「进城」", active_view(page) == "view-bookmarks" and page.evaluate("() => document.activeElement.dataset.city") == "city" and not page.evaluate("() => document.querySelector('.sidebar').inert"))
    with page.expect_response("**/api/city/refresh") as fresh:
        pass
    check("关上之后把星港的新样子取回来", fresh.value.status == 200, fresh.value.status)
    # 开荒：框已经在了，小一号的窗口
    page.click('.city-acts [data-city="reclaim"]')
    got = settled(page)
    check("「开荒」：同一个框，窗口小一号", framed.evaluate("() => heard.at(-1)") == ["/port/reclaim", True] and got["w"] == 980 and got["h"] == round(800 * .92) and got["frames"] == 1, got)
    framed.evaluate("() => parent.postMessage({ source: 'halowebui', type: 'port', open: false, away: true }, '*')")
    page.wait_for_function("() => currentViewName() === 'chat'")
    relay_done(page)
    check("在里面点去了别的页：收起窗口，到聊天页接着看", not port_state_open(page) and page.locator("#chatStage iframe").is_visible())
    page.click('.tab[data-view="bookmarks"]')
    relay_done(page)
    # 开不成（旧版 HaloWebUI、网络不通）：等一会儿就走老办法；等的时候能反悔
    framed.evaluate("() => { window.mute = true; }")
    page.click('.city-acts [data-city="city"]')
    page.wait_for_timeout(300)
    page.click("#portCancel")
    check("还没开就点「先不去了」：收起，留在首页", not port_state_open(page) and active_view(page) == "view-bookmarks")
    page.evaluate("() => { PORT.askMs = 500; }")
    page.click('.city-acts [data-city="city"]')
    page.wait_for_function("() => currentViewName() === 'chat'")
    framed.wait_for_function("() => heard.at(-1)[1] === false")
    check("等不到星港：切到聊天页打开同一页", framed.evaluate("() => heard.at(-1)") == ["/port/city", False] and not port_state_open(page))
    page.close()
    ctx.close()


def port_state_open(page):
    return page.evaluate("() => portOpen()")


def city_window_sizes(b, halo):
    """窗口在各种屏上：手机和折叠屏铺满，电脑居中；点得到、不溢出，深浅色和壁纸下都盖得住首页。"""
    city_snapshot()
    for name, w, h, jar in (("fold-outer", 345, 778, {}), ("phone", 390, 844, {"bh_theme": "light"}), ("fold-inner", 711, 770, {}), ("fold-wide", 770, 711, {"bh_theme": "light"}), ("tablet", 1024, 768, {}),
                            ("pc", 1440, 900, {"bh_theme": "light"}), ("pc-wall", 1440, 900, {"bh_wallpaper": "aurora"}), ("big", 2560, 1571, {})):
        touch = w < 1100
        ctx = new_context(b, w, h, mobile=touch, unlocked=True)
        ctx.add_cookies(CITY_JAR + [{"name": k, "value": v, "url": BASE} for k, v in jar.items()])
        page = ready(ctx.new_page())
        page.evaluate("() => document.querySelector('.city-acts').scrollIntoView({ block: 'center' })")
        page.click('.city-acts [data-city="city"]')
        chat_frame(page)
        page.screenshot(path=SHOTS + "/port-cover-%s.png" % name)
        framed = framed_page(page, halo)
        framed.evaluate(PORT_JS)
        got = settled(page)
        full = w < 900
        fits = (got["w"], got["h"], got["x"], got["y"]) == (w, h, 0, 0) if full else got["w"] <= w * .95 and got["h"] <= h * .93 and abs(got["x"] * 2 + got["w"] - w) <= 2 and abs(got["y"] * 2 + got["h"] - h) <= 2
        check("%s：窗口%s，盖住首页和导航" % (name, "铺满" if full else "居中"), fits and got["mid"] and not got["side"] and got["over"] <= 0, got)
        page.screenshot(path=SHOTS + "/port-window-%s.png" % name)
        y = page.evaluate("() => [scrollY, document.querySelector('.city-acts').getBoundingClientRect().top]")
        framed.evaluate("() => parent.postMessage({ source: 'halowebui', type: 'port', open: false }, '*')")
        page.wait_for_function("() => !portOpen()")
        page.wait_for_timeout(300)
        now = page.evaluate("() => [scrollY, document.querySelector('.city-acts').getBoundingClientRect().top]")
        check("%s：关上后首页停在原来的位置" % name, abs(now[1] - y[1]) <= 2 and active_view(page) == "view-bookmarks", (y, now))
        page.close()
        ctx.close()
    os.remove(os.path.join(DATA, "city.json"))


def headers(halo):
    import urllib.request
    resp = urllib.request.urlopen(BASE + "/", timeout=5)
    csp = resp.headers.get("Content-Security-Policy", "")
    check("外壳 CSP：frame-src 只放行 HaloWebUI", "frame-src 'self' " + halo + ";" in csp, csp)
    check("外壳 CSP：本站自己 frame-ancestors 'none'", csp.endswith("frame-ancestors 'none'"), csp)
    check("外壳 X-Frame-Options: DENY", resp.headers.get("X-Frame-Options") == "DENY", resp.headers.get("X-Frame-Options"))
    check("响应头里没有 Vary: Sec-Fetch-Dest（不再分两种外壳）", "Sec-Fetch-Dest" not in resp.headers.get("Vary", ""))


def no_secret(b, halo):
    """没配密钥的实例：标签页照常，框里是 HaloWebUI 首页，顶部说明「需要自己登录」。"""
    port = _free_port()
    env_backup = os.environ.pop("HUB_TRUSTED_EMBED_ADMIN_SECRET", None)
    try:
        base = start_server(port=port, data_dir=os.path.join(WORK, "data-nosecret")).rstrip("/")
    finally:
        if env_backup is not None:
            os.environ["HUB_TRUSTED_EMBED_ADMIN_SECRET"] = env_backup
    ctx = new_context(b, 1280, 800, unlocked=True, base=base)
    page = ready(ctx.new_page(), base)
    check("没配密钥：「AI 聊天」仍然出现", not tab_hidden(page, "chat"))
    page.click('.tab[data-view="chat"]')
    page.wait_for_function("() => { const f = document.querySelector('#chatStage iframe'); return !!(f && f.src); }")
    src = page.query_selector("#chatStage iframe").get_attribute("src")
    check("没配密钥：框里是 HaloWebUI 首页，不带票据", src == halo + "/?hub_entry=20261105#hub_theme=dark", src)
    page.wait_for_timeout(200)
    note = page.evaluate("() => [document.getElementById('chatNote').hidden, document.getElementById('chatNoteText').textContent]")
    check("没配密钥：顶部说明需要自己登录", note[0] is False and "HUB_TRUSTED_EMBED_ADMIN_SECRET" in note[1], note)
    page.click("#chatNoteClose")
    page.reload()
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(400)
    check("提示关掉后刷新不再弹同一条", page.evaluate("() => document.getElementById('chatNote').hidden"))
    page.close()
    ctx.close()


def main():
    t0 = time.time()
    halo = start_halo(BASE)
    # start_server() 把当前进程的环境变量带给子进程：地址与密钥只活在这里，不落盘。
    os.environ["HUB_CHAT_URL"] = halo
    os.environ["HUB_TRUSTED_EMBED_ADMIN_SECRET"] = SECRET
    os.environ.pop("HUB_PUBLIC_ORIGIN", None)
    os.environ.pop("HUB_PUBLIC_LIBRARY", None)
    os.environ.pop("GYQD_PRIVATE", None)
    start_server()
    headers(halo)
    with sync_playwright() as p:
        b = launch(p)
        for fn in (locked_visitor, admin_desktop, admin_mobile, auto_reload, task_window, city_entry, city_window_sizes, no_secret):
            if sys.argv[1:] and fn.__name__ not in sys.argv[1:]:
                continue
            print("==", fn.__name__, flush=True)
            try:
                fn(b, halo)
            except Exception as exc:
                check(fn.__name__ + " 运行完毕", False, repr(exc))
        b.close()
    failed = [r for r in RESULTS if not r["ok"]]
    print(f"\n{len(RESULTS)} checks, {len(failed)} failed, {time.time() - t0:.0f}s")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
