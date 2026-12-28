# -*- coding: utf-8 -*-
"""监控页顶上的 home-vps 线路卡。

  - 上报只认 Bearer 密钥（不看会话，私密模式也放行这一个端点），按白名单收字段，任何一处不合格整份不收；
  - 读取要解锁；没配密钥时两个方法都 404、/api/configs 里 route_card 为假；
  - 页面文案（纯函数，node 直接跑）：策略一行、新连接走哪条、旧连接为什么不在新线路上。
"""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import app as app_module
from app import app
from tests._support import StoreIsolationMixin
from tests.test_monitor_embed import MONITOR, SECRET as MONITOR_SECRET

PASSWORD = "unit-test-pwd-route-card-5c2d"
SECRET = "unit-test-route-report-" + "fedcba9876543210" * 2
NODE = shutil.which("node")
TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "index.html")


def region(key, name, plan="self", now="self", **extra):
    base = {"key": key, "name": name, "plan": plan, "now": now, "pin": "plan", "takeover": None,
            "leaf": "BEST | %s 01" % name, "delay": 42, "conns": {"self": 3, "chain": 0, "airport": 0}, "old": []}
    base.update(extra)
    return base


def report(**extra):
    base = {
        "v": 1, "at": "2026-11-29T13:52:01+08:00", "mode": "night", "basis": "rest",
        "changed_at": "2026-11-28T18:00:02+08:00", "next_switch": "18:00",
        "regions": [region("sg", "新加坡"), region("jp", "日本"), region("us", "美国"), region("hk", "香港")],
    }
    base.update(extra)
    return base


class RouteReportApiTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        names = ("ROUTE_REPORT_SECRET", "ROUTE_DASHBOARD_URL", "ADMIN_PASSWORD", "PRIVATE_MODE", "MONITOR_URL", "MONITOR_EMBED_SECRET")
        saved = {k: getattr(app_module, k) for k in names}
        self.addCleanup(lambda: [setattr(app_module, k, v) for k, v in saved.items()])
        app_module.ROUTE_REPORT_SECRET = SECRET
        app_module.ROUTE_DASHBOARD_URL = "http://192.168.6.1:9090/ui/zashboard/"
        app_module.ADMIN_PASSWORD = PASSWORD
        app_module.PRIVATE_MODE = True
        app_module.MONITOR_URL = MONITOR
        app_module.MONITOR_EMBED_SECRET = MONITOR_SECRET
        self.write_config({"configs": [], "proxy_url": "", "bookmarks": [], "link_groups": []})
        self.client = app.test_client()

    def push(self, payload, token=SECRET):
        headers = {"Authorization": "Bearer " + token} if token is not None else {}
        return self.client.post("/api/route-status", json=payload, headers=headers)

    def unlock(self):
        self.assertEqual(self.client.post("/api/auth", headers={"X-Admin-Password": PASSWORD}).status_code, 200)

    def test_router_push_needs_the_bearer_secret_not_a_session(self):
        self.assertEqual(self.push(report(), token=None).status_code, 403)
        self.assertEqual(self.push(report(), token="x" * 64).status_code, 403)
        self.unlock()   # 解锁的会话也不能代替密钥写快照
        self.assertEqual(self.client.post("/api/route-status", json=report()).status_code, 403)
        self.assertFalse((self.data_dir / "route_status.json").exists())
        self.assertEqual(self.push(report()).status_code, 200)

    def test_reading_needs_unlock_and_returns_the_last_snapshot(self):
        self.assertEqual(self.push(report()).status_code, 200)
        self.assertEqual(self.client.get("/api/route-status").status_code, 403)
        self.unlock()
        data = self.client.get("/api/route-status").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["report"], report())
        self.assertLessEqual(abs(data["now"] - data["received_at"]), 5)

    def test_unknown_fields_are_dropped_and_bad_values_reject_the_whole_snapshot(self):
        noisy = report(secret="nope")
        noisy["regions"][0]["controller"] = "http://192.168.6.1:9090"
        self.assertEqual(self.push(noisy).status_code, 200)
        stored = json.loads((self.data_dir / "route_status.json").read_text(encoding="utf-8"))["report"]
        self.assertNotIn("secret", stored)
        self.assertNotIn("controller", stored["regions"][0])
        for broken in (
            report(v=2), report(mode="auto"), report(basis="whatever"), report(at="2026-11-29T13:52:01"),
            report(regions=[]), report(regions=[region("SG!", "新加坡")]),
            report(regions=[region("jp", "日本", now="direct")]),
            report(regions=[region("jp", "日本", conns={"self": -1})]),
            report(regions=[region("jp", "日本", old=[{"path": "chain", "count": 0, "cause": "fallback", "since": ""}])]),
            report(regions=[region("jp", "日本", takeover={"reason": "down", "since": "25:61"})]),
        ):
            self.assertEqual(self.push(broken).status_code, 400, broken)
        # 被拒的快照不覆盖上一份好的
        self.unlock()
        self.assertEqual(self.client.get("/api/route-status").get_json()["report"]["mode"], "night")

    def test_oversized_snapshot_is_refused(self):
        big = report(next_switch="x" * (40 * 1024))
        self.assertEqual(self.push(big).status_code, 413)

    def test_configs_flag_and_404_when_not_configured(self):
        self.unlock()
        self.assertTrue(self.client.get("/api/configs").get_json()["route_card"])
        app_module.ROUTE_REPORT_SECRET = "too-short"
        self.assertFalse(self.client.get("/api/configs").get_json()["route_card"])
        self.assertEqual(self.push(report(), token="too-short").status_code, 404)
        self.assertEqual(self.client.get("/api/route-status").status_code, 404)

    def test_locked_configs_never_mention_the_card(self):
        cfg = self.client.get("/api/configs").get_json()
        self.assertFalse(cfg["route_card"])
        self.assertEqual(self.client.get("/api/route-status").status_code, 403)

    def test_dashboard_url_is_sanitized_and_only_exposed_when_unlocked(self):
        self.unlock()
        self.assertEqual(self.client.get("/api/route-status").get_json()["dashboard_url"],
                         "http://192.168.6.1:9090/ui/zashboard/")
        self.assertEqual(app_module._clean_route_dashboard_url("https://dash.example/ui/"), "https://dash.example/ui/")
        for bad in ("javascript:alert(1)", "http://user:pass@192.168.6.1:9090/ui/", "ftp://192.168.6.1/", "http://192.168.6.1:9090/ui/\nx"):
            self.assertEqual(app_module._clean_route_dashboard_url(bad), "", bad)


class RouteCardMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        client = app.test_client()
        cls.html = client.get("/").get_data(as_text=True)
        cls.css = client.get("/static/app-v3.css").get_data(as_text=True)

    def test_card_has_the_hud_parts(self):
        for part in ('id="routeArcs"', 'id="routeCoreNum"', 'id="routeChips"', 'HOME-VPS · ROUTE'):
            self.assertIn(part, self.html)
        self.assertIn('<button type="button" class="route-age" id="routeAge"', self.html)
        self.assertIn('<a class="route-link" id="routeDash" target="_blank" rel="noopener noreferrer"', self.html)
        self.assertIn("ROUTE_FETCH_TIMEOUT_MS", self.html)
        # 照计划的地区只进胶囊，说明行只留「有情况」的
        self.assertIn("routeLines(report).filter(line => line.tone)", self.html)

    def test_looping_motion_stops_on_touch_and_reduced_motion(self):
        rule = self.css[self.css.index("@media (prefers-reduced-motion: reduce), (max-width: 767px), (hover: none) and (pointer: coarse) {\n  .route-core-ticks"):]
        self.assertIn(".route-core-ticks, .route-age::before { animation: none; }", rule[:200])

    def test_card_sits_above_the_monitor_frame(self):
        view = self.html[self.html.index('id="view-fleet"'):]
        self.assertLess(view.index('id="routeCard"'), view.index('id="fleetStage"'))

    def test_card_is_polled_only_while_the_monitor_view_is_showing(self):
        self.assertIn("else if (name === 'fleet') { openFleet(); loadRouteCard(); }", self.html)
        self.assertIn("function routeTick() { if (currentViewName() === 'fleet' && !document.hidden && routeCardAvailable()) loadRouteCard(); }", self.html)
        self.assertIn("routeTick();   //", self.html)
        self.assertIn("if (signOut) clearRouteCard();", self.html)

    def test_phone_title_stays_on_one_line(self):
        rule = self.css[self.css.index("@media (max-width: 599px) {\n  .route-card { margin"):]
        rule = rule[:rule.index("\n}\n")]
        self.assertNotIn("white-space: normal", rule)
        self.assertIn(".route-link { width: 36px;", rule)   # 只留箭头，全名仍在文字里给读屏

    def test_card_never_squeezes_the_frame_away(self):
        rule = self.css[self.css.index(".route-card {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("flex-shrink: 0", rule)
        self.assertIn("max-height: 40%", rule)
        self.assertIn("overflow-y: auto", rule)


@unittest.skipIf(NODE is None, "未安装 node，跳过线路卡文案验证")
class RouteCardTextTest(unittest.TestCase):
    """routeLines 等是纯函数：给一份快照，看卡片上会出现哪几行字。"""

    @classmethod
    def setUpClass(cls):
        with open(TEMPLATE, encoding="utf-8") as fh:
            blob = fh.read()
        start = blob.index("const ROUTE_PATH = ")
        cls.logic = blob[start:blob.index("// 线路卡：渲染与轮询")]

    def run_js(self, expr, data):
        script = "%s\nconst R = %s;\nconsole.log(JSON.stringify(%s));\n" % (self.logic, json.dumps(data, ensure_ascii=False), expr)
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        try:
            proc = subprocess.run([NODE, path], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout.strip())
        finally:
            os.unlink(path)

    def lines(self, data):
        return ["%s%s" % (line["label"], line["text"]) for line in self.run_js("routeLines(R)", data)]

    def test_all_calm_collapses_into_one_line(self):
        data = report()
        self.assertEqual(self.run_js("routePolicyText(R)", data), "休息日策略：自建优先")
        self.assertEqual(self.lines(data), ["新连接：新加坡、日本、美国、香港都已走自建"])

    def test_old_chain_connection_after_a_self_outage_is_explained(self):
        # 用户举的例子：日本新连接已回到自建，还有 1 条自建不可用时建立的连接留在链式。
        data = report()
        data["regions"][1]["conns"] = {"self": 15, "chain": 1, "airport": 0}
        data["regions"][1]["old"] = [{"path": "chain", "count": 1, "cause": "fallback", "since": "13:02"}]
        self.assertEqual(self.lines(data), [
            "日本新连接：已走自建",
            "还有 1 条走链式：这是自建暂时不可用时建立的旧连接，会继续走链式，直到断开或重连。",
            "其他地区：新加坡、美国、香港新连接已走自建",
        ])

    def test_live_takeover_says_new_connections_still_use_the_backup(self):
        data = report()
        data["regions"][1].update(now="chain", pin="takeover", takeover={"reason": "down", "since": "13:02"})
        first = self.run_js("routeLines(R)", data)[0]
        self.assertEqual(first["tone"], "warn")
        self.assertEqual(first["label"] + first["text"],
                         "日本新连接：临时走链式：自建 13:02 起不可用，看门狗确认恢复后自动切回")

    def test_kernel_fallback_before_the_watchdog_noticed(self):
        data = report()
        data["regions"][0].update(now="chain", pin="auto")
        self.assertEqual(self.lines(data)[0], "新加坡新连接：临时走链式：自建刚被判不可用，看门狗 2 分钟内复测，恢复后自动切回")

    def test_airport_and_manual_pins(self):
        data = report(basis="manual", mode="day")
        for r in data["regions"]:
            r["plan"] = "chain"
            r["now"] = "chain"
        data["regions"][2].update(now="airport", pin="auto")
        data["regions"][3].update(now="self", pin="manual")
        self.assertEqual(self.run_js("routePolicyText(R)", data), "手动切换：链式优先（保持到 18:00）")
        lines = self.lines(data)
        self.assertIn("美国新连接：走机场：自建和链式都不可用，出口 IP 和平时不同", lines)
        self.assertIn("香港新连接：走自建：出口被手动固定，保持到下一次定时切换（18:00）", lines)

    def test_connections_left_over_from_a_mode_switch(self):
        data = report(mode="day", basis="workday", at="2026-11-30T09:10:00+08:00", changed_at="2026-11-30T01:00:03+08:00")
        for r in data["regions"]:
            r.update(plan="chain", now="chain")
        data["regions"][0]["old"] = [{"path": "self", "count": 12, "cause": "switch", "since": "00:41"}]
        self.assertEqual(self.lines(data)[:2], [
            "新加坡新连接：已走链式",
            "还有 12 条走自建：这是 01:00 切到链式优先之前建立的旧连接，会继续走自建，直到断开或重连。",
        ])

    def test_switch_time_from_another_day_carries_the_date(self):
        data = report(changed_at="2026-11-28T18:00:02+08:00")
        self.assertEqual(self.run_js("routeWhen(R.changed_at, R.at)", data), "11-28 18:00")
        self.assertEqual(self.run_js("routeWhen('2026-11-29T01:00:03+08:00', R.at)", data), "01:00")

    def test_stale_snapshot_is_flagged(self):
        self.assertEqual(self.run_js("routeAgeText(R, 30)", report()), {"stale": False, "text": "同步 13:52"})
        self.assertEqual(self.run_js("routeAgeText(R, 90)", report()), {"stale": False, "text": "同步 13:52 · 1 分钟前"})
        self.assertEqual(self.run_js("routeAgeText(R, 900)", report()),
                         {"stale": True, "text": "数据已过期 · 最后同步 13:52（15 分钟前）"})
        self.assertEqual(self.run_js("routeAgeText(R, 3 * 3600 + 5)", report())["text"], "数据已过期 · 最后同步 13:52（3 小时前）")
        self.assertEqual(self.run_js("routeAgeText(Object.assign({}, R, { at: '' }), 900)", report())["text"],
                         "数据已过期 · 最后同步 时间未知（15 分钟前）")

    def test_age_keeps_counting_on_the_local_clock(self):
        # 服务端说这份报告收到 60 秒了；本机又过了 10 分钟（期间取数全失败）：年龄 = 60 + 600
        self.assertEqual(self.run_js("routeAgeAt({ now: 1060, received_at: 1000 }, 5000, 5000 + 600000)", {}), 660)
        self.assertEqual(self.run_js("routeAgeAt({ now: 1060, received_at: 1000 }, 5000, 4000)", {}), 60)   # 本机钟往回拨：不倒退

    def test_detail_rows(self):
        data = report()
        data["regions"][1]["conns"] = {"self": 15, "chain": 1, "airport": 0}
        row = self.run_js("routeDetailRows(R)[1]", data)
        self.assertEqual(row, {"name": "日本", "tone": "ok", "path": "自建", "plan": "计划自建", "leaf": "BEST | 日本 01",
                               "delay": "42ms", "total": 16,
                               "conns": [{"path": "self", "label": "自建", "count": 15, "pct": 93.8},
                                         {"path": "chain", "label": "链式", "count": 1, "pct": 6.3}]})

    def test_chips_carry_tone_and_leftovers(self):
        data = report()
        data["regions"][1]["old"] = [{"path": "chain", "count": 2, "cause": "fallback", "since": "13:02"}]
        data["regions"][2].update(now="chain", pin="takeover", takeover={"reason": "down", "since": "13:02"})
        data["regions"][3].update(now="airport", pin="auto")
        chips = self.run_js("routeChips(R)", data)
        self.assertEqual([(c["name"], c["tone"], c["path"], c["old"]) for c in chips],
                         [("新加坡", "ok", "自建", 0), ("日本", "ok", "自建", 2), ("美国", "warn", "链式", 0), ("香港", "bad", "机场", 0)])
        self.assertEqual(chips[0]["delay"], "42ms")

    def test_old_lines_name_their_region(self):
        data = report()
        data["regions"][1]["old"] = [{"path": "chain", "count": 1, "cause": "fallback", "since": "13:02"}]
        old = [line for line in self.run_js("routeLines(R)", data) if line["tone"] == "old"]
        self.assertEqual(old[0]["region"], "日本")

ROUTE_SCENARIO = r"""
VIEWS.push('fleet');
const fv = el('view-fleet');
fv.id = 'view-fleet';
fv.classList.toggle = function (cls, on) { if (cls === 'active' && on) activeView = 'fleet'; origToggle.call(this, cls, on); };
const ageClickListeners = [];
el('routeAge').addEventListener = (type, fn) => { if (type === 'click') ageClickListeners.push(fn); };
el('routeAge').click = () => ageClickListeners.forEach((fn) => fn({ preventDefault() {} }));
for (const id of ['routeArcs', 'routeChips', 'routeLines', 'routeDetail']) el(id).replaceChildren = () => {};
el('routeDetail').append = () => {};
const origCreate = document.createElement;
document.createElement = (tag) => { const e = origCreate(tag); e.append = () => {}; return e; };
document.createElementNS = () => { const e = makeEl(''); e.append = () => {}; return e; };
let clock = 1764600000000, mode = 'ok', received = 1000, fetchCount = 0, pendingResolve = null;
Date.now = () => clock;
const realFetch = globalThis.fetch;
globalThis.fetch = function (url, opts) {
  if (String(url) !== '/api/route-status') return realFetch(url, opts);
  fetchCount++;
  if (mode === 'hang') {
    return new Promise((resolve, reject) => {
      pendingResolve = resolve;
      if (opts && opts.signal) {
        opts.signal.addEventListener('abort', () => reject(new Error('aborted')));
      }
    });
  }
  if (mode === 'down') return Promise.reject(new TypeError('Failed to fetch'));
  if (mode !== 'ok') return Promise.resolve({ ok: false, status: Number(mode), json: () => Promise.resolve({ ok: false }) });
  const now = received + 60;
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, report: __REPORT__, received_at: received, now, dashboard_url: 'http://192.168.6.1:9090/ui/zashboard/' }) });
};
__SCRIPT__
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
setTimeout(async () => {
  const out = {};
  const snap = (label) => { out[label] = { hidden: el('routeCard').hidden, age: el('routeAge').textContent, state: el('routeCard').dataset.state || '', syncing: el('routeCard').dataset.syncing || '', sync: el('routeCard').dataset.sync || '' }; };
  const minutes = async (n) => { clock += n * 60000; routeTick(); await sleep(5); };
  switchView('fleet'); await sleep(5); snap('fresh');
  out.dashOpen = { hidden: el('routeDash').hidden, href: el('routeDash').href || '' };
  // 久置 56 分钟后切回监控页：请求在途先显示「正在同步…」，不先闪出「数据已过期」
  mode = 'hang'; clock += 56 * 60000; routeTick();
  snap('syncing while old');
  const beforeHangAbort = fetchCount;
  // 在途重复触发不叠加请求
  routeTick();
  out.deduped = fetchCount === beforeHangAbort;
  // 模拟超时中止后释放 busy 锁，允许恢复拉取
  ROUTE.ctrl.abort(); await sleep(5);
  snap('after timeout abort');
  out.busyAfterAbort = ROUTE.busy;
  mode = 'ok'; received += 56 * 60;
  // 点击时间按钮可手动触发同步
  const beforeClick = fetchCount;
  el('routeAge').click(); await sleep(5);
  out.clickTriggered = fetchCount === beforeClick + 1;
  snap('after click refresh');
  // 再点一次：路由器还没报新的一份
  el('routeAge').click(); await sleep(5); snap('click without news');
  await minutes(0); snap('note survives an automatic refresh');
  ROUTE.note = ''; await minutes(0); snap('automatic refresh stays quiet');
  // 自动刷新在途时点了一下：不叠加请求，由在途那次回答
  mode = 'hang'; routeTick(); const inFlight = fetchCount; el('routeAge').click();
  out.clickJoined = fetchCount === inFlight;
  received += 60; const answer = pendingResolve; mode = 'ok';
  answer(await globalThis.fetch('/api/route-status')); await sleep(5); snap('click joined in flight');
  mode = 'down'; el('routeAge').click(); await sleep(5); snap('click failed');
  mode = 'ok'; await minutes(0); snap('recovered');
  mode = 'down'; await minutes(4); snap('offline 5 min');
  await minutes(2); snap('offline 7 min');
  mode = '502'; await minutes(1); snap('gateway error 8 min');
  mode = 'ok'; received += 9 * 60; await minutes(1); snap('back online');
  mode = '403'; await minutes(1); snap('session expired');
  mode = 'ok'; await minutes(1); snap('unlocked again');
  closeFleet(true); snap('locked');
  out.dashLocked = { hidden: el('routeDash').hidden, href: el('routeDash').href || '' };
  out.forgot = ROUTE.last === null;
  out.errors = __CALLS.errors;
  console.log(JSON.stringify(out));
}, 60);
"""


@unittest.skipIf(NODE is None, "未安装 node，跳过线路卡计时验证")
class RouteCardAgeTest(unittest.TestCase):
    """整页脚本在 node 里跑：取数失败 / 断网时卡片不清空、明说同步失败和显示的是几点的数据、年龄按本机时间往前走，过了 6 分钟标黄。"""

    @classmethod
    def setUpClass(cls):
        from tests.test_script_boot import CONFIGS_RESPONSE, RESPONSES, STUB, _inline_script
        responses = copy.deepcopy(RESPONSES)
        responses["/api/configs"] = dict(copy.deepcopy(CONFIGS_RESPONSE), monitor_embed={"url": MONITOR}, route_card=True)
        with open(STUB, encoding="utf-8") as fh:
            stub = fh.read()
        harness = "\n".join([stub, "globalThis.__RESPONSES = %s;" % json.dumps(responses),
                             ROUTE_SCENARIO.replace("__SCRIPT__", _inline_script())
                             .replace("__REPORT__", json.dumps(report(), ensure_ascii=False))])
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

    def test_script_runs_without_errors(self):
        self.assertEqual(self.out["errors"], [])

    def test_a_fresh_report_shows_its_sync_time(self):
        self.assertEqual(self.out["fresh"], {"hidden": False, "age": "同步 13:52 · 1 分钟前", "state": "ok", "syncing": "", "sync": ""})
        self.assertEqual(self.out["dashOpen"], {"hidden": False, "href": "http://192.168.6.1:9090/ui/zashboard/"})

    def test_syncing_avoids_stale_flash_and_timeout_unlocks_busy(self):
        self.assertEqual(self.out["syncing while old"]["age"], "正在同步…")
        self.assertEqual(self.out["syncing while old"]["syncing"], "1")
        self.assertEqual(self.out["syncing while old"]["state"], "ok")
        self.assertTrue(self.out["deduped"])
        self.assertEqual(self.out["after timeout abort"]["state"], "stale")
        self.assertIn("57 分钟前", self.out["after timeout abort"]["age"])
        self.assertFalse(self.out["busyAfterAbort"])
        self.assertTrue(self.out["clickTriggered"])
        self.assertEqual(self.out["after click refresh"], {"hidden": False, "age": "已更新到 13:52", "state": "ok", "syncing": "", "sync": ""})

    def test_a_click_says_whether_there_was_news(self):
        self.assertEqual(self.out["click without news"]["age"], "暂无新数据，等路由器上报")
        self.assertEqual(self.out["note survives an automatic refresh"]["age"], "暂无新数据，等路由器上报")
        self.assertEqual(self.out["automatic refresh stays quiet"]["age"], "同步 13:52 · 1 分钟前")
        self.assertTrue(self.out["clickJoined"])
        self.assertEqual(self.out["click joined in flight"]["age"], "已更新到 13:52")

    def test_a_failed_sync_is_said_until_the_next_success(self):
        self.assertEqual(self.out["click failed"], {"hidden": False, "age": "同步失败，显示的是 13:52 的数据（1 分钟前）",
                                                    "state": "ok", "syncing": "", "sync": "failed"})
        self.assertEqual(self.out["recovered"]["sync"], "")
        self.assertEqual(self.out["recovered"]["age"], "同步 13:52 · 1 分钟前")

    def test_offline_the_card_stays_and_the_age_keeps_moving(self):
        self.assertEqual(self.out["offline 5 min"], {"hidden": False, "age": "同步失败，显示的是 13:52 的数据（5 分钟前）", "state": "ok",
                                                     "syncing": "", "sync": "failed"})

    def test_past_the_threshold_it_says_the_data_is_stale(self):
        self.assertEqual(self.out["offline 7 min"],
                         {"hidden": False, "age": "同步失败，显示的是 13:52 的数据（7 分钟前）", "state": "stale", "syncing": "", "sync": "failed"})
        self.assertEqual(self.out["gateway error 8 min"],
                         {"hidden": False, "age": "同步失败，显示的是 13:52 的数据（8 分钟前）", "state": "stale", "syncing": "", "sync": "failed"})

    def test_a_new_report_clears_the_stale_flag(self):
        self.assertEqual(self.out["back online"]["state"], "ok")
        self.assertEqual(self.out["back online"]["age"], "同步 13:52 · 1 分钟前")

    def test_losing_access_or_locking_clears_the_card(self):
        self.assertTrue(self.out["session expired"]["hidden"])
        self.assertFalse(self.out["unlocked again"]["hidden"])
        self.assertTrue(self.out["locked"]["hidden"])
        self.assertTrue(self.out["dashLocked"]["hidden"])
        self.assertTrue(self.out["forgot"])


if __name__ == "__main__":
    unittest.main()
