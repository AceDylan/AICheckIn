# -*- coding: utf-8 -*-
"""光圈接力（收藏首页 ⇄ AI 聊天 / 笔记 / 监控的过渡，halo-motion.js 的 iris，外壳 v81）的真实浏览器回归。

    python tests/browser/verify_gate.py

只有真浏览器说得清的几件事：
  - 先变暗、再换页：点下去以后首页还在，整屏暗下去只剩光圈（起点是首页时钟外的星核刻度环）；
  - 光圈飞到目的地的光圈上：进聊天落在 HaloWebUI 新对话那颗光圈上（框里报来的位置），进笔记落在星图的星核上（开着某篇笔记时是舞台中央的星光），
    回首页落回星核；然后那里亮起、照亮整屏，这时才把 enter 发进框（只发一次）；
  - 框里的应用说「好了」之前，框始终被暗幕或加载层盖着（冷进入先停在舞台中央等）；
  - 旧版 HaloWebUI 不回答光圈位置：落在舞台中央，之后不再干等；
  - 点一下 / Esc 直接收尾，点在侧栏标签上照样切过去；折叠开合立即收尾；
  - 减弱动态效果只有暗幕一淡一出；科幻特效关掉时不播，但加载层照样等就绪。

布置：一个隔离的本站实例（配了 HUB_CHAT_URL + 共享密钥、HUB_VAULT_URL + 嵌入密钥、监控与网关的地址 + 密钥），一个扮演 HaloWebUI 的假站
（/auth 按 MODE 说话：ready = 先报「验票中」过一会儿说 ready、再画出新对话的光圈并回答 beacon；form = 报「登录表单」；
silent = 一声不吭，像旧版），一个扮演 WebObsidian 的假站（/auth/hub/sso 303 到首页，首页过一会儿说 ready）。
一个扮演 CF 监控主题的假站（同样 303 到首页，首页画出星核并回答 beacon；/admin 像内置后台一样不说话）。
一个扮演 LLM 网关管理页的假站（/auth/hub/sso 记下表单字段、303 到 /admin/，过一会儿画出星核、说 ready，记下收到的主题；
像新版网关那样回答 beacon：看得见的星核报坐标，没有就 none）。
这几个假站都把收到的 enter / leave 记在页面上。
"""
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse

from common import *   # noqa: F401,F403
from common import _free_port

RESULTS = []
STAGES = {"chat": "chatStage", "vault": "vaultStage", "fleet": "fleetStage", "gateway": "gatewayStage"}
MODE = {"halo": "ready", "halo_delay": 1500, "vault_delay": 900, "fleet_delay": 900, "gateway_delay": 900, "vault_draft": ""}
GATEWAY_SSO = {}   # 假网关最近一次收到的 /auth/hub/sso 表单
ORB = {"left": "50%", "top": "34%"}   # 假 HaloWebUI 新对话光圈的位置（框内）


def check(name, ok, detail=""):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + ((" — " + str(detail)[:200]) if detail and not ok else ""), flush=True)


_FRAME_SCRIPT = """<script>
window.__enters = 0; window.__beacons = 0; window.__log = []; window.__clicks = 0;
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || (d.type !== 'enter' && d.type !== 'leave')) return;
  window.__log.push(d.type); if (d.type === 'enter') window.__enters++;
});
const post = (m) => parent.postMessage(Object.assign({ source: '%(source)s' }, m), '%(hub)s');
%(body)s
</script>"""

# 新版 HaloWebUI：ready 之后画出光圈（真站上是 data-halo-orb，这里用类名，免得被当成本站页面的选择器），并按 hub-embed.ts 的协议回答「光圈在哪」（这里不等，有就报、没有报 none）。
_HALO_ORB = """
const drawOrb = () => { const o = document.createElement('div'); o.className = 'fake-orb';
  o.style.cssText = 'position:absolute;left:%(left)s;top:%(top)s;width:88px;height:88px;margin-left:-44px;border-radius:50%%;background:radial-gradient(white,cyan 40%%,transparent 70%%)';
  document.body.append(o); };
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || d.type !== 'beacon') return;
  window.__beacons++;
  const o = document.querySelector('.fake-orb'), b = o && o.getBoundingClientRect();
  post(b ? { type: 'beacon', id: d.id, x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2), r: Math.round(b.width / 2) } : { type: 'beacon', id: d.id, none: true });
});
"""


# CF 监控主题：首页画星核（真站上由 HubCore 画，这里用类名）、ready，按 hubEmbed.ts 的协议回答。
_FLEET = """
const core = document.createElement('div'); core.className = 'fake-core';
core.style.cssText = 'position:absolute;left:50%%;top:150px;width:228px;height:228px;margin:-114px 0 0 -114px;border-radius:50%%;border:1px solid cyan';
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || d.type !== 'beacon') return;
  window.__beacons++;
  const b = core.isConnected && core.getBoundingClientRect();
  post(b ? { type: 'beacon', id: d.id, x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2), r: Math.round(b.width * 184 / 400) } : { type: 'beacon', id: d.id, none: true });
});
setTimeout(() => { document.body.append(core); post({ type: 'ready' }); }, %d);
"""


class _Peer(http.server.BaseHTTPRequestHandler):
    hub_origin = ""

    def _html(self, title, script):
        body = ('<!doctype html><meta charset="utf-8"><title>%s</title><body style="margin:0;background:white;font:14px sans-serif">'
                '<h1>%s</h1><button class="fake-btn" onclick="window.__clicks++">probe</button>%s' % (title, title, script)).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self' " + self.hub_origin)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Halo(_Peer):
    def do_GET(self):
        mode, delay = MODE["halo"], MODE["halo_delay"]
        body = {"ready": (_HALO_ORB % ORB) + "post({ type: 'auth', state: 'signing-in' }); setTimeout(() => { drawOrb(); post({ type: 'ready' }); }, %d);" % delay,
                "form": "post({ type: 'auth', state: 'form' });",
                # 线上 10-12 的样子：/auth 不报 auth（未登录拿不到 Hub 源），验完票先报 activity，应用代码到了才 ready
                "chatty": (_HALO_ORB % ORB) + "setTimeout(() => post({ type: 'activity', state: 'idle' }), 300); setTimeout(() => { drawOrb(); post({ type: 'ready' }); }, %d);" % delay,
                "silent": ""}[mode]
        self._html("halo-auth", _FRAME_SCRIPT % {"source": "halowebui", "hub": self.hub_origin, "body": body})

    def do_POST(self):   # 启动握手（probe 票）：不验票，一律回通过——和线上一样每次开框都签票
        self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        body = json.dumps({"ok": True, "frame_ancestors": ["'self'", self.hub_origin]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# 新版 WebObsidian 的草稿协议（见 index.html「笔记框里没存上的修改」）：blocked = 当前那篇存不了（保存冲突），
# 问它开别的笔记就回 save-blocked；mute-dirty = 有没存的修改、问它开笔记却不回话。两种都把收到的 open-note / flush 记下来。
_VAULT_DRAFT = """
window.__opens = 0; window.__flushes = 0;
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub') return;
  if (d.type === 'flush') window.__flushes++;
  if (d.type !== 'open-note') return;
  window.__opens++;
  if (%(blocked)s) post({ type: 'open-note', id: d.id, ok: false, reason: 'save-blocked', holding: '项目/计划.md' });
});
setTimeout(() => post({ type: 'draft', dirty: true, blocked: %(blocked)s, path: '项目/计划.md' }), %(delay)d + 50);
"""


# 新版 WebObsidian：星图的星核（右边有图例，所以偏左，不在框的正中央），按 hubBeacon.ts 的协议回答；window.__noteOpen = 开着某篇笔记，回 none。
_VAULT_CORE = """
const core = document.createElement('div'); core.className = 'fake-vault-core';
core.style.cssText = 'position:absolute;left:calc(50%% - 101px);top:46%%;width:280px;height:280px;margin:-140px 0 0 -140px;border-radius:50%%;border:1px dashed blue;pointer-events:none';
document.body.append(core);
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || d.type !== 'beacon') return;
  window.__beacons++;
  const b = core.getBoundingClientRect();
  post(b.width && !window.__noteOpen ? { type: 'beacon', id: d.id, x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2), r: Math.round(b.width / 2) } : { type: 'beacon', id: d.id, none: true });
});
setTimeout(() => post({ type: 'ready' }), %d);
"""


class _Vault(_Peer):
    def do_GET(self):
        body = _VAULT_CORE % MODE["vault_delay"]
        if MODE["vault_draft"]:
            body += _VAULT_DRAFT % {"blocked": "true" if MODE["vault_draft"] == "blocked" else "false", "delay": MODE["vault_delay"]}
        self._html("vault-home", _FRAME_SCRIPT % {"source": "webobsidian", "hub": self.hub_origin, "body": body})

    def do_POST(self):   # /auth/hub/sso：不验票，直接 303 到首页（验票由 WebObsidian 自己的测试负责）
        self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()


class _Fleet(_Vault):
    def do_GET(self):
        if self.path.startswith("/admin"):   # 内置后台不是主题：不说 ready，也不回答 beacon
            self._html("fleet-admin", "<script>window.__enters = 0;</script>")
            return
        self._html("fleet-home", _FRAME_SCRIPT % {"source": "cfsm", "hub": self.hub_origin, "body": _FLEET % MODE["fleet_delay"]})


# LLM 网关管理页：记下落地地址的 # 和之后收到的 theme，过一会儿画出概览页的星核、说 ready。左上角有个品牌小图标（真站上的干扰项：
# 旧版把它当光圈报回来）。按新版网关的规则回答 beacon：只报看得见的星核（r 就是圆的半径），没有就 none。
# window.__beaconOverride 有值时照它回（模拟报来框外 / 屏幕外的坐标）。
_GATEWAY = """
window.__hash = location.hash; window.__themes = [];
addEventListener('message', e => { const d = e.data; if (d && d.source === 'hub' && d.type === 'theme') window.__themes.push(d.theme); });
const brand = document.createElement('div'); brand.className = 'fake-brand';
brand.style.cssText = 'position:absolute;left:12px;top:12px;width:28px;height:28px;border-radius:50%%;background:cyan';
document.body.append(brand);
const core = document.createElement('div'); core.className = 'fake-gw-core';
core.style.cssText = 'position:absolute;left:50%%;top:260px;width:240px;height:240px;margin:-120px 0 0 -120px;border-radius:50%%;border:1px solid cyan';
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || d.type !== 'beacon') return;
  window.__beacons++;
  if (window.__beaconOverride) { post(Object.assign({ type: 'beacon', id: d.id }, window.__beaconOverride)); return; }
  const b = core.isConnected && core.getBoundingClientRect();
  const seen = b && b.bottom > 0 && b.right > 0 && b.top < innerHeight && b.left < innerWidth;
  post(seen ? { type: 'beacon', id: d.id, x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2), r: Math.round(b.width / 2) } : { type: 'beacon', id: d.id, none: true });
});
setTimeout(() => { document.body.append(core); post({ type: 'ready' }); }, %d);
"""


class _Gateway(_Peer):
    def do_GET(self):
        self._html("gateway-admin", _FRAME_SCRIPT % {"source": "llmgateway", "hub": self.hub_origin, "body": _GATEWAY % MODE["gateway_delay"]})

    def do_POST(self):   # /auth/hub/sso：记下字段（验票由网关自己的测试负责），303 到 to 指的 /admin/
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0)).decode("utf-8")
        fields = dict(urllib.parse.parse_qsl(raw))
        GATEWAY_SSO.clear()
        GATEWAY_SSO.update(path=self.path, origin=self.headers.get("Origin", ""), to=fields.get("to", ""),
                           ticket=fields.get("ticket", ""))
        self.send_response(303)
        self.send_header("Location", "/admin/")
        self.send_header("Content-Length", "0")
        self.end_headers()


def start_peer(handler, hub_origin):
    handler.hub_origin = hub_origin
    server = http.server.ThreadingHTTPServer(("127.0.0.1", _free_port()), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % server.server_address[1]


def open_hub(b, w, h, mobile=False, cookies=None, **kw):
    ctx = new_context(b, w, h, mobile=mobile, **kw)
    jar = {"bh_theme": "dark", "bh_wallpaper": "starcore"}
    jar.update(cookies or {})
    ctx.add_cookies([{"name": k, "value": v, "url": BASE} for k, v in jar.items()])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/")
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    page.wait_for_timeout(700)
    page.evaluate("""() => { window.__readyAt = 0; addEventListener('message', e => {
        const d = e.data; if (d && (d.type === 'ready' || (d.type === 'auth' && d.state === 'form')) && !window.__readyAt) window.__readyAt = performance.now(); }); }""")
    return ctx, page, errors


# 点下去之前挂上：每 30ms 记一帧——接力层在不在、类名、暗幕不透明度、光圈圆心与大小、当前是哪一页、加载层盖没盖着。
WATCH = """([loadingId]) => {
  const loading = document.getElementById(loadingId);
  window.__w = { t0: performance.now(), out: [], classes: new Set(), lines: new Set(), end: 0 };
  const tick = () => {
    const w = window.__w, ir = document.querySelector('.hub-iris');
    const view = (document.querySelector('.view.active') || { id: '' }).id.replace('view-', '');
    let ring = null, veil = 0, hole = '';
    if (ir) {
      ir.className.split(' ').forEach(c => w.classes.add(c));
      ir.querySelectorAll('.hub-iris__hud b, .hub-iris__hud p span').forEach(el => w.lines.add(el.textContent));   // 读数只留最近三行：攒下见过的每一行
      const el = ir.querySelector('.hub-iris__ring'), b = el.getBoundingClientRect(), m = new DOMMatrix(getComputedStyle(el).transform);
      ring = [Math.round(b.left + b.width / 2), Math.round(b.top + b.height / 2), Math.round(b.width), Math.hypot(m.a, m.b)];   // 最后一项：缩放（飞行时带旋转，宽度量不准大小）
      const v = ir.querySelector('.hub-iris__veil');
      veil = parseFloat(getComputedStyle(v).opacity); hole = v.style.getPropertyValue('--ir');
    }
    w.out.push({ t: performance.now() - w.t0, on: !!ir, cls: ir ? ir.className : '', veil, hole, ring, view, loading: !loading.hidden });
    if (!ir && w.out.length > 10 && w.out[w.out.length - 2].on) { w.end = performance.now() - w.t0; return; }
    if (performance.now() - w.t0 < 12000) setTimeout(tick, 30);
  };
  tick();
}"""


def watch(page, view, click=None, limit=9000):
    loading = {"chat": "chatLoading", "fleet": "fleetLoading", "gateway": "gatewayLoading"}.get(view, "vaultLoading")
    page.evaluate(WATCH, [loading])
    page.click(click or '.tab[data-view="%s"]' % view)
    t0 = time.time()
    while time.time() - t0 < limit / 1000:
        page.wait_for_timeout(120)
        if page.evaluate("() => window.__w.end > 0"):
            break
    w = page.evaluate("() => ({ ...window.__w, classes: [...window.__w.classes], lines: [...window.__w.lines].join(' | '), readyAt: window.__readyAt ? window.__readyAt - window.__w.t0 : 0 })")
    return w


def reactor_center(page):
    return page.evaluate("""() => { const r = document.querySelector('.home-hero .hub-reactor').getBoundingClientRect();
        return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]; }""")


def orb_center(page, halo):
    frame = peer_frame(page, halo)
    fb = page.evaluate("() => { const b = document.querySelector('#chatStage iframe').getBoundingClientRect(); return [b.left, b.top]; }")
    ob = frame.evaluate("() => { const b = document.querySelector('.fake-orb').getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }")
    return [round(fb[0] + ob[0]), round(fb[1] + ob[1])]


def stage_center(page, view):
    return page.evaluate("""(id) => { const b = document.getElementById(id).getBoundingClientRect();
        return [Math.round(b.left + b.width / 2), Math.round(b.top + b.height / 2)]; }""", STAGES.get(view, "vaultStage"))


def near(a, b, tol=6):
    return a is not None and b is not None and abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def first(w, pred):
    return next((s for s in w["out"] if pred(s)), None)


def landing(w):
    """点亮（is-flare）前最后一帧光圈的圆心：光圈落在哪。"""
    before = [s for s in w["out"] if s["on"] and "is-flare" not in s["cls"] and s["ring"]]
    flare = first(w, lambda s: "is-flare" in s["cls"])
    return (before[-1]["ring"] if before else None), flare


def covered_until_ready(w):
    """就绪（ready / 登录表单）之前的每一帧，舞台要么被暗幕（基本不透明）盖着，要么被加载层盖着。"""
    ready = w["readyAt"]
    after_switch = [s for s in w["out"] if s["view"] in STAGES]
    bare = [s for s in after_switch if (not ready or s["t"] < ready) and not (s["on"] and s["veil"] > .85) and not s["loading"]]
    return ready > 0 and not bare, {"readyAt": round(ready), "bare": bare[:2]}


def peer_frame(page, origin):
    for frame in page.frames:
        if frame is not page.main_frame and frame.url.startswith(origin):
            return frame
    return None


def gone(page):
    return page.evaluate("() => !document.querySelector('.hub-iris')")


def desktop(b, halo, vault):
    MODE.update(halo="ready", halo_delay=1500)
    ctx, page, errors = open_hub(b, 1440, 900)
    home = reactor_center(page)
    w = watch(page, "chat")
    early = first(w, lambda s: s["on"] and 0 < s["veil"] < .95)
    check("电脑·进聊天：先暗下去、页面还没换（首页还在）", early is not None and early["view"] == "bookmarks", early)
    start = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("电脑·进聊天：光圈从首页的星核刻度环出发", start is not None and near(start["ring"], home), (start and start["ring"], home))
    dark = first(w, lambda s: s["view"] == "chat")
    check("电脑·进聊天：全暗时才换页", dark is not None and dark["on"] and dark["veil"] > .95, dark)
    ok, detail = covered_until_ready(w)
    check("电脑·冷进入：HaloWebUI 说 ready 之前框一直被暗幕或加载层盖着", ok, detail)
    waiting = first(w, lambda s: "is-waiting" in s["cls"])
    check("电脑·冷进入：先停在舞台中央等", waiting is not None and near(waiting["ring"], stage_center(page, "chat"), 8), (waiting and waiting["ring"], stage_center(page, "chat")))
    for text in ("HALO · WEBUI", "签发通行票据", "接入 HaloWebUI", "验证通行票据"):
        check("电脑·冷进入：等的时候读数里有「%s」" % text, text in w["lines"], w["lines"])
    land, flare = landing(w)
    orb = orb_center(page, halo)
    check("电脑·进聊天：光圈落在 HaloWebUI 新对话的光圈上", near(land, orb), (land, orb))
    check("电脑·进聊天：落点亮起（点亮）后照亮整屏，层删干净", flare is not None and gone(page) and w["end"] > 0, w["classes"])
    check("电脑·进聊天：照亮仍是孔扩到整屏", len({s["hole"] for s in w["out"] if s["on"] and "is-flare" in s["cls"]}) > 3)
    took = w["end"] - w["readyAt"]
    check("电脑·冷进入：就绪后约两秒半内收尾（不太快也不拖）", 1200 < took < 3200, round(took))
    check("电脑·冷进入：加载层撤掉", page.evaluate("() => document.getElementById('chatLoading').hidden"))
    frame = peer_frame(page, halo)
    check("电脑·冷进入：点亮时把 enter 发进框（只发一次）", frame is not None and frame.evaluate("() => window.__enters") == 1, frame and frame.evaluate("() => window.__enters"))

    # 回收藏库：暗下去只留 HaloWebUI 的光圈 → 飞回星核 → 点亮
    w = watch(page, "bookmarks")
    early = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("回首页：先暗下去、聊天页还在，光圈从 HaloWebUI 的光圈出发", early is not None and early["view"] == "chat" and near(early["ring"], orb), (early, orb))
    land, flare = landing(w)
    home = reactor_center(page)
    check("回首页：光圈落回星核刻度环", near(land, home), (land, home))
    check("回首页：点亮后照亮整屏、层删干净", flare is not None and gone(page) and page.evaluate("() => document.getElementById('view-bookmarks').classList.contains('active')"))
    took = w["end"]
    check("回首页：全程约两到三秒半（无头软件渲染偏慢，放宽到四秒）", 1800 < took < 4000, round(took))

    w = watch(page, "chat")
    check("电脑·热进入：不停在中央等", not any("is-waiting" in s["cls"] for s in w["out"]), w["classes"])
    land, flare = landing(w)
    check("电脑·热进入：直接落在 HaloWebUI 的光圈上", near(land, orb_center(page, halo)), (land, orb_center(page, halo)))
    check("电脑·热进入：两到三秒半收尾（同上，放宽到四秒）", 1800 < w["end"] < 4000, round(w["end"]))
    check("电脑·热进入：框又收到一次 enter", frame.evaluate("() => window.__enters") == 2, frame.evaluate("() => window.__enters"))
    check("电脑·热进入：没有横向溢出", page.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"))
    check("电脑：页面没有脚本错误", not errors, errors[:3])
    ctx.close()


def skip_and_old(b, halo, vault):
    MODE.update(halo="silent")
    ctx, page, errors = open_hub(b, 1440, 900)
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(2600)
    check("旧版 HaloWebUI（不说话）：停在中央等", page.evaluate("() => !!document.querySelector('.hub-iris.is-waiting')"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    check("Esc 直接收尾（层收掉，加载层接着盖着框）", gone(page) and not page.evaluate("() => document.getElementById('chatLoading').hidden"))
    page.wait_for_timeout(3000)
    check("签了票、不说话的框：load 后 3 秒加载层仍盖着（不露出验票中的 /auth 页）", not page.evaluate("() => document.getElementById('chatLoading').hidden"))
    page.wait_for_timeout(9000)
    check("签了票、不说话的框：12 秒兜底撤掉加载层", page.evaluate("() => document.getElementById('chatLoading').hidden"))
    frame = peer_frame(page, halo)
    check("旧版 HaloWebUI：就绪时把 enter 发进框", frame is not None and frame.evaluate("() => window.__enters") >= 1)
    # 旧版不回答光圈位置：回首页从舞台中央出发；问过一次没回音，这张框之后不再问（不干等）
    mid = stage_center(page, "chat")
    w = watch(page, "bookmarks")
    early = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("旧版：回首页从舞台中央出发", early is not None and near(early["ring"], mid, 8), (early, mid))
    t0 = time.time()
    w = watch(page, "chat")
    check("旧版：之后不再干等光圈位置（热进入照常收尾）", w["end"] > 0 and w["end"] < 4000, round(w["end"]))
    ctx.close()

    MODE.update(halo="chatty", halo_delay=4600)
    ctx, page, errors = open_hub(b, 1440, 900)
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(4000)
    check("签了票、没报 auth 的框：load 后过了 3 秒也还盖着（不露出 /auth 登录页）",
          page.evaluate("() => !!document.querySelector('.hub-iris.is-waiting') && !document.getElementById('chatLoading').hidden"))
    page.wait_for_timeout(4000)
    check("签了票的框：ready 到了才撤加载层、接力播完", gone(page) and page.evaluate("() => document.getElementById('chatLoading').hidden"))
    ctx.close()

    MODE.update(halo="ready", halo_delay=800)
    ctx, page, errors = open_hub(b, 1440, 900)
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(250)
    page.mouse.click(720, 450)
    page.wait_for_timeout(100)
    check("点一下直接收尾：该换的页先换上", gone(page) and page.evaluate("() => document.getElementById('view-chat').classList.contains('active')"))
    page.wait_for_timeout(1500)
    page.click('.tab[data-view="bookmarks"]')
    page.wait_for_timeout(300)
    box = page.evaluate("() => { const b = document.querySelector('.tab[data-view=\"settings\"]').getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }")
    page.mouse.click(box[0], box[1])
    page.wait_for_timeout(900)   # 切到系统设置走 View Transition，无头软件渲染要几百毫秒
    check("播的时候点在侧栏标签上：收尾并切过去（系统设置）", gone(page) and page.evaluate("() => document.getElementById('view-settings').classList.contains('active')"))
    check("点击收尾：页面没有脚本错误", not errors, errors[:3])
    ctx.close()

    MODE.update(halo="form")
    ctx, page, errors = open_hub(b, 1440, 900)
    w = watch(page, "chat")
    check("免登录没接通（框里是登录表单）：变警示色、读数写明，照亮后露出登录页",
          "is-fail" in w["classes"] and "需要登录" in w["lines"] and page.evaluate("() => document.getElementById('chatLoading').hidden") and gone(page), (w["classes"], w["lines"]))
    ctx.close()


def touch_and_fold(b, halo, vault):
    # 折叠屏内屏：近正方形、触屏、宽度 > 760（侧栏在左边）
    MODE.update(halo="ready", halo_delay=1200)
    ctx, page, errors = open_hub(b, 880, 812, mobile=True)
    w = watch(page, "chat")
    ok, detail = covered_until_ready(w)
    check("内屏（触屏宽）：就绪前一直盖着", ok, detail)
    check("内屏：触屏档（不是电脑档），播完整", {"is-touch", "is-flare"} <= set(w["classes"]) and "is-desk" not in w["classes"] and gone(page), w["classes"])
    land, _ = landing(w)
    check("内屏：落在 HaloWebUI 的光圈上", near(land, orb_center(page, halo)), (land, orb_center(page, halo)))
    # 10-12 Fold6 内屏录屏：照亮时暗幕一块块消失又出现——整屏渐变每帧改孔要整屏重画，框里的应用同时在入场，显存顶满丢图块。
    lit = [s for s in w["out"] if s["on"] and "is-flare" in s["cls"]]
    holes = {s["hole"] for s in lit}
    check("内屏：点亮后暗幕的孔不再逐帧改（不整屏重画）", len(lit) > 3 and len(holes) == 1, sorted(holes)[:6])
    check("内屏：照亮是暗幕淡出", any(s["veil"] < .5 for s in lit), [round(s["veil"], 2) for s in lit][-6:])
    blend = page.evaluate("() => { const o = document.createElement('div'); o.className = 'hub-iris is-touch'; o.innerHTML = '<i class=\"hub-iris__bloom\"></i>';"
                          " document.body.append(o); const m = getComputedStyle(o.firstChild).mixBlendMode; o.remove(); return m; }")
    check("内屏：辉光不用滤色叠加", blend == "normal", blend)
    filt = page.evaluate("""async () => { document.querySelector('.tab[data-view="bookmarks"]').click(); await new Promise(r => setTimeout(r, 200));
        const a = document.querySelector('.hub-iris .hub-reactor__arcs'); return a ? getComputedStyle(a).filter : null; }""")
    check("内屏：飞的那一圈不带滤镜光晕", filt == "none", filt)
    page.wait_for_timeout(3500)
    check("内屏：没有横向溢出", page.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"))
    check("内屏：页面没有脚本错误", not errors, errors[:3])
    ctx.close()

    # 外屏：窄竖屏，侧栏变底部标签栏；没有反应堆，光圈从时钟外亮起
    MODE.update(halo="ready", halo_delay=1200)
    ctx, page, errors = open_hub(b, 400, 880, mobile=True)
    clock = page.evaluate("() => { const b = document.getElementById('heroClock').getBoundingClientRect(); return [Math.round(b.left + b.width / 2), Math.round(b.top + b.height / 2)]; }")
    w = watch(page, "chat")
    start = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("外屏：光圈从时钟外亮起", start is not None and near(start["ring"], clock, 8) and "is-narrow" in w["classes"], (start and start["ring"], clock))
    land, flare = landing(w)
    check("外屏：落在 HaloWebUI 的光圈上、播完整", near(land, orb_center(page, halo)) and flare is not None and gone(page), (land, orb_center(page, halo)))
    check("外屏：照亮仍是孔扩到整屏", len({s["hole"] for s in w["out"] if s["on"] and "is-flare" in s["cls"]}) > 3)
    check("外屏：没有横向溢出", page.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"))
    ctx.close()

    # 折叠 / 展开：播到一半宽度档位变了 → 立即收尾
    MODE.update(halo="ready", halo_delay=4000)
    ctx, page, errors = open_hub(b, 880, 812, mobile=True)
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(1200)
    page.set_viewport_size({"width": 400, "height": 880})
    page.wait_for_timeout(250)
    check("折叠（内屏 → 外屏）：正在播的立即收尾", gone(page) and page.evaluate("() => document.getElementById('view-chat').classList.contains('active')"))
    check("折叠：加载层仍然盖着（框里还没好）", not page.evaluate("() => document.getElementById('chatLoading').hidden"))
    page.wait_for_timeout(3600)
    check("折叠：就绪后加载层撤掉", page.evaluate("() => document.getElementById('chatLoading').hidden"))
    check("折叠：页面没有脚本错误", not errors, errors[:3])
    ctx.close()


def prefs(b, halo, vault):
    MODE.update(halo="ready", halo_delay=1200)
    ctx, page, errors = open_hub(b, 1440, 900, reduced_motion="reduce")
    w = watch(page, "chat")
    check("减弱动态效果：只有暗幕（静止档，不飞、不点亮）", "is-still" in w["classes"] and "is-flare" not in w["classes"]
          and page.evaluate("() => true"), w["classes"])
    ok, detail = covered_until_ready(w)
    check("减弱动态效果：就绪前一直盖着", ok, detail)
    check("减弱动态效果：就绪后暗幕淡出、加载层撤掉", gone(page) and page.evaluate("() => document.getElementById('chatLoading').hidden"))
    ctx.close()

    ctx, page, errors = open_hub(b, 1440, 900, cookies={"bh_scifi": "off"})
    w = watch(page, "chat", limit=4000)
    ok, detail = covered_until_ready(w)
    check("科幻特效关：没有接力", not w["classes"], w["classes"])
    page.wait_for_timeout(1500)
    check("科幻特效关：加载层照样等 HaloWebUI 说 ready 才撤", page.evaluate("() => document.getElementById('chatLoading').hidden"))
    frame = peer_frame(page, halo)
    check("科幻特效关：就绪时直接把 enter 发进框", frame is not None and frame.evaluate("() => window.__enters") == 1)
    ctx.close()


def vault_entry(b, halo, vault):
    MODE.update(vault_delay=900, halo="ready", halo_delay=800)
    ctx, page, errors = open_hub(b, 1440, 900)
    w = watch(page, "vault")
    ok, detail = covered_until_ready(w)
    check("笔记·冷进入：WebObsidian 说 ready 之前一直盖着", ok, detail)
    land, flare = landing(w)
    core = vault_core(page, vault)
    check("笔记：光圈落在星图的星核上，刻度环和星核的环叠上", ring_matches(land, core) and "is-star" not in (flare or {}).get("cls", "is-star"), (land, core, flare and flare["cls"]))
    for text in ("NEURAL · VAULT", "签发通行证", "解锁笔记库"):
        check("笔记·冷进入：读数里有「%s」" % text, text in w["lines"], w["lines"])
    frame = peer_frame(page, vault)
    check("笔记：点亮时把 enter 发进框", frame is not None and frame.evaluate("() => window.__enters") == 1, frame and frame.evaluate("() => window.__enters"))
    # 回首页：从星图的星核出发，落回首页的星核
    w = watch(page, "bookmarks")
    early = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("笔记 → 首页：从星图的星核出发", early is not None and early["view"] == "vault" and near(early["ring"], core, 8), (early, core))
    land, _ = landing(w)
    check("笔记 → 首页：落回星核", near(land, reactor_center(page)), (land, reactor_center(page)))
    # 开着某篇笔记：框里没有光圈，落在舞台中央的星光上
    frame.evaluate("() => { window.__noteOpen = true; }")
    w = watch(page, "vault")
    land, flare = landing(w)
    check("笔记（开着某篇）：光圈落在舞台中央、点亮的是星光（十字星芒）", near(land, stage_center(page, "vault"), 8) and "is-star" in (flare or {}).get("cls", ""), (land, stage_center(page, "vault"), flare and flare["cls"]))
    page.click('.tab[data-view="bookmarks"]')
    settled(page)
    # 笔记 → 聊天：只有一层
    page.click('.tab[data-view="vault"]')
    page.wait_for_timeout(3600)
    page.click('.tab[data-view="chat"]')
    page.wait_for_timeout(300)
    check("笔记 → 聊天：只有一层接力", page.evaluate("() => document.querySelectorAll('.hub-iris').length === 1"))
    page.wait_for_timeout(4000)
    check("笔记 → 聊天：播完删干净", gone(page))
    check("笔记：每次进来框都收到一次 enter（热进入）", frame.evaluate("() => window.__enters") == 3, frame.evaluate("() => window.__enters"))
    check("笔记：页面没有脚本错误", not errors, errors[:3])
    ctx.close()


def vault_draft(b, halo, vault):
    """框里那篇有没存上的修改时，Hub 不能换框（换了草稿就没了）：对面回 save-blocked、或干脆不回话都一样。"""
    for mode, label, wait in (("blocked", "保存冲突（save-blocked）", 500), ("mute-dirty", "没回话且有草稿", 3000)):
        MODE.update(vault_delay=500, vault_draft=mode)
        ctx, page, errors = open_hub(b, 1440, 900)
        page.click('.tab[data-view="vault"]')
        settled(page)
        page.wait_for_timeout(500)
        names = page.evaluate("() => [...document.querySelectorAll('#vaultStage iframe')].map(f => f.name)")
        page.evaluate("() => openVaultNote('项目/另一篇.md')")
        page.wait_for_timeout(wait)
        after = page.evaluate("() => [...document.querySelectorAll('#vaultStage iframe')].map(f => f.name)")
        check("笔记·%s：框没被换（草稿还在原来那张框里）" % label, len(names) == 1 and after == names, (names, after))
        frame = peer_frame(page, vault)
        check("笔记·%s：对面确实收到了开笔记的请求" % label, frame is not None and frame.evaluate("() => window.__opens") == 1)
        note = page.evaluate("""() => { const n = document.getElementById('vaultNote'), b = n.getBoundingClientRect();
            return { text: n.hidden ? '' : n.textContent.trim(), h: b.height, view: document.querySelector('.view.active').id }; }""")
        check("笔记·%s：留在笔记页、出现「切换未完成」提示条，点名那一篇" % label,
              note["view"] == "view-vault" and note["h"] > 20 and "切换未完成" in note["text"] and "《计划》" in note["text"], note)
        if mode == "blocked":
            page.click("#vaultNoteRetry")
            page.wait_for_timeout(400)
            check("笔记·保存冲突：点「重试」再问一次、仍不换框", frame.evaluate("() => window.__opens") == 2
                  and page.evaluate("() => [...document.querySelectorAll('#vaultStage iframe')].map(f => f.name)") == names)
        check("笔记·%s：页面没有脚本错误" % label, not errors, errors[:3])
        ctx.close()
    MODE.update(vault_draft="")


# 点一个标签，到「目标页能点」为止的耗时：目标页成了当前页、舞台中央点下去落在目标框上（没有层挡着）。
# 同时记下这一路上出现过热切换层还是光圈接力层，以及层全部拆干净的时刻。
HOT_PROBE = """([view, stageId]) => new Promise(resolve => {
  const tab = document.querySelector('.tab[data-view="' + view + '"]'), stage = document.getElementById(stageId);
  const t0 = performance.now(); let operable = 0, sawHot = false, sawIris = false;
  tab.click();
  const tick = () => {
    const now = performance.now();
    sawHot = sawHot || !!document.querySelector('.hub-hot'); sawIris = sawIris || !!document.querySelector('.hub-iris');
    const active = document.querySelector('.view.active');
    if (!operable && active && active.id === 'view-' + view) {
      const b = stage.getBoundingClientRect(), hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
      if (hit && hit.tagName === 'IFRAME' && stage.contains(hit)) operable = now - t0;
    }
    const clear = !document.querySelector('.hub-hot') && !document.querySelector('.hub-iris');
    if ((operable && clear) || now - t0 > 6000) resolve({ operable: Math.round(operable), end: Math.round(now - t0), sawHot, sawIris });
    else requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})"""


def probe(page, view):
    return page.evaluate(HOT_PROBE, [view, STAGES[view]])


def frame_log(page, origin):
    frame = peer_frame(page, origin)
    return frame.evaluate("() => window.__log.slice()") if frame else None


def frame_clickable(page, origin):
    """框里的按钮点得动：真鼠标点在它上面，框里的计数加一（没有层挡着、框是可见的那张）。"""
    frame = peer_frame(page, origin)
    if frame is None:
        return False
    before = frame.evaluate("() => window.__clicks")
    try:
        frame.click(".fake-btn", timeout=1500)
    except Exception:
        return False
    return frame.evaluate("() => window.__clicks") == before + 1


def median(values):
    values = sorted(values)
    return values[len(values) // 2] if values else None


def hot_switch(b, halo, vault, fleet):
    """框 ⇄ 框热切换（外壳 v94）：两个框都就绪时只闪断一下（150–250ms 可操作），冷进入 / 从首页进仍是完整接力；
    快速往返以后状态一致：只有一页显示、层拆干净、框里点得动，监控框收到的最后一条与它可不可见一致。"""
    peers = {"chat": halo, "vault": vault, "fleet": fleet}
    for label, w, h, mobile in (("电脑", 1440, 900, False), ("折叠屏内屏（触屏）", 771, 835, True)):
        MODE.update(halo="ready", halo_delay=700, vault_delay=500, fleet_delay=500, vault_draft="")
        ctx, page, errors = open_hub(b, w, h, mobile=mobile)
        # 冷进入：首页 → 聊天，聊天 → 笔记（笔记框还没开），笔记 → 监控（监控框还没开）：都还是完整的光圈接力
        cold = [probe(page, v) for v in ("chat", "vault", "fleet")]
        check("%s·冷进入（首页 → 聊天、框 → 还没开的框）：仍是完整光圈接力，不走热切换" % label,
              all(r["sawIris"] and not r["sawHot"] and r["end"] > 1500 for r in cold), cold)
        tier = page.evaluate("() => { const o = document.createElement('div'); document.body.append(o); o.remove(); return matchMedia('(hover: none) and (pointer: coarse)').matches; }")
        check("%s·触屏判定与预期一致" % label, tier == mobile, tier)
        # 热切换：三个框都就绪后在框之间来回切
        runs, route = [], ["vault", "chat", "fleet", "chat", "vault", "fleet", "vault", "chat", "fleet"]
        bad_seq = []
        for i, view in enumerate(route):
            before = len(frame_log(page, fleet) or [])
            r = probe(page, view)
            page.wait_for_timeout(60)
            runs.append(r)
            came_from = "fleet" if i == 0 else route[i - 1]   # 冷进入最后停在监控
            # 回到监控：恰好一条 enter；离开监控：恰好一条 leave；和监控无关的切换：监控框什么也不收
            want = ["enter"] if view == "fleet" else ["leave"] if came_from == "fleet" else []
            got = (frame_log(page, fleet) or [])[before:]
            if got != want:
                bad_seq.append((came_from, view, got))
        times = [r["operable"] for r in runs]
        ends = [r["end"] for r in runs]
        print("   %s 热切换：点击 → 可操作 中位 %sms（%s），层拆完 中位 %sms" % (label, median(times), times, median(ends)), flush=True)
        check("%s·热切换：每次都走热切换层、没有光圈接力" % label, all(r["sawHot"] and not r["sawIris"] for r in runs), runs)
        check("%s·热切换：点击到可操作中位数 ≤ 400ms（目标 150–250ms，共享小机器放宽）" % label, median(times) is not None and 0 < median(times) <= 400, times)
        check("%s·热切换：层在 600ms 内拆干净（中位）" % label, median(ends) <= 600, ends)
        check("%s·热切换：离开监控恰好一条 leave、回到监控恰好一条 enter" % label, not bad_seq, bad_seq)
        check("%s·热切换：切完马上能点框里的东西" % label, frame_clickable(page, peers[route[-1]]))

        # 光环从目的框的光圈上扩开：笔记的星核；开着某篇笔记时是舞台中央
        ring = page.evaluate(HOT_RING, "vault")
        check("%s·热切换进笔记：光环的圆心就是星核" % label, near(ring, vault_core(page, vault), 3), (ring, vault_core(page, vault)))
        peer_frame(page, vault).evaluate("() => { window.__noteOpen = true; }")
        page.evaluate(HOT_RING, "chat")
        ring = page.evaluate(HOT_RING, "vault")
        check("%s·热切换进笔记（开着某篇）：光环在舞台中央" % label, near(ring, stage_center(page, "vault"), 8), (ring, stage_center(page, "vault")))
        ring = page.evaluate(HOT_RING, "fleet")
        check("%s·热切换进监控：光环的圆心就是监控的星核" % label, near(ring, fleet_core(page, fleet), 3), (ring, fleet_core(page, fleet)))

        # 快速往返：过渡没播完就再点（快速取消），最后停在监控 / 停在笔记
        for final, path in (("fleet", ["vault", "chat", "fleet", "vault", "fleet"]), ("vault", ["chat", "fleet", "chat", "fleet", "vault"])):
            page.evaluate("""async (path) => { for (const v of path) { document.querySelector('.tab[data-view="' + v + '"]').click(); await new Promise(r => setTimeout(r, 35)); } }""", path)
            page.wait_for_timeout(450)
            state = page.evaluate("""() => ({ active: [...document.querySelectorAll('.view.active')].map(v => v.id),
                layers: document.querySelectorAll('.hub-hot, .hub-iris').length })""")
            check("%s·快速往返停在%s：只有这一页显示、层拆干净" % (label, final), state == {"active": ["view-" + final], "layers": 0}, state)
            check("%s·快速往返停在%s：马上能点框里的东西" % (label, final), frame_clickable(page, peers[final]))
            last = (frame_log(page, fleet) or [None])[-1]
            check("%s·快速往返停在%s：监控框最后收到的是 %s" % (label, final, "enter" if final == "fleet" else "leave"),
                  last == ("enter" if final == "fleet" else "leave"), frame_log(page, fleet)[-6:])
            if final != "fleet":
                check("%s·快速往返停在%s：可见的框最后收到的是 enter" % (label, final), (frame_log(page, peers[final]) or [None])[-1] == "enter")
        # 回首页、再从首页进一个已就绪的框：仍是完整接力（招牌动作不动）
        page.click('.tab[data-view="bookmarks"]')
        settled(page)
        r = probe(page, "chat")
        check("%s·从首页进已就绪的框：仍是完整光圈接力" % label, r["sawIris"] and not r["sawHot"] and r["end"] > 1500, r)
        check("%s·热切换：页面没有脚本错误" % label, not errors, errors[:3])
        ctx.close()

    # 减弱动态效果：框 ⇄ 框直接切，不起任何层
    MODE.update(halo="ready", halo_delay=700, vault_delay=500)
    ctx, page, errors = open_hub(b, 1440, 900, reduced_motion="reduce")
    for v in ("chat", "vault"):
        probe(page, v)
    r = probe(page, "chat")
    check("减弱动态效果·框 ⇄ 框：直接切（没有热切换层也没有接力层），马上可操作", not r["sawHot"] and not r["sawIris"] and 0 < r["operable"] <= 400, r)
    ctx.close()


def vault_core(page, vault):
    frame = peer_frame(page, vault)
    fb = page.evaluate("() => { const b = document.querySelector('#vaultStage iframe').getBoundingClientRect(); return [b.left, b.top]; }")
    cb = frame.evaluate("() => { const b = document.querySelector('.fake-vault-core').getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2, b.width]; }")
    return [round(fb[0] + cb[0]), round(fb[1] + cb[1]), cb[2]]


# 热切换：光环开始放大以后的圆心（按有没有在放动画判断，软件渲染掉帧也不会漏）。
HOT_RING = """(view) => new Promise((resolve) => {
  const t0 = performance.now(); let spot = null;
  document.querySelector('.tab[data-view="' + view + '"]').click();
  const tick = () => {
    const ring = document.querySelector('.hub-hot__ring');
    if (ring && ring.getAnimations().length) { const b = ring.getBoundingClientRect(); spot = [b.left + b.width / 2, b.top + b.height / 2]; }
    if ((spot && !ring) || performance.now() - t0 > 2000) resolve(spot); else setTimeout(tick, 8);
  };
  tick();
})"""


def fleet_core(page, fleet):
    frame = peer_frame(page, fleet)
    fb = page.evaluate("() => { const b = document.querySelector('#fleetStage iframe').getBoundingClientRect(); return [b.left, b.top]; }")
    cb = frame.evaluate("() => { const b = document.querySelector('.fake-core').getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2, b.width * 184 / 400]; }")
    return [round(fb[0] + cb[0]), round(fb[1] + cb[1]), cb[2] * 2]


def gateway_spots(page, gateway):
    """网关框里的星核（[x, y, 刻度环直径]，网关报的 r 就是圆的半径）和左上角品牌小图标的圆心，换成本页坐标。"""
    frame = peer_frame(page, gateway)
    fb = page.evaluate("() => { const b = document.querySelector('#gatewayStage iframe').getBoundingClientRect(); return [b.left, b.top]; }")
    cb, ib = frame.evaluate("""() => [document.querySelector('.fake-gw-core'), document.querySelector('.fake-brand')].map(el => {
        const b = el.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2, b.width]; })""")
    return [round(fb[0] + cb[0]), round(fb[1] + cb[1]), cb[2]], [round(fb[0] + ib[0]), round(fb[1] + ib[1])]


def ring_matches(ring, core, tol=6):
    """光圈元素的刻度环半径 184：落定时圆心和刻度环都要和星核叠上。"""
    return near(ring, core, tol) and ring is not None and abs(ring[3] * 184 * 2 - core[2]) <= tol * 2


def settled(page):
    page.wait_for_function("() => !document.querySelector('.hub-iris')", timeout=9000)


def fleet_entry(b, fleet):
    MODE.update(fleet_delay=2000)   # 比接力飞到舞台中央慢、比 2.5 秒兜底快：看得到「停在中央等」
    ctx, page, errors = open_hub(b, 1440, 900)
    home = reactor_center(page)
    w = watch(page, "fleet")
    start = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("监控·进入：光圈从首页星核出发", start is not None and near(start["ring"], home), (start and start["ring"], home))
    dark = first(w, lambda s: s["view"] == "fleet")
    check("监控·进入：全暗时才换页（孔已合上）", dark is not None and dark["on"] and dark["veil"] > .75 and dark["hole"] == "0px", dark)
    ok, detail = covered_until_ready(w)
    check("监控·冷进入：主题说 ready 之前一直盖着", ok, detail)
    waiting = first(w, lambda s: "is-waiting" in s["cls"])
    check("监控·冷进入：先停在舞台中央等", waiting is not None and near(waiting["ring"], stage_center(page, "fleet"), 8), (waiting and waiting["ring"], stage_center(page, "fleet")))
    for text in ("SERVER · FLEET", "建立链路 HUB ⇄ FLEET"):
        check("监控·冷进入：读数里有「%s」" % text, text in w["lines"], w["lines"])
    land, flare = landing(w)
    core = fleet_core(page, fleet)
    check("监控·进入：光圈落在星核上，大小叠合", ring_matches(land, core), (land, core))
    check("监控·进入：落点不是十字星光", flare is not None and "is-star" not in flare["cls"], flare and flare["cls"])
    check("监控·进入：点亮后层删干净、加载层撤掉", gone(page) and page.evaluate("() => document.getElementById('fleetLoading').hidden"))
    frame = peer_frame(page, fleet)
    check("监控·进入：点亮时把 enter 发进框（只发一次）", frame is not None and frame.evaluate("() => window.__enters") == 1, frame and frame.evaluate("() => window.__enters"))

    w = watch(page, "bookmarks")
    early = first(w, lambda s: s["on"] and s["veil"] > .05)
    check("监控 → 首页：先暗下去，从星核出发", early is not None and early["view"] == "fleet" and near(early["ring"], core), (early, core))
    land, flare = landing(w)
    check("监控 → 首页：落回首页星核", near(land, reactor_center(page)), (land, reactor_center(page)))

    w = watch(page, "fleet")
    check("监控·热进入：不停在中央等", not any("is-waiting" in s["cls"] for s in w["out"]), w["classes"])
    land, _ = landing(w)
    check("监控·热进入：直接落在星核上", ring_matches(land, fleet_core(page, fleet)), (land, fleet_core(page, fleet)))
    check("监控·热进入：框又收到 enter（恢复实时）", frame.evaluate("() => window.__enters") >= 2, frame.evaluate("() => window.__enters"))

    # 框里滚走 / 到了没有星核的页面：落到舞台中央的星光上
    frame.evaluate("() => document.querySelector('.fake-core').remove()")
    page.click('.tab[data-view="bookmarks"]')
    settled(page)
    w = watch(page, "fleet")
    land, flare = landing(w)
    check("监控·没有星核：落到舞台中央的星光", near(land, stage_center(page, "fleet"), 8) and "is-star" in (flare or {}).get("cls", ""), (land, flare and flare["cls"]))

    # 框里跳到内置后台（不回答 beacon）：只干等一次，之后不再等
    page.evaluate("(u) => { document.querySelector('#fleetStage iframe').src = u; }", fleet + "/admin")
    page.wait_for_timeout(500)
    page.click('.tab[data-view="bookmarks"]')
    settled(page)
    w = watch(page, "fleet")
    check("监控·内置后台：不说话也照常收尾", w["end"] > 0 and gone(page), round(w["end"]))
    frame_admin = peer_frame(page, fleet)
    check("监控·内置后台：框还在", frame_admin is not None and "/admin" in frame_admin.url, frame_admin and frame_admin.url)
    check("监控：页面没有脚本错误", not errors, errors[:3])
    ctx.close()


_BAR_STATE = """() => {
  const vis = el => !!el && el.getClientRects().length > 0 && getComputedStyle(el).display !== 'none';
  const bar = document.getElementById('mainTabs');
  const tabs = [...bar.querySelectorAll(':scope > .tab')].filter(vis);
  return { gateway: vis(document.querySelector('.tab[data-view="gateway"]')), more: vis(document.getElementById('navMore')),
           names: tabs.map(t => t.dataset.view || 'more'), narrowest: Math.round(Math.min(...tabs.map(t => t.getBoundingClientRect().width))),
           overflow: bar.scrollWidth > bar.clientWidth + 1 };
}"""


def gateway_entry(b, fleet, gateway):
    """「网关」标签页：侧栏紧挨在监控后面；冷进入照样是光圈接力、管理页说 ready 之前一直盖着；冷 / 热进入都落在网关星核上
    （不落在左上角的品牌图标上），没有星核、或报来框外 / 屏幕外的坐标就落到舞台中央；
    登录表单交给 /auth/hub/sso（to=/admin/），星核场景的主题挂在 # 上；之后换主题、离开 / 回来照其他框一样发消息；
    监控 ⇄ 网关两个框都就绪时走热切换。手机底栏放不下：网关收进「更多」，折叠屏内屏（走侧栏）直接有。"""
    MODE.update(gateway_delay=900, fleet_delay=500)
    ctx, page, errors = open_hub(b, 1440, 900)   # 星核壁纸 + 深色
    beside = page.evaluate("""() => { const t = document.querySelector('.tab[data-view="gateway"]');
        return !!t && t.getClientRects().length > 0 && t.previousElementSibling === document.querySelector('.tab[data-view="fleet"]'); }""")
    check("网关·电脑：侧栏有「网关」，紧挨在「监控」后面", beside)
    w = watch(page, "gateway")
    ok, detail = covered_until_ready(w)
    check("网关·冷进入：管理页说 ready 之前一直盖着", ok, detail)
    for text in ("LLM · GATEWAY", "建立链路 HUB ⇄ GATEWAY"):
        check("网关·冷进入：读数里有「%s」" % text, text in w["lines"], w["lines"])
    land, flare = landing(w)
    core, brand = gateway_spots(page, gateway)
    check("网关·冷进入：光圈落在网关星核上，大小叠合", ring_matches(land, core), (land, core))
    check("网关·冷进入：不落在左上角的品牌小图标上", land is not None and not near(land, brand, 60), (land, brand))
    check("网关·冷进入：落点不是十字星光", flare is not None and "is-star" not in flare["cls"], flare and flare["cls"])
    settled(page)
    check("网关·进入：点亮后层删干净、加载层撤掉", gone(page) and page.evaluate("() => document.getElementById('gatewayLoading').hidden"))
    sso = dict(GATEWAY_SSO, ticket=GATEWAY_SSO.get("ticket", "")[:11])
    check("网关·登录：表单 POST 到 /auth/hub/sso，to=/admin/，Origin 是本站，带 v2.gateway 票据",
          sso.get("path") == "/auth/hub/sso" and sso.get("to") == "/admin/" and sso.get("origin") == BASE
          and sso.get("ticket") == "v2.gateway.", sso)
    frame = peer_frame(page, gateway)
    check("网关·落地：停在 /admin/，星核场景的主题（starcore）挂在 # 上",
          frame is not None and frame.url == gateway + "/admin/#hub_theme=starcore", frame and frame.url)
    check("网关·进入：点亮时把 enter 发进框（只发一次）", frame is not None and frame.evaluate("() => window.__enters") == 1,
          frame and frame.evaluate("() => window.__enters"))
    check("网关·ready 后收到主题 starcore", frame.evaluate("() => window.__themes.slice(-1)") == ["starcore"], frame.evaluate("() => window.__themes"))
    page.evaluate("() => { writePref('bh_wallpaper', 'off'); applyLook(); }")
    page.wait_for_timeout(200)
    check("网关·关掉星核壁纸：框收到 Hub 的深浅色（dark）", frame.evaluate("() => window.__themes.slice(-1)") == ["dark"], frame.evaluate("() => window.__themes"))
    page.click('.tab[data-view="bookmarks"]')
    settled(page)
    check("网关·离开：框收到 leave", (frame_log(page, gateway) or [None])[-1] == "leave", frame_log(page, gateway))
    w = watch(page, "gateway")
    settled(page)
    check("网关·回来：框又收到 enter、没有重新登录", (frame_log(page, gateway) or [None])[-1] == "enter" and peer_frame(page, gateway) is frame,
          frame_log(page, gateway))
    land, flare = landing(w)
    core, brand = gateway_spots(page, gateway)
    check("网关·热进入：不停在中央等，直接落在星核上", not any("is-waiting" in s["cls"] for s in w["out"]) and ring_matches(land, core),
          (land, core, w["classes"]))
    # 框里没有看得见的星核（网关回 none）：落到舞台中央的星光
    frame.evaluate("() => document.querySelector('.fake-gw-core').remove()")
    page.click('.tab[data-view="bookmarks"]')
    settled(page)
    w = watch(page, "gateway")
    land, flare = landing(w)
    check("网关·没有星核：落到舞台中央的星光", near(land, stage_center(page, "gateway"), 8) and "is-star" in (flare or {}).get("cls", ""),
          (land, stage_center(page, "gateway"), flare and flare["cls"]))
    # 框里报来框外 / 屏幕外的坐标：Hub 不采信，同样落到舞台中央（星核放回去，证明不是因为没有星核）
    frame.evaluate("() => document.body.append(Object.assign(document.createElement('div'), { className: 'fake-gw-core' }))")
    width = page.evaluate("() => Math.round(document.querySelector('#gatewayStage iframe').getBoundingClientRect().width)")
    for label, spot in (("报到框上方（y 为负）", {"x": 300, "y": -80, "r": 120}), ("报到框右边外（x 大于框宽）", {"x": width + 200, "y": 300, "r": 120})):
        frame.evaluate("(s) => { window.__beaconOverride = s; }", spot)
        page.click('.tab[data-view="bookmarks"]')
        settled(page)
        w = watch(page, "gateway")
        land, flare = landing(w)
        check("网关·%s：Hub 不采信，落到舞台中央" % label, near(land, stage_center(page, "gateway"), 8) and "is-star" in (flare or {}).get("cls", ""),
              (land, stage_center(page, "gateway"), flare and flare["cls"]))
        settled(page)
    frame.evaluate("() => { window.__beaconOverride = null; }")
    # 监控 ⇄ 网关：两个框都就绪后是热切换
    watch(page, "fleet")
    settled(page)
    page.wait_for_function("() => document.getElementById('fleetLoading').hidden", timeout=9000)
    r = probe(page, "gateway")
    check("网关·监控 → 网关（都已就绪）：走热切换、马上可操作", r["sawHot"] and not r["sawIris"] and 0 < r["operable"] <= 600, r)
    check("网关·热切换回来：框收到 enter", (frame_log(page, gateway) or [None])[-1] == "enter", frame_log(page, gateway))
    check("网关·电脑：页面没有脚本错误", not errors, errors[:3])
    ctx.close()

    # 手机 / 折叠屏外屏：底栏只留收藏、聊天、笔记、监控和「更多」，网关在「更多」里
    for label, width, height in (("手机", 390, 844), ("折叠屏外屏", 373, 843)):
        ctx, page, errors = open_hub(b, width, height, mobile=True)
        state = page.evaluate(_BAR_STATE)
        check("网关·%s：底栏没有网关、有「更多」，每格 ≥ 56px、不溢出" % label,
              not state["gateway"] and state["more"] and state["narrowest"] >= 56 and not state["overflow"], state)
        page.click("#navMore")
        item = page.locator('#navMoreMenu [data-more-view="gateway"]')
        check("网关·%s：「更多」里有「网关」" % label, item.is_visible())
        item.click()
        page.wait_for_function("() => document.getElementById('gatewayLoading').hidden", timeout=9000)
        settled(page)
        st = page.evaluate("() => ({ view: document.querySelector('.view.active').id, more: document.getElementById('navMore').classList.contains('active') })")
        check("网关·%s：从「更多」进网关，底栏亮着「更多」" % label, st == {"view": "view-gateway", "more": True}, st)
        check("网关·%s：页面没有脚本错误" % label, not errors, errors[:3])
        ctx.close()
    # 折叠屏内屏（触屏，771 宽走侧栏）与 600–760 之间的小平板宽度（仍是底栏）
    ctx, page, errors = open_hub(b, 771, 835, mobile=True)
    check("网关·折叠屏内屏：侧栏里直接有「网关」", page.evaluate(_BAR_STATE)["gateway"])
    ctx.close()
    ctx, page, errors = open_hub(b, 700, 900, mobile=True)
    state = page.evaluate(_BAR_STATE)
    check("网关·700 宽（底栏）：网关收在「更多」，底栏不溢出", not state["gateway"] and state["more"] and not state["overflow"], state)
    ctx.close()


def main():
    t0 = time.time()
    halo = start_peer(_Halo, BASE)
    vault = start_peer(_Vault, BASE)
    fleet = start_peer(_Fleet, BASE)
    gateway = start_peer(_Gateway, BASE)
    # start_server() 把当前进程的环境变量带给子进程：地址与密钥只活在这里，不落盘。
    os.environ["HUB_CHAT_URL"] = halo
    os.environ["HUB_TRUSTED_EMBED_ADMIN_SECRET"] = secrets.token_hex(32)
    os.environ["HUB_VAULT_URL"] = vault
    os.environ["HUB_VAULT_EMBED_SECRET"] = secrets.token_hex(32)
    os.environ["HUB_MONITOR_URL"] = fleet
    os.environ["HUB_MONITOR_EMBED_SECRET"] = secrets.token_hex(32)
    os.environ["HUB_GATEWAY_URL"] = gateway
    os.environ["HUB_GATEWAY_EMBED_SECRET"] = secrets.token_hex(32)
    for name in ("HUB_PUBLIC_ORIGIN", "HUB_PUBLIC_LIBRARY", "GYQD_PRIVATE", "HUB_VAULT_API_KEY"):
        os.environ.pop(name, None)
    start_server()
    with sync_playwright() as p:
        b = launch(p)
        only = set(sys.argv[1:])   # 只跑几段：python tests/browser/verify_gate.py vault_draft hot_switch
        for fn in (desktop, skip_and_old, touch_and_fold, prefs, vault_entry, vault_draft):
            if only and fn.__name__ not in only:
                continue
            print("==", fn.__name__, flush=True)
            try:
                fn(b, halo, vault)
            except Exception as exc:
                check(fn.__name__ + " 运行完毕", False, repr(exc))
        if not only or "hot_switch" in only:
            print("== hot_switch", flush=True)
            try:
                hot_switch(b, halo, vault, fleet)
            except Exception as exc:
                check("hot_switch 运行完毕", False, repr(exc))
        if not only or "fleet_entry" in only:
            print("== fleet_entry", flush=True)
            try:
                fleet_entry(b, fleet)
            except Exception as exc:
                check("fleet_entry 运行完毕", False, repr(exc))
        if not only or "gateway_entry" in only:
            print("== gateway_entry", flush=True)
            try:
                gateway_entry(b, fleet, gateway)
            except Exception as exc:
                check("gateway_entry 运行完毕", False, repr(exc))
        b.close()
    failed = [r for r in RESULTS if not r["ok"]]
    print(f"\n{len(RESULTS)} checks, {len(failed)} failed, {time.time() - t0:.0f}s")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
