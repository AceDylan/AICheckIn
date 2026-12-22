# -*- coding: utf-8 -*-
"""「网关」标签页：自研 LLM 网关（llm-gateway）的管理页，与「监控」同样的票据走法，这里钉住它自己的边界。

后端：
  - 未解锁时 /api/configs 里没有它，/gateway/open 只回说明页、不签票；
  - 票据用自己的密钥（hub-gateway-admin|）和用途（gateway），接收方是网关，60 秒；
  - 表单交给 <网关>/auth/hub/sso，字段 ticket + to（固定 /admin/），主题挂在表单地址的 # 上（dark / light / starcore）；
  - 管理密码 / 密钥不合格时绝不签；响应头只许待在本站框里、表单只许交给网关；
  - 主页面只为网关多开 frame-src / connect-src，没配就什么都没有。
前端（整页脚本放进 node + DOM 替身里真跑，同 test_frame_theme）：
  - 开框经 /gateway/open，框名 hub-gateway-<序号>，主题随 Hub（星核场景给 starcore）；
  - 只认当前网关框、网关源、source = llmgateway 的 ready；之后换主题、切走 / 回来照其他框一样发消息；
  - beacon（光圈落点）只采信框内、视口内的圆心，框外 / 屏幕外 / none / r 不合法都当没有（接力落到舞台中央）；
  - 手机底栏：网关在时有「更多」，网关收在里面；锁定时框卸掉、请网关结束由本站登录的会话。
"""
import copy
import hashlib
import hmac
import json
import os
import re
import subprocess
import tempfile
import time
import unittest

import app as app_module
from app import app
from tests._support import StoreIsolationMixin
from tests.test_script_boot import CONFIGS_RESPONSE, NODE, RESPONSES, ROOT, STUB, TEMPLATE, _inline_script
from tests.test_vault_embed import _Form, _unb64

PASSWORD = "unit-test-pwd-gateway-embed-4c2d"
SECRET = "unit-test-gateway-secret-" + "fedcba9876543210" * 2
GATEWAY = "https://gateway.example:3004"


def parse(html):
    form = _Form()
    form.feed(html)
    return form


def form_target(html):
    found = re.search(r'<form[^>]*\starget="([^"]*)"', html)
    return found.group(1) if found else ""


class GatewayCase(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        saved = {k: getattr(app_module, k) for k in ("GATEWAY_URL", "GATEWAY_EMBED_SECRET", "ADMIN_PASSWORD",
                                                     "PRIVATE_MODE", "PUBLIC_ORIGIN")}
        self.addCleanup(lambda: [setattr(app_module, k, v) for k, v in saved.items()])
        app_module.GATEWAY_URL = GATEWAY
        app_module.GATEWAY_EMBED_SECRET = SECRET
        app_module.ADMIN_PASSWORD = PASSWORD
        app_module.PRIVATE_MODE = True
        app_module.PUBLIC_ORIGIN = ""
        self.write_config({"configs": [], "proxy_url": "", "bookmarks": [], "link_groups": []})
        self.client = app.test_client()

    def unlock(self):
        response = self.client.post("/api/auth", headers={"X-Admin-Password": PASSWORD})
        self.assertEqual(response.status_code, 200)

    def test_locked_visitors_get_neither_the_tab_nor_a_ticket(self):
        data = self.client.get("/api/configs").get_json()
        self.assertIn("gateway_embed", data)
        self.assertIsNone(data["gateway_embed"])
        response = self.client.get("/gateway/open")
        # 私密模式下照样走到自己这一页（说明页，HTML），不是统一的 JSON 403。
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.mimetype, "text/html")
        self.assertNotIn(b'name="ticket"', response.data)

    def test_the_unlocked_admin_gets_the_url_and_no_secret(self):
        self.unlock()
        response = self.client.get("/api/configs")
        self.assertEqual(response.get_json()["gateway_embed"], {"url": GATEWAY, "sso": True, "reason": ""})
        self.assertNotIn(SECRET.encode(), response.data)

    def test_the_ticket_follows_the_agreed_protocol(self):
        self.unlock()
        html = self.client.get("/gateway/open?target=hub-gateway-3&theme=light").get_data(as_text=True)
        form = parse(html)
        self.assertEqual(form.forms, [("post", GATEWAY + "/auth/hub/sso#hub_theme=light")])
        self.assertEqual(form_target(html), "hub-gateway-3")
        self.assertEqual(form.fields["to"], "/admin/")
        parts = form.fields["ticket"].split(".")
        self.assertEqual(len(parts), 7)
        self.assertEqual(parts[:2], ["v2", "gateway"])
        self.assertLessEqual(int(parts[2]) - time.time(), 60)
        self.assertEqual(_unb64(parts[5]), GATEWAY)
        key = hashlib.sha256(("hub-gateway-admin|" + SECRET).encode()).digest()
        self.assertEqual(parts[6], hmac.new(key, ".".join(parts[:6]).encode(), hashlib.sha256).hexdigest())
        # 和监控那把不通用：换成监控的派生前缀就验不过。
        other = hashlib.sha256(("hub-monitor-admin|" + SECRET).encode()).digest()
        self.assertNotEqual(parts[6], hmac.new(other, ".".join(parts[:6]).encode(), hashlib.sha256).hexdigest())

    def test_each_ticket_has_its_own_nonce(self):
        self.unlock()
        first = parse(self.client.get("/gateway/open").get_data(as_text=True)).fields["ticket"]
        second = parse(self.client.get("/gateway/open").get_data(as_text=True)).fields["ticket"]
        self.assertNotEqual(first, second)

    def test_starcore_rides_on_the_fragment_and_the_page_is_dark(self):
        self.unlock()
        response = self.client.get("/gateway/open?target=hub-gateway-1&theme=starcore")
        self.assertEqual(parse(response.get_data(as_text=True)).forms,
                         [("post", GATEWAY + "/auth/hub/sso#hub_theme=starcore")])
        self.assertIn(":root { color-scheme: dark; }", response.get_data(as_text=True))
        # 表单地址的 # 不影响 form-action 的比对（CSP 只看源和路径）。
        self.assertIn("form-action " + GATEWAY + ";", response.headers["Content-Security-Policy"])

    def test_daylight_starcore_rides_on_the_fragment_and_the_page_is_light(self):
        self.unlock()
        page = self.client.get("/gateway/open?target=hub-gateway-1&theme=starcore-light").get_data(as_text=True)
        self.assertEqual(parse(page).forms, [("post", GATEWAY + "/auth/hub/sso#hub_theme=starcore-light")])
        self.assertIn(":root { color-scheme: light; }", page)

    def test_unknown_theme_and_target_are_dropped(self):
        self.unlock()
        for query in ("?theme=//evil&target=other", "?theme=neural&target=hub-fleet-1",
                      "?theme=DARK&target=hub-gateway-x", "?theme=dark%23x&target=hub-gateway-1234567890"):
            html = self.client.get("/gateway/open" + query).get_data(as_text=True)
            self.assertEqual(parse(html).forms[0][1], GATEWAY + "/auth/hub/sso", query)
            self.assertEqual(form_target(html), "", query)

    def test_no_ticket_when_the_admin_password_is_unacceptable(self):
        self.unlock()
        app_module.ADMIN_PASSWORD = "short"
        response = self.client.get("/gateway/open", headers={"X-Admin-Password": "short"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b'name="ticket"', response.data)

    def test_a_short_secret_keeps_the_tab_but_signs_nothing(self):
        self.unlock()
        app_module.GATEWAY_EMBED_SECRET = "short"
        self.assertEqual(self.client.get("/api/configs").get_json()["gateway_embed"],
                         {"url": GATEWAY, "sso": False, "reason": "secret_unset"})
        response = self.client.get("/gateway/open")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b'name="ticket"', response.data)
        self.assertIn("HUB_GATEWAY_EMBED_SECRET", response.get_data(as_text=True))

    def test_cross_site_requests_are_refused(self):
        self.unlock()
        response = self.client.get("/gateway/open", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b'name="ticket"', response.data)

    def test_the_open_page_has_tight_headers(self):
        self.unlock()
        response = self.client.get("/gateway/open")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(response.headers["Referrer-Policy"], "strict-origin")
        self.assertNotEqual(response.headers.get("Content-Encoding"), "gzip")
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("form-action " + GATEWAY, csp)
        self.assertIn("frame-ancestors 'self'", csp)

    def test_the_main_page_opens_frame_src_only_for_the_gateway(self):
        csp = self.client.get("/").headers["Content-Security-Policy"]
        self.assertIn(GATEWAY, csp.split("frame-src", 1)[1].split(";", 1)[0])
        self.assertIn(GATEWAY, csp.split("connect-src", 1)[1].split(";", 1)[0])
        self.assertIn("frame-ancestors 'none'", csp)

    def test_nothing_exists_when_unconfigured(self):
        for url, secret in (("", SECRET), (GATEWAY, "")):
            app_module.GATEWAY_URL, app_module.GATEWAY_EMBED_SECRET = url, secret
            self.assertEqual(self.client.get("/gateway/open").status_code, 404)
            self.assertNotIn(GATEWAY, self.client.get("/").headers["Content-Security-Policy"])
        self.unlock()
        self.assertIsNone(self.client.get("/api/configs").get_json()["gateway_embed"])


GATEWAY_SCENARIO = r"""
const L = {};
globalThis.addEventListener = (type, fn) => { (L[type] = L[type] || []).push(fn); };
const attrs = {};
document.documentElement.setAttribute = (k, v) => { attrs[k] = String(v); };
document.documentElement.getAttribute = (k) => (k in attrs ? attrs[k] : null);
const jar = new Map();
Object.defineProperty(document, 'cookie', {
  get: () => [...jar].map(([k, v]) => k + '=' + v).join('; '),
  set: (text) => { const [pair] = String(text).split(';'); const i = pair.indexOf('='); jar.set(pair.slice(0, i).trim(), pair.slice(i + 1)); },
});
VIEWS.push('gateway');
{
  const v = el('view-gateway');
  v.id = 'view-gateway';
  v.classList.toggle = function (cls, on) { if (cls === 'active' && on) activeView = 'gateway'; origToggle.call(this, cls, on); };
}
// 菜单里那一项：替身的 querySelector 只认几种形态，这里补上
const origQS = document.querySelector;
document.querySelector = (sel) => sel === '#navMoreMenu [data-more-view="gateway"]' ? el('moreGateway') : origQS(sel);
// 框元素记下属性；框里的页面是跨源的（读 location 抛错）
const origCreate = document.createElement;
document.createElement = (tag) => {
  const e = origCreate(tag);
  e.attrs = {}; e.setAttribute = (k, v) => { e.attrs[k] = String(v); };
  e.on = {}; e.addEventListener = (t, fn) => { (e.on[t] = e.on[t] || []).push(fn); };
  return e;
};
const posted = [];
const frames = [], hops = [];
const frameWin = (n) => ({ n, get location() { throw new Error('cross-origin'); },
  postMessage: (msg, origin) => posted.push({ n, msg, origin }) });
el('gatewayStage').appendChild = (f) => {
  f.contentWindow = frameWin(frames.length);
  f.remove = () => { const i = frames.indexOf(f); if (i >= 0) frames.splice(i, 1); f.removed = true; };
  frames.push(f);
};
el('gatewayStage').querySelector = () => frames.length ? frames[frames.length - 1] : null;
document.body.appendChild = (h) => { h.remove = () => { h.removed = true; }; hops.push(h); };
__SCRIPT__
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const say = (data, origin, win) => (L.message || []).forEach((fn) => fn({ data, origin, source: win }));
setTimeout(async () => {
  const out = { steps: {} };
  const cur = () => frames[frames.length - 1];
  const snap = (label) => {
    const f = cur();
    out.steps[label] = {
      view: currentViewName(), frames: frames.length,
      frame: f ? { name: f.name, title: f.title, attrs: f.attrs, cls: f.className } : null,
      hop: hops.length ? hops[hops.length - 1].src : '',
      loading: el('gatewayLoading').hidden !== true,
      shown: frameShown('gateway'),
      tab: el('tab-gateway').hidden, more: el('moreGateway').hidden,
      hasMore: el('mainTabs').classList.contains('has-more'),
      moreActive: el('navMore').classList.contains('active'),
      title: document.title,
      posted: posted.splice(0).map((p) => ({ n: p.n, origin: p.origin, ...p.msg })),
    };
  };
  snap('loaded');
  switchView('gateway'); await tick(); snap('opened');
  const first = cur();
  // 不是这张框 / 不是网关源 / 不是网关说的：一概不理
  say({ source: 'llmgateway', type: 'ready' }, 'https://evil.example', first.contentWindow);
  say({ source: 'cfsm', type: 'ready' }, __GW__, first.contentWindow);
  say({ source: 'llmgateway', type: 'ready' }, __GW__, { postMessage() {} });
  say('ready', __GW__, first.contentWindow);
  await tick(); snap('ignored');
  say({ source: 'llmgateway', type: 'ready' }, __GW__, first.contentWindow);
  await tick(); snap('ready');
  // 光圈落点（beacon）：框里报来的圆心要在框内、换到本页后在视口里才采信（加上框的偏移），否则 null（接力落到舞台中央）
  globalThis.innerWidth = 1440; globalThis.innerHeight = 900;
  let box = { left: 100, top: 60, right: 1340, bottom: 860, width: 1240, height: 800 };
  first.getBoundingClientRect = () => box;
  const ask = async (reply) => {
    const p = frameBeacon('gateway', 0);
    const q = posted.filter((x) => x.msg.type === 'beacon').pop();
    say({ source: 'llmgateway', type: 'beacon', id: q.msg.id, ...reply }, __GW__, first.contentWindow);
    return p;
  };
  out.beacon = {};
  out.beacon.inside = await ask({ x: 620, y: 300, r: 90 });
  out.beacon.asked = posted.filter((x) => x.msg.type === 'beacon').map((x) => ({ origin: x.origin, wait: x.msg.wait }));
  out.beacon.corner = await ask({ x: 0, y: 0, r: 20 });
  out.beacon.none = await ask({ none: true });
  out.beacon.above = await ask({ x: 620, y: -40, r: 90 });
  out.beacon.leftOf = await ask({ x: -1, y: 300, r: 90 });
  out.beacon.rightOf = await ask({ x: 1300, y: 300, r: 90 });
  out.beacon.below = await ask({ x: 620, y: 801, r: 90 });
  out.beacon.zeroR = await ask({ x: 620, y: 300, r: 0 });
  out.beacon.hugeR = await ask({ x: 620, y: 300, r: 1240 });
  out.beacon.textX = await ask({ x: '620', y: 300, r: 90 });
  box = { left: 100, top: -300, right: 1340, bottom: 500, width: 1240, height: 800 };   // 框上半截在屏幕外
  out.beacon.offscreen = await ask({ x: 620, y: 100, r: 90 });
  out.beacon.scrolledIn = await ask({ x: 620, y: 500, r: 90 });
  box = { left: 100, top: 60, right: 1340, bottom: 860, width: 1240, height: 800 };
  posted.splice(0);
  setTheme('light'); await tick(); snap('light');
  switchView('bookmarks'); await tick(); snap('left');
  switchView('gateway'); await tick(); snap('back');
  writePref('bh_wallpaper', 'starcore'); applyLook(); await tick(); snap('starcore');
  openGateway(true); await tick(); snap('reopened under starcore');
  setTheme('dark'); await tick(); snap('dark under starcore');
  setTheme('light'); await tick(); snap('light again under starcore');
  writePref('bh_wallpaper', 'galaxy'); applyLook(); await tick(); snap('starcore to galaxy');
  // 一直不说话：load 之后 2.5 秒兜底撤掉加载层
  openGateway(true); await tick();
  (cur().on.load || []).forEach((fn) => fn());
  await tick(); snap('silent, just loaded');
  await tick(2600); snap('silent, after the fallback');
  // 对面说没登录上：重开一次；一分钟内再说就不再重开
  say({ source: 'llmgateway', type: 'reauth' }, __GW__, cur().contentWindow); await tick(); snap('reauth');
  say({ source: 'llmgateway', type: 'reauth' }, __GW__, cur().contentWindow); await tick(); snap('reauth again');
  // 锁定：框卸掉、标签收起、请网关结束由本站登录的会话
  STATE.admin_unlocked = false; syncAdminViews(); await tick(); snap('locked');
  out.fetches = __CALLS.fetches;
  out.errors = __CALLS.errors;
  out.rejections = __CALLS.rejections;
  console.log(JSON.stringify(out));
}, 60);
"""


@unittest.skipIf(NODE is None, "未安装 node，跳过")
class GatewayFrameScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        responses = copy.deepcopy(RESPONSES)
        # 只配网关（没有监控）：证明底栏的「更多」只因为网关也会出现。
        responses["/api/configs"] = dict(copy.deepcopy(CONFIGS_RESPONSE),
                                         gateway_embed={"url": GATEWAY, "sso": True, "reason": ""})
        with open(STUB, encoding="utf-8") as fh:
            stub = fh.read()
        harness = "\n".join([
            stub,
            "globalThis.__RESPONSES = %s;" % json.dumps(responses),
            GATEWAY_SCENARIO.replace("__SCRIPT__", _inline_script()).replace("__GW__", json.dumps(GATEWAY)),
        ])
        with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False, encoding="utf-8") as fh:
            fh.write(harness)
            path = fh.name
        try:
            proc = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(path)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr[-2000:])
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])
        cls.steps = cls.out["steps"]

    def posted(self, label, kind=None):
        return [p for p in self.steps[label]["posted"] if kind is None or p["type"] == kind]

    def test_script_runs_without_errors(self):
        self.assertEqual(self.out["errors"], [])
        self.assertEqual(self.out["rejections"], [])

    def test_the_tab_shows_and_phones_tuck_it_into_more(self):
        step = self.steps["loaded"]
        self.assertFalse(step["tab"])
        self.assertFalse(step["more"])
        self.assertTrue(step["hasMore"])

    def test_opening_goes_through_the_hubs_own_sign_in_page(self):
        step = self.steps["opened"]
        self.assertEqual(step["view"], "gateway")
        self.assertEqual(step["frames"], 1)
        self.assertEqual(step["frame"]["name"], "hub-gateway-1")
        self.assertEqual(step["hop"], "/gateway/open?theme=dark&target=hub-gateway-1")
        self.assertTrue(step["loading"])
        self.assertFalse(step["shown"])
        self.assertTrue(step["moreActive"])   # 手机上它在「更多」里：亮「更多」
        self.assertEqual(step["title"], "网关 · Bookmark Hub")

    def test_the_frame_is_sandboxed_like_the_monitor(self):
        attrs = self.steps["opened"]["frame"]["attrs"]
        self.assertEqual(attrs["referrerpolicy"], "no-referrer")
        self.assertNotIn("allow-top-navigation", attrs["sandbox"])
        self.assertEqual(attrs["sandbox"], "allow-same-origin allow-scripts allow-forms allow-popups "
                                           "allow-popups-to-escape-sandbox allow-modals allow-downloads")
        self.assertEqual(attrs["allow"], "clipboard-read; clipboard-write; fullscreen")
        self.assertEqual(self.steps["opened"]["frame"]["cls"], "chat-frame")

    def test_only_the_gateway_frame_saying_ready_counts(self):
        step = self.steps["ignored"]
        self.assertTrue(step["loading"])
        self.assertFalse(step["shown"])
        self.assertEqual(step["posted"], [])

    def test_ready_lifts_the_cover_and_gets_the_theme_and_enter(self):
        step = self.steps["ready"]
        self.assertFalse(step["loading"])
        self.assertTrue(step["shown"])
        sent = [(p["type"], p.get("theme"), p["origin"]) for p in step["posted"]]
        self.assertEqual(sent, [("theme", "dark", GATEWAY), ("enter", None, GATEWAY)])

    def test_the_beacon_lands_only_on_a_core_visible_inside_the_frame(self):
        b = self.out["beacon"]
        self.assertEqual(b["asked"], [{"origin": GATEWAY, "wait": 0}])   # 只发给网关源
        self.assertEqual(b["inside"], {"x": 720, "y": 360, "r": 90})       # 加上框的偏移
        self.assertEqual(b["corner"], {"x": 100, "y": 60, "r": 20})        # 边界上的点也算框内
        self.assertEqual(b["scrolledIn"], {"x": 720, "y": 200, "r": 90})
        for case in ("none", "above", "leftOf", "rightOf", "below", "zeroR", "hugeR", "textX", "offscreen"):
            self.assertIsNone(b[case], case)

    def test_theme_changes_reach_the_gateway_on_its_own_origin(self):
        self.assertEqual([(p["type"], p["theme"], p["origin"]) for p in self.steps["light"]["posted"]],
                         [("theme", "light", GATEWAY)])

    def test_leaving_and_coming_back_say_leave_and_enter(self):
        self.assertEqual([p["type"] for p in self.steps["left"]["posted"]], ["leave"])
        self.assertEqual([p["type"] for p in self.steps["back"]["posted"]], ["enter"])
        self.assertEqual(self.steps["back"]["frames"], 1)   # 框还开着，不重新登录

    def test_starcore_gives_the_gateway_the_starcore_theme(self):
        self.assertEqual([(p["type"], p["theme"]) for p in self.steps["starcore"]["posted"]], [("theme", "starcore-light")])
        self.assertEqual([(p["type"], p["theme"]) for p in self.steps["dark under starcore"]["posted"]], [("theme", "starcore")])
        self.assertEqual([(p["type"], p["theme"]) for p in self.steps["light again under starcore"]["posted"]], [("theme", "starcore-light")])
        self.assertEqual(self.steps["reopened under starcore"]["hop"], "/gateway/open?theme=starcore-light&target=hub-gateway-2")
        self.assertEqual([(p["type"], p["theme"]) for p in self.steps["starcore to galaxy"]["posted"]], [("theme", "light")])

    def test_a_silent_page_is_uncovered_after_the_fallback(self):
        self.assertTrue(self.steps["silent, just loaded"]["loading"])
        self.assertFalse(self.steps["silent, after the fallback"]["loading"])
        self.assertTrue(self.steps["silent, after the fallback"]["shown"])

    def test_reauth_reopens_once_per_minute(self):
        before = self.steps["silent, after the fallback"]["frame"]["name"]
        after = self.steps["reauth"]["frame"]["name"]
        self.assertNotEqual(before, after)
        self.assertEqual(self.steps["reauth again"]["frame"]["name"], after)
        self.assertTrue(self.steps["reauth again"]["shown"])

    def test_locking_closes_the_frame_and_signs_the_gateway_out(self):
        step = self.steps["locked"]
        self.assertEqual(step["frames"], 0)
        self.assertTrue(step["tab"])
        self.assertTrue(step["more"])
        self.assertFalse(step["hasMore"])
        self.assertNotEqual(step["view"], "gateway")
        self.assertIn(GATEWAY + "/auth/hub/logout", self.out["fetches"])


class GatewayPageShapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(TEMPLATE, encoding="utf-8") as fh:
            cls.html = fh.read()
        with open(os.path.join(ROOT, "static", "app-v3.css"), encoding="utf-8") as fh:
            cls.css = fh.read()
        with open(os.path.join(ROOT, "static", "halo-motion.js"), encoding="utf-8") as fh:
            cls.motion = fh.read()
        with open(os.path.join(ROOT, "static", "sw.js"), encoding="utf-8") as fh:
            cls.sw = fh.read()

    def test_the_tab_sits_right_after_the_monitor(self):
        tabs = re.findall(r'<button class="tab[^"]*" data-view="([a-z]+)"', self.html)
        self.assertEqual(tabs[tabs.index("fleet") + 1], "gateway")
        self.assertIn('<span class="tab-text">网关</span>', self.html)
        menu = re.findall(r'role="menuitem" data-more-view="([a-z]+)"', self.html)
        self.assertEqual(menu, ["gateway", "checkin", "settings"])

    def test_the_frame_attributes_match_the_monitor_frame(self):
        fleet = self.html[self.html.index("function openFleet("):self.html.index("function showFleetFrame(")]
        gateway = self.html[self.html.index("function openGateway("):self.html.index("function showGatewayFrame(")]
        for attr in ("sandbox", "referrerpolicy", "allow"):
            pick = re.compile(r"frame\.setAttribute\('%s', '([^']*)'\)" % attr)
            self.assertEqual(pick.findall(gateway), pick.findall(fleet), attr)

    def test_the_scene_and_motion_know_the_gateway(self):
        self.assertIn("gateway: 'starcore'", self.html)
        self.assertIn("gateway: 'starcore-light'", self.html)
        self.assertIn("const FRAME_VIEWS = ['chat', 'vault', 'fleet', 'gateway'];", self.html)
        self.assertIn("const FRAME_VIEWS = ['chat', 'vault', 'fleet', 'gateway'];", self.motion)
        self.assertIn("gateway: 'gatewayStage'", self.motion)
        self.assertIn("gateway: 'LLM · GATEWAY'", self.motion)

    def test_the_view_fills_the_stage_and_hides_from_the_phone_bar(self):
        self.assertIn("#view-gateway.active, #view-fleet.active, #view-chat.active, #view-vault.active { display: flex;", self.css)
        phone = self.css[self.css.index(".tab-more, .nav-more-menu { display: none; }"):]
        self.assertIn('.tabs.has-more .tab[data-view="gateway"]', phone[:600])

    def test_the_shell_cache_was_bumped(self):
        self.assertGreaterEqual(int(re.search(r"bh-shell-v(\d+)", self.sw).group(1)), 102)


if __name__ == "__main__":
    unittest.main()
