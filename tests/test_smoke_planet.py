# -*- coding: utf-8 -*-
"""戒烟星球：规则（hub_smoke.py）、文案（static/smoke-catalog.js）、画图和交互（static/smoke-planet.js）、接口。

没有 smoke-planet.js 时打卡和热力图照常，由 test_home_deck_ui.py 守着（那里不加载它）；真实浏览器里的走查在 tests/browser/verify_planet.py。"""
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tests._support import StoreIsolationMixin, app_module  # noqa: F401  须早于 app 导入
import hub_smoke
from app import app, read_deck  # noqa: E402
from tests.test_script_boot import NODE, RESPONSES, STUB, _inline_script

ROOT = Path(__file__).resolve().parents[1]
CATALOG_JS = (ROOT / "static" / "smoke-catalog.js").read_text(encoding="utf-8")
JS = (ROOT / "static" / "smoke-planet.js").read_text(encoding="utf-8")
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "app-v3.css").read_text(encoding="utf-8")
CATALOG = hub_smoke.CATALOG
TODAY = "2026-09-20"


def back(first, last=0):
    """今天往回数第 first 天到第 last 天。"""
    import datetime as dt
    base = dt.date.fromisoformat(TODAY)
    return [(base - dt.timedelta(days=k)).isoformat() for k in range(first, last - 1, -1)]


class CatalogTest(unittest.TestCase):
    def test_shape(self):
        self.assertEqual((len(CATALOG["items"]), len(CATALOG["eggs"])), (48, 7))
        keys = [x["key"] for x in CATALOG["items"] + CATALOG["eggs"]]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual([s["days"] for s in CATALOG["stages"]], [1, 3, 7, 14, 30, 60, 100, 365])
        for item in CATALOG["items"]:
            self.assertTrue(item["name"] and item["did"] and item["say"], item)
        for egg in CATALOG["eggs"]:
            self.assertTrue(egg["name"] and egg["hint"] and egg["say"], egg)

    def test_missing_catalog_only_loses_the_flavour(self):
        self.assertEqual(hub_smoke.load_catalog(ROOT / "nope.js"), {"stages": [], "items": [], "stars": [], "eggs": []})
        self.assertIsNone(hub_smoke.grown(3, {}))
        self.assertIsNone(hub_smoke.stage_of(3, {}))

    def test_growth_is_one_thing_a_day_then_stars(self):
        self.assertIsNone(hub_smoke.grown(0))
        self.assertEqual(hub_smoke.grown(1)["name"], CATALOG["items"][0]["name"])
        self.assertEqual(hub_smoke.grown(48)["name"], CATALOG["items"][47]["name"])
        self.assertEqual(hub_smoke.grown(50)["did"], "点亮第 2 颗星星")
        self.assertIsNone(hub_smoke.stage_of(0))
        self.assertEqual(hub_smoke.stage_of(29)["days"], 14)


class RulesTest(unittest.TestCase):
    def test_smoke_free_and_counted_days_exclude_each_other(self):
        s = hub_smoke.set_day({"days": []}, TODAY, True)
        s = hub_smoke.set_count(s, TODAY, 8)
        self.assertEqual(s, {"days": [], "counts": {TODAY: 8}})
        self.assertEqual(hub_smoke.set_day(s, TODAY, True), {"days": [TODAY]})
        self.assertEqual(hub_smoke.set_count(s, TODAY, 0), {"days": []})          # 0 = 清掉，不等于打卡
        for bad in (-1, 201, 1.5, True, "8", None):
            with self.assertRaises(ValueError):
                hub_smoke.set_count(s, TODAY, bad)

    def test_smoking_less_counts_and_smoking_more_is_not_deducted(self):
        s = {"days": ["2026-09-01"], "counts": {"2026-09-02": 5, "2026-09-03": 30}, "cigs_per_day": 20, "pack_price": 20}
        self.assertEqual(hub_smoke.avoided_cigs(s), 20 + 15)
        self.assertEqual(hub_smoke.saved_yuan(s), 35.0)

    def test_wish_moves_to_the_shelf_once(self):
        s = {"days": back(9), "cigs_per_day": 20, "pack_price": 20, "goal": {"name": "耳机", "price": 150}}
        self.assertEqual(hub_smoke.goal_progress(s), {"name": "耳机", "price": 150, "saved": 200.0, "reached": True, "days_left": 0})
        s = hub_smoke.claim_goal(hub_smoke.coerce(s), "耳机", TODAY)
        self.assertEqual(s["got"], [{"name": "耳机", "price": 150.0, "date": TODAY}])
        self.assertNotIn("goal", s)
        with self.assertRaises(ValueError):                                          # 连点两下不会买两次
            hub_smoke.claim_goal(s, "耳机", TODAY)
        s = hub_smoke.apply_config(s, {"goal": {"name": "键盘", "price": 100}})
        self.assertEqual(hub_smoke.goal_progress(s)["saved"], 50.0)                  # 花掉的不再算
        with self.assertRaises(ValueError):
            hub_smoke.claim_goal(s, "键盘", TODAY)

    def test_countdown_stops_once_started(self):
        s = {"days": [], "start": "2026-09-23"}
        self.assertEqual(hub_smoke.compute_stats(s, TODAY)["days_to_start"], 3)
        self.assertEqual(hub_smoke.compute_stats(dict(s, days=[TODAY]), TODAY)["days_to_start"], 0)
        self.assertEqual(hub_smoke.compute_stats(dict(s, start=TODAY), TODAY)["days_to_start"], 0)

    def test_coerce_drops_what_it_cannot_read(self):
        raw = {"days": [TODAY], "counts": {TODAY: 3, "2026-09-01": 0, "2026-09-02": True, "x": 3, "2026-09-03": 4}, "start": "2026-02-30",
               "cravings": [{"at": "2026-09-20T10:00:00", "ok": False}, {"at": "2026-09-20T10:00:00", "ok": True}, {"at": "2026-09-20", "ok": True}, 5],
               "goal": {"name": " a\n b ", "price": 5}, "got": [{"name": "x"}, {"name": "y", "price": 2, "date": "bad"}]}
        self.assertEqual(hub_smoke.coerce(raw), {"days": [TODAY], "counts": {"2026-09-03": 4}, "goal": {"name": "a b", "price": 5.0},
                                                 "cravings": [{"at": "2026-09-20T10:00:00", "ok": True}], "got": [{"name": "y", "price": 2.0, "date": ""}]})


class ApiTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = app.test_client()

    def put(self, path, body, **kw):
        return self.client.put(path, json=body, **kw)

    def test_count_craving_and_claim(self):
        r = self.put("/api/deck/smoke/count", {"date": "2026-12-01", "count": 8})
        self.assertEqual(r.get_json()["deck"]["smoke"], {"days": [], "counts": {"2026-12-01": 8}})
        at = "2026-12-01T21:04:05"
        self.put("/api/deck/smoke/craving", {"at": at, "ok": True})
        r = self.put("/api/deck/smoke/craving", {"at": at, "ok": False})             # 改口：同一条，不是两条
        self.assertEqual(r.get_json()["deck"]["smoke"]["cravings"], [{"at": at, "ok": False}])
        r = self.put("/api/deck/smoke/craving", {"at": at, "ok": None})
        self.assertNotIn("cravings", r.get_json()["deck"]["smoke"])
        self.assertEqual(self.put("/api/deck/smoke/claim", {"name": "没有", "date": "2026-12-01"}).status_code, 400)
        for path, body in (("count", {"date": "2026-12-01"}), ("count", {"date": "bad", "count": 1}), ("count", {"date": "2099-01-01", "count": 1}),
                           ("craving", {"at": "now", "ok": True}), ("craving", {"at": at, "ok": "yes"}), ("craving", {"at": "2099-01-01T00:00:00", "ok": True})):
            self.assertEqual(self.put("/api/deck/smoke/" + path, body).status_code, 400, body)

    def test_wish_and_start_day_are_saved_and_cleared(self):
        r = self.put("/api/deck/smoke/config", {"goal": {"name": "降噪耳机", "price": 1299}, "start": "2027-01-01"})
        self.assertEqual(r.get_json()["deck"]["smoke"], {"days": [], "goal": {"name": "降噪耳机", "price": 1299.0}, "start": "2027-01-01"})
        self.assertEqual(self.put("/api/deck/smoke/config", {"goal": None, "start": None}).get_json()["deck"]["smoke"], {"days": []})
        for body in ({"goal": {"name": "x" * 21, "price": 5}}, {"goal": {"name": "x"}}, {"goal": "x"}, {"start": "明天"}, {"start": 5}):
            self.assertEqual(self.put("/api/deck/smoke/config", body).status_code, 400, body)

    def test_chat_side_can_do_the_same_with_the_token(self):
        token = "t" * 40
        hdr = {"Authorization": "Bearer " + token}
        with mock.patch.object(app_module, "SMOKE_API_TOKEN", token):
            r = self.put("/api/smoke/checkin", {"date": "2026-12-07", "count": 8}, headers=hdr)
            self.assertEqual((r.status_code, read_deck()["smoke"]["counts"]), (200, {"2026-12-07": 8}))
            r = self.put("/api/smoke/checkin", {"craving": False, "at": "2026-12-07T09:00:00"}, headers=hdr)
            self.assertEqual(r.get_json()["stats"]["cravings_lost"], 1)
            r = self.put("/api/smoke/checkin", {"start": "2027-01-01"}, headers=hdr)
            self.assertEqual(r.get_json()["stats"]["start"], "2027-01-01")
            self.assertEqual(self.put("/api/smoke/checkin", {"done": True, "count": 3}, headers=hdr).status_code, 400)
            self.assertEqual(self.put("/api/smoke/checkin", {"count": 3}, headers={"Authorization": "Bearer x"}).status_code, 403)


@unittest.skipIf(NODE is None, "未安装 node")
class PlanetScriptTest(unittest.TestCase):
    """跑的是页面真正加载的三份脚本；今天 = 2026-09-20。"""

    def run_js(self, body, smoke=None, extra=None, locked=False):
        configs = json.loads(json.dumps(RESPONSES["/api/configs"]))
        configs.update({"todos": [], "todos_locked": False, "todos_error": "", "deck_locked": locked, "deck_error": "", "admin_unlocked": not locked,
                        "deck": {"days": [], "memo": {"text": "", "updated_at": ""}, "weather": None, "clocks": None, "smoke": smoke or {"days": []}}})
        code = "\n".join([
            Path(STUB).read_text(encoding="utf-8"), "globalThis.__RESPONSES = %s;" % json.dumps(dict(RESPONSES, **{"/api/configs": configs}, **(extra or {})), ensure_ascii=False),
            "{ const inner = globalThis.fetch; globalThis.__SENT = []; globalThis.fetch = (url, opts) => { if (opts && opts.method === 'PUT') __SENT.push([String(url), JSON.parse(opts.body)]); return inner(url, opts); }; }",
            CATALOG_JS, JS, _inline_script().replace("const CAL = { now: () => new Date(),", "const CAL = { now: () => new Date(2026, 8, 20, 10, 30),"),
            "setTimeout(async () => { const out = await (async () => { %s })(); console.log('\\n@@' + JSON.stringify({ out, calls: __CALLS })); process.exit(0); }, 60);" % body])
        proc = subprocess.run([NODE], input=code, text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        got = json.loads(proc.stdout.rsplit("\n@@", 1)[1])
        self.assertEqual(got["calls"]["errors"] + got["calls"]["rejections"], [])
        return got["out"]

    def test_page_and_server_agree(self):
        """页面自己算一遍（点下去立刻有反应），服务端也算一遍（聊天里问）：两边不许说两套话。"""
        smoke = {"days": back(40, 3) + back(1, 1), "counts": {back(2)[0]: 6}, "cigs_per_day": 20, "pack_price": 21, "goal": {"name": "耳机", "price": 1299},
                 "got": [{"name": "书", "price": 60, "date": ""}], "cravings": [{"at": "2026-09-19T10:00:00", "ok": True}, {"at": "2026-09-19T11:00:00", "ok": False}]}
        page = self.run_js("const m = HubPlanet.model(); return { total: m.st.total, streak: m.st.streak, avoided_cigs: m.avoided, saved_yuan: m.saved, won: m.won, stage: m.stage.name, goal: [m.goal.ready, m.goal.daysLeft, m.goal.reached] };", smoke)
        st = hub_smoke.compute_stats(hub_smoke.coerce(smoke), TODAY)
        self.assertEqual(page, {"total": st["total"], "streak": st["streak"], "avoided_cigs": st["avoided_cigs"], "saved_yuan": st["saved_yuan"], "won": st["cravings_won"],
                                "stage": st["stage"]["name"], "goal": [st["goal"]["saved"], st["goal"]["days_left"], st["goal"]["reached"]]})

    def test_waiting_card_counts_down(self):
        out = self.run_js("return [$('smokeStreak').textContent, $('smokeUnit').textContent, $('smokeCheckText').textContent, $('planetStart').textContent, $('smokeSub').hidden, HubPlanet.summary(), $('planetStage').innerHTML.includes('<ellipse cx=\"-9\" cy=\"8\"')];",
                          {"days": [], "start": "2026-09-23"})
        self.assertEqual(out, ["3", "天后开始", "今天就开始", "9 月 23 日 · 改日子", True, "还有 3 天", True])

    def test_every_item_can_be_drawn(self):
        out = self.run_js("const svg = HubPlanet.planetSvg(HubPlanet.model()); return SMOKE_CATALOG.items.map(i => i.key).filter(k => !svg.includes(`data-planet-item=\"${k}\"`));", {"days": back(59)})
        self.assertEqual(out, [])
        for key in [x["key"] for x in CATALOG["items"] + CATALOG["eggs"]]:
            self.assertRegex(JS, r"\n    %s: '" % key)

    def test_checkin_says_what_grew(self):
        reply = {"ok": True, "deck": {"smoke": {"days": back(2)}}}
        out = self.run_js("await toggleSmokeDay(todayNum()); return [__SENT, HubPlanet.model().items.length, $('planetStage').innerHTML.includes('pl-pop')];",
                          {"days": back(2, 1)}, {"/api/deck/smoke": reply})
        self.assertEqual(out, [[["/api/deck/smoke", {"date": TODAY, "done": True}]], 3, True])
        news = self.run_js("const was = HubPlanet.model(); STATE.deck.smoke.days.push('%s'); return HubPlanet.grew(was);" % TODAY, {"days": back(5, 1)})
        self.assertEqual(news, "星球上" + CATALOG["items"][5]["did"])
        news = self.run_js("const was = HubPlanet.model(); STATE.deck.smoke.days.push('%s'); return HubPlanet.grew(was);" % TODAY, {"days": back(6, 1)})
        self.assertEqual(news, "星球变样了：" + CATALOG["stages"][2]["name"])

    def test_counting_waits_for_the_last_tap_and_rolls_back(self):
        out = self.run_js("toastUndo = () => {}; HubPlanet.bumpCount(1); HubPlanet.bumpCount(1); HubPlanet.bumpCount(1); const now = JSON.stringify(STATE.deck.smoke); await HubPlanet.sendCount(); return [now, __SENT, JSON.stringify(STATE.deck.smoke)];",
                          {"days": [TODAY]}, {"/api/deck/smoke/count": {"ok": False, "error": "磁盘满了"}})
        self.assertEqual(json.loads(out[0]), {"days": [], "counts": {TODAY: 3}})
        self.assertEqual(out[1], [["/api/deck/smoke/count", {"date": TODAY, "count": 3}]])
        self.assertEqual(json.loads(out[2]), {"days": [TODAY]})                       # 没存上：打卡还在

    def test_smoke_clears_as_you_smoke_less(self):
        fog = lambda smoke: self.run_js("return HubPlanet.model().fog;", smoke)
        base = {"cigs_per_day": 20}
        self.assertEqual(fog(dict(base, days=[])), 1)
        self.assertLess(fog(dict(base, days=[], counts={TODAY: 5})), fog(dict(base, days=[], counts={TODAY: 15})))
        self.assertEqual(fog(dict(base, days=back(9))), 0)

    def test_eggs(self):
        have = lambda smoke: self.run_js("return HubPlanet.eggsOf(HubPlanet.model());", smoke)
        self.assertEqual(have({"days": []}), [])
        ten = [{"at": "2026-09-19T10:%02d:00" % k, "ok": True} for k in range(10)]
        self.assertIn("shield", have({"days": [TODAY], "cravings": ten}))
        self.assertNotIn("shield", have({"days": [TODAY], "cravings": ten[:9]}))

    def test_wish_name_is_always_escaped(self):
        evil = '<img src=x onerror=1>'
        smoke = {"days": back(5), "cigs_per_day": 20, "pack_price": 20, "goal": {"name": evil, "price": 5000}, "got": [{"name": evil, "price": 1, "date": TODAY}]}
        out = self.run_js("HubPlanet.openDex(); return [$('planetTrack').innerHTML, $('planetDexBody').innerHTML, $('planetStage').innerHTML];", smoke)
        self.assertNotIn("<img", "".join(out))
        self.assertIn("&lt;img", out[0])
        self.assertIn("&lt;img", out[1])

    def test_locked_page_shows_nothing(self):
        out = self.run_js("HubPlanet.openDex(); HubPlanet.openCraving(); HubPlanet.bumpCount(1); return [$('smokeBox').hidden, $('planetStage').innerHTML || '', __SENT];", {"days": back(5)}, locked=True)
        self.assertEqual(out, [True, "", []])


class WiringTest(unittest.TestCase):
    def test_loaded_before_the_page_script_and_part_of_the_shell(self):
        catalog, planet = HTML.index('src="/static/smoke-catalog.js"'), HTML.index('src="/static/smoke-planet.js"')
        self.assertTrue(catalog < planet < HTML.rindex("<script>"))
        worker = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
        for name in ("smoke-catalog.js", "smoke-planet.js"):
            self.assertIn("'/static/%s'" % name, worker)
            self.assertIn(name, app_module.SHELL_FILES)

    def test_every_node_it_reaches_for_is_in_the_page(self):
        ids = set(re.findall(r"(?:\$|el|bind)\('([\w-]+)'", JS))
        self.assertGreater(len(ids), 35)
        self.assertEqual(sorted(i for i in ids if 'id="%s"' % i not in HTML), [])

    def test_only_exported_functions_are_used_by_the_page(self):
        exported = set(re.findall(r"\w+", JS[JS.rindex("return {"):]))
        used = set(re.findall(r"HubPlanet\??\.(\w+)", _inline_script())) | set(re.findall(r"\bplanet\.(\w+)\(", _inline_script()))
        self.assertGreaterEqual(len(used), 5)
        self.assertEqual(sorted(used - exported), [])

    def test_every_class_it_draws_has_a_style(self):
        names = {"is-in", "is-burnt", "is-waiting", "is-on"}
        for value in re.findall(r'class="([^"]*)"', JS):
            names |= set(re.findall(r"(?<![\w-])[a-z][\w-]*[a-z0-9](?![\w-])", re.sub(r"\$\{[^}]*\}", " ", value)))
        self.assertGreater(len(names), 25)
        self.assertEqual(sorted(n for n in names if "." + n not in CSS), [])

    def test_stays_still_and_stays_home(self):
        self.assertNotRegex(JS, r"localStorage|sessionStorage|sendBeacon|XMLHttpRequest|https?://|\bfetch\(|requestAnimationFrame|setInterval|<animate")
        for path in re.findall(r"deckApi\('([^']+)'", JS):
            self.assertTrue(path.startswith("/api/deck/smoke/"), path)


if __name__ == "__main__":
    unittest.main()
