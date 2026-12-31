# -*- coding: utf-8 -*-
"""戒烟星球：规则（hub_smoke.py）、文案（static/smoke-catalog.js）、画图和交互（static/smoke-planet.js）、计时 / 等级 / 成就 / 盒子（static/smoke-game.js）、接口。

没有 smoke-planet.js 时打卡和热力图照常，由 test_home_deck_ui.py 守着（那里不加载它）；真实浏览器里的走查在 tests/browser/verify_planet.py。"""
import json
import random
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
GAME_JS = (ROOT / "static" / "smoke-game.js").read_text(encoding="utf-8")
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "app-v3.css").read_text(encoding="utf-8")
CATALOG = hub_smoke.CATALOG
TODAY = "2026-09-20"
NOW = TODAY + "T10:30:00"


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
        self.assertEqual([s["days"] for s in CATALOG["stages"]], [1, 2, 3, 5, 7, 10, 14, 18, 21, 25, 30, 40, 50, 60, 75, 90, 120, 150, 180, 240, 300, 365])
        self.assertEqual([s["min"] for s in CATALOG["stops"]], [20, 60, 120, 180, 300, 480, 720, 960, 1440, 2160, 2880, 3600, 4320])
        for item in CATALOG["items"]:
            self.assertTrue(item["name"] and item["did"] and item["say"], item)
        for egg in CATALOG["eggs"]:
            self.assertTrue(egg["name"] and egg["hint"] and egg["say"], egg)

    def test_rewards_shape(self):
        titles = [t for s in CATALOG["series"] for _, t in s["tiers"]]
        self.assertEqual((len(CATALOG["series"]), len(titles), len(CATALOG["tasks"]), len(CATALOG["gifts"])), (15, 103, 36, 43))
        self.assertEqual(len(set(titles)), len(titles))                               # 页面靠名字找是哪一枚
        self.assertEqual({s["key"] for s in CATALOG["series"]}, set(hub_smoke.metrics({"days": []}, NOW)))
        for series in CATALOG["series"]:
            needs = [n for n, _ in series["tiers"]]
            self.assertEqual(needs, sorted(set(needs)), series["key"])
        self.assertEqual({g["slot"] for g in CATALOG["gifts"]}, set(hub_smoke.SLOTS))
        for name in ("tasks", "gifts"):
            keys = [x["key"] for x in CATALOG[name]]
            self.assertEqual(len(set(keys)), len(keys))
        for gift in CATALOG["gifts"]:
            self.assertTrue(gift["name"] and gift["say"], gift)
            for color in gift.get("v") or []:
                self.assertRegex(color, r"^(#[0-9a-f]{6}|rainbow|double)$")

    def test_missing_catalog_only_loses_the_flavour(self):
        empty = hub_smoke.load_catalog(ROOT / "nope.js")
        self.assertEqual(set(empty), set(CATALOG) - {"puff"})
        self.assertFalse(any(empty.values()))
        self.assertEqual(hub_smoke.game({"days": back(3)}, NOW, empty)["level"], 1)
        self.assertIsNone(hub_smoke.grown(3, {}))
        self.assertIsNone(hub_smoke.stage_of(3, {}))

    def test_growth_is_one_thing_a_day_then_stars(self):
        self.assertIsNone(hub_smoke.grown(0))
        self.assertEqual(hub_smoke.grown(1)["name"], CATALOG["items"][0]["name"])
        self.assertEqual(hub_smoke.grown(48)["name"], CATALOG["items"][47]["name"])
        self.assertEqual(hub_smoke.grown(50)["did"], "点亮第 2 颗星星")
        self.assertIsNone(hub_smoke.stage_of(0))
        self.assertEqual(hub_smoke.stage_of(29)["days"], 25)


class RulesTest(unittest.TestCase):
    def test_every_smoke_free_day_saves_the_usual_amount(self):
        s = {"days": back(1), "cigs_per_day": 20, "pack_price": 21}
        self.assertEqual((hub_smoke.avoided_cigs(s), hub_smoke.saved_yuan(s)), (40, 42.0))
        self.assertIsNone(hub_smoke.avoided_cigs({"days": back(1)}))
        self.assertEqual(hub_smoke.set_day(hub_smoke.set_day({"days": []}, TODAY, True), TODAY, False), {"days": []})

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
        raw = {"days": [TODAY], "counts": {"2026-09-03": 4}, "start": "2026-02-30",
               "cravings": [{"at": "2026-09-20T10:00:00", "ok": False}, {"at": "2026-09-20T10:00:00", "ok": True}, {"at": "2026-09-20", "ok": True}, 5],
               "goal": {"name": " a\n b ", "price": 5}, "got": [{"name": "x"}, {"name": "y", "price": 2, "date": "bad"}]}
        self.assertEqual(hub_smoke.coerce(raw), {"days": [TODAY], "goal": {"name": "a b", "price": 5.0},
                                                 "cravings": [{"at": "2026-09-20T10:00:00", "ok": True}], "got": [{"name": "y", "price": 2.0, "date": ""}]})


class ClockTest(unittest.TestCase):
    """离上一根多久：从哪一刻算、抽了怎么重来、改错了怎么还原。"""

    def test_where_it_counts_from(self):
        since = lambda **s: hub_smoke.run_since(dict({"days": []}, **s), NOW)
        self.assertEqual(since(), "")
        self.assertEqual(since(last="2026-09-20T08:00:00"), "2026-09-20T08:00:00")
        self.assertEqual(since(days=back(3, 1)), "2026-09-17T00:00:00")                # 没报上一根：从这轮打卡第一天算
        self.assertEqual(since(days=back(5, 3)), "")                                   # 断了
        # 约好的开始日到了：零点起自动计时，不用先点什么；隔天还没打卡就停
        self.assertEqual(since(start=TODAY), "2026-09-20T00:00:00")
        self.assertEqual(since(start="2026-09-19"), "2026-09-19T00:00:00")
        self.assertEqual((since(start="2026-09-18"), since(start="2026-09-21")), ("", ""))
        play = hub_smoke.compute_stats({"days": [], "start": TODAY}, now=NOW)
        self.assertEqual((play["elapsed_min"], play["stop"]["min"], play["next_stop"]["min"]), (630, 480, 720))

    def test_smoking_again_starts_over_but_keeps_the_record(self):
        s = {"days": back(3), "last": "2026-09-16T20:00:00"}
        lost = hub_smoke.set_craving(s, NOW, False)                                      # 没扛住 = 抽了：重新计时，今天不算
        self.assertEqual((lost["last"], lost["days"], lost["far"], lost["laps"]), (NOW, back(3, 1), 5190, 8))
        self.assertEqual(hub_smoke.set_craving(lost, NOW, False), lost)                 # 重发不会多算一段
        self.assertEqual(hub_smoke.compute_stats(lost, now="2026-09-20T10:50:00")["elapsed_min"], 20)
        self.assertEqual(hub_smoke.set_craving(s, NOW, True)["last"], s["last"])
        again = hub_smoke.set_last(s, "2026-09-20T09:00:00", NOW)                       # 自己报「刚抽完」也一样
        self.assertEqual((again["last"], again["days"]), ("2026-09-20T09:00:00", back(3, 1)))
        self.assertEqual(hub_smoke.set_craving({"days": [TODAY]}, NOW, False)["days"], [])
        waiting = hub_smoke.set_craving({"days": [], "start": "2026-09-21"}, NOW, False)     # 还没到开始日：只留个坑
        self.assertNotIn("last", waiting)

    def test_correcting_the_last_one(self):
        s = {"days": [], "last": "2026-09-20T06:00:00"}
        self.assertEqual(hub_smoke.set_last(s, "2026-09-20T05:00:00", NOW), {"days": [], "last": "2026-09-20T05:00:00"})     # 往前改 = 记错了
        self.assertEqual(hub_smoke.set_last(s, "2026-09-20T09:00:00", NOW)["far"], 180)                                       # 往后改 = 中间抽了
        off = hub_smoke.set_last(s, None, NOW)
        self.assertEqual((off.get("last"), off["far"]), (None, 270))

    def test_short_stops_pay_once(self):
        """每根都记的人不该比不抽的人攒得快：20 分钟那几站只在第一次到时给经验。"""
        s = {"days": [], "last": "2026-09-20T09:00:00"}
        once = hub_smoke.game(s, NOW)["exp"]
        self.assertEqual(hub_smoke.game(dict(hub_smoke.set_last(s, NOW, NOW)), "2026-09-20T12:00:00")["exp"], once)


class RewardTest(unittest.TestCase):
    def test_a_day_is_worth_several_boxes(self):
        level = lambda n, **more: hub_smoke.game(dict({"days": back(n, 1)}, **more), NOW)["level"]
        self.assertGreaterEqual(level(1), 6)
        self.assertGreaterEqual(level(7), 14)
        self.assertTrue(level(1) < level(3) < level(7) < level(14) < level(30) < level(100))

    def test_boxes_open_in_order_and_only_when_earned(self):
        s = {"days": back(2, 1)}
        s = hub_smoke.open_box(s, 1, NOW)
        self.assertEqual(hub_smoke.open_box(s, 1, NOW)["opened"], 1)                   # 重发不多拆
        for bad in (3, 0, True, None, 1.5):
            with self.assertRaises(ValueError):
                hub_smoke.open_box(s, bad, NOW)
        with self.assertRaises(ValueError):
            hub_smoke.open_box({"days": []}, 1, NOW)
        first, second = CATALOG["gifts"][0], CATALOG["gifts"][1]
        s = hub_smoke.set_wear(s, first["slot"], first["key"])
        self.assertEqual(s["wear"], {first["slot"]: first["key"]})
        for slot, key in ((second["slot"], second["key"]), ("hat", first["key"]), (second["slot"], first["key"])):
            with self.assertRaises(ValueError):                                          # 没拆出来的、没有的位置、放错位置
                hub_smoke.set_wear(s, slot, key)
        self.assertNotIn("wear", hub_smoke.set_wear(s, first["slot"], None))

    def test_three_small_things_a_day(self):
        three = hub_smoke.day_tasks(TODAY)
        self.assertEqual(len({t["key"] for t in three}), 3)
        self.assertNotEqual(three, hub_smoke.day_tasks("2026-09-21"))
        s = hub_smoke.set_task({"days": []}, TODAY, three[0]["key"], True)
        self.assertEqual(hub_smoke.set_task(s, TODAY, three[0]["key"], True), s)
        self.assertEqual([t["done"] for t in hub_smoke.compute_stats(s, now=NOW)["tasks_today"]], [True, False, False])
        self.assertEqual(hub_smoke.set_task(s, TODAY, three[0]["key"], False), {"days": []})
        other = next(t["key"] for t in CATALOG["tasks"] if t not in three)
        for key, done in ((other, True), ("nope", True), (None, True), (three[0]["key"], "yes")):
            with self.assertRaises(ValueError):
                hub_smoke.set_task(s, TODAY, key, done)

    def test_coerce_keeps_only_what_it_knows(self):
        junk = {"days": [], "counts": {TODAY: 3}, "last": "昨天", "far": -5, "laps": "3", "opened": 999, "tasks": {"bad": ["water"], TODAY: "x"}, "wear": {"hat": "x", "sea": 5}, "was": 7}
        got = hub_smoke.coerce(junk)
        for key in ("last", "far", "tasks", "wear", "was", "counts"):
            self.assertNotIn(key, got)


class ApiTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = app.test_client()

    def put(self, path, body, **kw):
        return self.client.put(path, json=body, **kw)

    def test_craving_and_claim(self):
        at = "2026-12-01T21:04:05"
        self.put("/api/deck/smoke/craving", {"at": at, "ok": True})
        r = self.put("/api/deck/smoke/craving", {"at": at, "ok": False})             # 改口：同一条，不是两条
        self.assertEqual((r.get_json()["deck"]["smoke"]["cravings"], r.get_json()["deck"]["smoke"]["last"]), ([{"at": at, "ok": False}], at))
        r = self.put("/api/deck/smoke/craving", {"at": at, "ok": None})
        self.assertNotIn("cravings", r.get_json()["deck"]["smoke"])
        self.assertEqual(self.put("/api/deck/smoke/claim", {"name": "没有", "date": "2026-12-01"}).status_code, 400)
        self.assertEqual(self.put("/api/deck/smoke/count", {"date": "2026-12-01", "count": 1}).status_code, 404)     # 记根数这个功能去掉了
        for path, body in (("craving", {"at": "now", "ok": True}), ("craving", {"at": at, "ok": "yes"}), ("craving", {"at": "2099-01-01T00:00:00", "ok": True})):
            self.assertEqual(self.put("/api/deck/smoke/" + path, body).status_code, 400, body)

    def test_clock_tasks_boxes_and_looks(self):
        date, at = hub_smoke.today_bjt(), hub_smoke.now_bjt()
        put = lambda path, body: self.put("/api/deck/smoke/" + path, body)
        r = put("last", {"last": "2026-01-01T08:00:00", "at": at})
        self.assertEqual(r.get_json()["deck"]["smoke"]["last"], "2026-01-01T08:00:00")
        key = hub_smoke.day_tasks(date)[0]["key"]
        self.assertEqual(put("task", {"date": date, "key": key, "done": True}).get_json()["deck"]["smoke"]["tasks"], {date: [key]})
        self.assertEqual(put("open", {"n": 1}).get_json()["deck"]["smoke"]["opened"], 1)
        gift = CATALOG["gifts"][0]
        self.assertEqual(put("wear", {"slot": gift["slot"], "key": gift["key"]}).get_json()["deck"]["smoke"]["wear"], {gift["slot"]: gift["key"]})
        r = put("craving", {"at": "2026-12-01T09:00:00", "ok": True, "hit": 12})
        self.assertEqual(r.get_json()["deck"]["smoke"]["cravings"], [{"at": "2026-12-01T09:00:00", "ok": True, "hit": 12}])
        self.assertNotIn("last", put("last", {"last": None, "at": at}).get_json()["deck"]["smoke"])
        for path, body in (("last", {"last": "2099-01-01T00:00:00"}), ("last", {"last": "昨天"}), ("last", {"last": 5}), ("task", {"date": date, "key": "nope", "done": True}),
                           ("task", {"date": "2099-01-01", "key": key, "done": True}), ("open", {"n": 99}), ("open", {}), ("wear", {"slot": "sky", "key": "snow"}),
                           ("wear", {"slot": ["sea"], "key": None}), ("craving", {"at": at, "ok": True, "hit": -1}), ("craving", {"at": at, "ok": True, "hit": "9"})):
            self.assertEqual(put(path, body).status_code, 400, (path, body))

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
            r = self.put("/api/smoke/checkin", {"date": "2026-12-07", "done": True}, headers=hdr)
            self.assertEqual((r.status_code, read_deck()["smoke"]["days"]), (200, ["2026-12-07"]))
            r = self.put("/api/smoke/checkin", {"craving": False, "at": "2026-12-07T09:00:00"}, headers=hdr)
            self.assertEqual(r.get_json()["stats"]["cravings_lost"], 1)
            r = self.put("/api/smoke/checkin", {"start": "2027-01-01"}, headers=hdr)
            self.assertEqual(r.get_json()["stats"]["start"], "2027-01-01")
            r = self.put("/api/smoke/checkin", {"last": "2026-12-08T01:00:00"}, headers=hdr).get_json()["stats"]
            self.assertEqual(r["since"], "2026-12-08T01:00:00")
            self.assertEqual(self.put("/api/smoke/checkin", {"last": "now"}, headers=hdr).get_json()["stats"]["elapsed_min"], 0)
            r = self.put("/api/smoke/checkin", {"task": r["tasks_today"][1]["key"]}, headers=hdr)
            self.assertEqual([t["done"] for t in r.get_json()["stats"]["tasks_today"]], [False, True, False])
            for body in ({"last": "2099-01-01T00:00:00"}, {"last": 5}, {"task": "nope"}):
                self.assertEqual(self.put("/api/smoke/checkin", body, headers=hdr).status_code, 400, body)
            self.assertEqual(self.put("/api/smoke/checkin", {"count": 3}, headers=hdr).status_code, 400)
            self.assertEqual(self.put("/api/smoke/checkin", {"done": True}, headers={"Authorization": "Bearer x"}).status_code, 403)


@unittest.skipIf(NODE is None, "未安装 node")
class PlanetScriptTest(unittest.TestCase):
    """跑的是页面真正加载的四份脚本；今天 = 2026-09-20。"""

    def run_js(self, body, smoke=None, extra=None, locked=False, game=True):
        configs = json.loads(json.dumps(RESPONSES["/api/configs"]))
        configs.update({"todos": [], "todos_locked": False, "todos_error": "", "deck_locked": locked, "deck_error": "", "admin_unlocked": not locked,
                        "deck": {"days": [], "memo": {"text": "", "updated_at": ""}, "weather": None, "clocks": None, "smoke": smoke or {"days": []}}})
        code = "\n".join([
            Path(STUB).read_text(encoding="utf-8"), "globalThis.__RESPONSES = %s;" % json.dumps(dict(RESPONSES, **{"/api/configs": configs}, **(extra or {})), ensure_ascii=False),
            "{ const inner = globalThis.fetch; globalThis.__SENT = []; globalThis.fetch = (url, opts) => { if (opts && opts.method === 'PUT') __SENT.push([String(url), JSON.parse(opts.body)]); return inner(url, opts); }; }",
            CATALOG_JS, GAME_JS if game else "", JS, _inline_script().replace("const CAL = { now: () => new Date(),", "const CAL = { now: () => new Date(2026, 8, 20, 10, 30),"),
            "setTimeout(async () => { const out = await (async () => { %s })(); console.log('\\n@@' + JSON.stringify({ out, calls: __CALLS })); process.exit(0); }, 60);" % body])
        proc = subprocess.run([NODE], input=code, text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        got = json.loads(proc.stdout.rsplit("\n@@", 1)[1])
        self.assertEqual(got["calls"]["errors"] + got["calls"]["rejections"], [])
        return got["out"]

    def test_page_and_server_agree(self):
        """页面自己算一遍（点下去立刻有反应），服务端也算一遍（聊天里问）：两边不许说两套话。"""
        smoke = {"days": back(40, 3) + back(1, 1), "cigs_per_day": 20, "pack_price": 21, "goal": {"name": "耳机", "price": 1299},
                 "got": [{"name": "书", "price": 60, "date": ""}], "cravings": [{"at": "2026-09-19T10:00:00", "ok": True}, {"at": "2026-09-19T11:00:00", "ok": False}]}
        page = self.run_js("const m = HubPlanet.model(); return { total: m.st.total, streak: m.st.streak, avoided_cigs: m.avoided, saved_yuan: m.saved, won: m.won, stage: m.stage.name, goal: [m.goal.ready, m.goal.daysLeft, m.goal.reached] };", smoke)
        st = hub_smoke.compute_stats(hub_smoke.coerce(smoke), TODAY)
        self.assertEqual(page, {"total": st["total"], "streak": st["streak"], "avoided_cigs": st["avoided_cigs"], "saved_yuan": st["saved_yuan"], "won": st["cravings_won"],
                                "stage": st["stage"]["name"], "goal": [st["goal"]["saved"], st["goal"]["days_left"], st["goal"]["reached"]]})

    def test_page_and_server_agree_on_the_game(self):
        """经验、等级、成就、盒子、计时：随机造一批数据，两边逐项对。"""
        rnd, samples = random.Random(20260920), [{"days": []}]
        gift, tasks = CATALOG["gifts"], CATALOG["tasks"]
        for _ in range(90):
            span = rnd.choice((2, 9, 40, 200, 500))
            some = lambda k: [back(d, d)[0] for d in rnd.sample(range(span + 1), min(k, span))]
            smoke = {"days": some(rnd.choice((0, 1, 5, span))), "far": rnd.choice((0, 500, 5000)), "laps": rnd.randint(0, 9),
                     "cravings": [{"at": "%sT%02d:%02d:00" % (rnd.choice(back(3)), rnd.randint(0, 9), k), "ok": rnd.random() < .7, "hit": rnd.choice((0, 3, 80))} for k in range(rnd.randint(0, 30))],
                     "tasks": {d: [t["key"] for t in rnd.sample(tasks, rnd.randint(1, 3))] for d in some(4)}, "opened": rnd.randint(0, 6)}
            if rnd.random() < .7:
                smoke["last"] = "%sT%02d:%02d:07" % (rnd.choice(back(span)), rnd.randint(0, 10), rnd.randint(0, 59))
            if rnd.random() < .4:
                smoke["start"] = back(rnd.randint(0, 3))[0]
            if rnd.random() < .8:
                smoke.update(cigs_per_day=rnd.randint(1, 25), pack_price=rnd.choice((7, 21, 33.3)))
            if rnd.random() < .4:
                smoke["got"] = [{"name": "书", "price": 6, "date": ""}]
            if smoke["opened"]:
                smoke["wear"] = {gift[0]["slot"]: gift[0]["key"]}
            samples.append(hub_smoke.coerce(smoke))
        page = self.run_js("""return __SAMPLES.map(s => { STATE.deck.smoke = s; const m = HubPlanet.model(); return { values: m.values, exp: m.exp, level: m.level, have: m.have, need: m.need, boxes: m.boxes, medals: m.medals.length,
            since: m.since, minutes: m.minutes, reached: m.reached, tasks: HubGame.picks(m.today).map(t => t.key), near: m.nears.length ? m.nears[0].ratio : 0, svg: HubPlanet.planetSvg(m).includes('NaN') || HubPlanet.planetSvg(m).includes('undefined') }; });""".replace("__SAMPLES", json.dumps(samples, ensure_ascii=False)))
        for smoke, got in zip(samples, page):
            play, st = hub_smoke.game(smoke, NOW), hub_smoke.compute_stats(smoke, now=NOW)
            want = {"values": hub_smoke.metrics(smoke, NOW), "exp": play["exp"], "level": play["level"], "have": play["level_have"], "need": play["level_need"], "boxes": play["boxes"], "medals": len(play["medals"]),
                    "since": st["since"], "minutes": st["elapsed_min"], "reached": sum(1 for x in CATALOG["stops"] if st["since"] and x["min"] <= st["elapsed_min"]), "tasks": [t["key"] for t in st["tasks_today"]], "svg": False}
            self.assertAlmostEqual(got.pop("near"), play["near"]["ratio"] if play["near"] else 0)
            self.assertEqual(got, want, smoke)

    def test_clock_card(self):
        look = "return [$('smokeStreak').textContent, $('smokeUnit').textContent, $('planetLastBtn').textContent, HubPlanet.summary(), $('planetStops').innerHTML, $('planetStart').hidden, $('planetSay').innerHTML];"
        out = self.run_js(look, {"days": [], "last": "2026-09-20T05:20:00"})
        self.assertEqual(out[:4] + [out[5]], ["5", "小时 10 分没抽", "上一根 05:20 ›", "5 小时", True])
        self.assertEqual(out[4].count("is-on"), 5)
        self.assertIn("下一站 八小时", out[4])
        self.assertIn("再 2 小时 50 分", out[4])
        self.assertIn(CATALOG["stops"][4]["did"], out[6])
        out = self.run_js(look, {"days": [], "last": "2026-09-20T10:20:00"})
        self.assertEqual(out[:4], ["10", "分钟没抽", "上一根 10:20 ›", "10 分钟"])
        out = self.run_js(look, {"days": back(5, 1), "last": "2026-09-14T22:00:00"})        # 过了 72 小时：回到连续天数
        self.assertEqual(out[:2] + [out[3]], ["5", "天连续", ""])
        self.assertIn("再 2 天整颗变样", out[4])
        out = self.run_js(look, {"days": []})
        self.assertIn("从上一根开始计时", out[4])
        out = self.run_js(look, {"days": [], "start": TODAY})                              # 约好的开始日：零点起自动计时
        self.assertEqual(out[:4], ["10", "小时 30 分没抽", "上一根是几点 ›", "10 小时"])
        out = self.run_js("CAL.now = () => new Date(2026, 8, 20, 0, 5); HubPlanet.redraw(); " + look, {"days": [], "start": TODAY})
        self.assertIn("就是今天，一根不抽", out[6])

    def test_clock_moves_by_the_minute_and_says_when_it_arrives(self):
        out = self.run_js("""const said = []; toast = (t) => said.push(t); toastAction = (t) => said.push(t);
            const at = (h, m) => { CAL.now = () => new Date(2026, 8, 20, h, m); HubPlanet.tick(); };
            at(10, 39); const quiet = said.length, text = $('smokeStreak').textContent; at(10, 40); return [quiet, text, said, $('smokeStreak').textContent];""", {"days": [], "last": "2026-09-20T10:20:00"})
        self.assertEqual((out[0], out[1], out[3]), (0, "19", "20"))
        self.assertEqual(len(out[2]), 1)
        self.assertIn("到站「起步」", out[2][0])

    def test_missing_days_are_offered_back(self):
        out = self.run_js("const m = HubPlanet.model(); return [m.missing.map(dayKey), $('planetStops').innerHTML.includes('有 2 天没打卡')];", {"days": [], "last": "2026-09-17T22:00:00"})
        self.assertEqual(out, [back(2, 1), True])
        out = self.run_js("return HubPlanet.model().missing.map(dayKey);", {"days": [], "start": "2026-09-19"})
        self.assertEqual(out, ["2026-09-19"])

    def test_boxes_looks_and_medals(self):
        smoke = {"days": back(9, 1), "opened": 12, "wear": {g["slot"]: g["key"] for g in reversed(CATALOG["gifts"][:12])}}
        out = self.run_js("""HubPlanet.openDex('wear'); const wear = $('planetDexBody').innerHTML; HubPlanet.openDex('medals'); const medals = $('planetDexBody').innerHTML;
            return [wear, medals, HubPlanet.planetSvg(HubPlanet.model()), $('planetBox').hidden, $('planetLevel').innerHTML, HubPlanet.model().boxes, HubPlanet.model().level];""", smoke)
        for gift in CATALOG["gifts"][:12]:
            self.assertIn(gift["name"], out[0])
        for gift in CATALOG["gifts"][12:]:
            self.assertNotIn(gift["name"], out[0])                                       # 没拆出来的不露名
        self.assertIn(smoke["wear"]["pal"] and 'data-planet-item="pal"', out[2])
        self.assertIn("Lv.%d" % out[6], out[4])
        self.assertEqual((out[3], out[5]), (False, out[6] - 1 - 12))
        self.assertEqual(out[1].count("medal-row"), 15)
        art = self.run_js("return SMOKE_CATALOG.gifts.filter(g => g.slot === 'pal' ? !HubGame.palArt[g.key] : g.slot === 'sky' ? !HubGame.skyArt(g.key, () => .5) : false).map(g => g.key);")
        self.assertEqual(art, [])

    def test_small_task_is_ticked_at_once_and_rolled_back(self):
        key = hub_smoke.day_tasks(TODAY)[0]["key"]
        out = self.run_js("""const btn = { dataset: { gameTask: '%s' } }; toast = () => {}; toastAction = () => {}; const before = JSON.stringify(STATE.deck.smoke);
            const data = await deckApi('/api/deck/smoke/task', 'PUT', { date: dayKey(todayNum()), key: btn.dataset.gameTask, done: true }); return [data.ok, before === JSON.stringify(STATE.deck.smoke), $('planetTasks').innerHTML];""" % key,
                          {"days": []}, {"/api/deck/smoke/task": {"ok": False, "error": "磁盘满了"}})
        self.assertEqual(out[:2], [False, True])
        self.assertEqual(out[2].count("aria-pressed=\"false\""), 3)

    def test_card_works_without_the_game_script(self):
        out = self.run_js("HubPlanet.tick(); HubPlanet.openDex(); return [$('smokeStreak').textContent, $('smokeUnit').textContent, HubPlanet.grew(HubPlanet.model()), $('planetDexBody').innerHTML.includes('住户'), $('planetStage').innerHTML.includes('NaN')];",
                          {"days": back(5), "last": "2026-09-14T22:00:00"}, game=False)
        self.assertEqual(out, ["6", "天连续", "", True, False])

    def test_waiting_card_counts_down(self):
        out = self.run_js("return [$('smokeStreak').textContent, $('smokeUnit').textContent, $('smokeCheckText').textContent, $('planetStart').textContent, $('smokeSub').hidden, HubPlanet.summary(), $('planetStage').innerHTML.includes('<ellipse cx=\"-11\" rx=\"3.200\"')];",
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
        def quiet(n):      # 这一天没有升级、成就、彩蛋、变样
            a, b = hub_smoke.game({"days": back(n, 1)}, NOW), hub_smoke.game({"days": back(n)}, NOW)
            return (a["level"], a["medals"], hub_smoke.stage_of(n)) == (b["level"], b["medals"], hub_smoke.stage_of(n + 1))
        n = next(k for k in range(2, 47) if quiet(k))
        news = self.run_js("const was = HubPlanet.model(); STATE.deck.smoke.days.push('%s'); return HubPlanet.grew(was, '今天的收获');" % TODAY, {"days": back(n, 1)})
        self.assertRegex(news, r"^星球上%s，\+\d+ 经验$" % CATALOG["items"][n]["did"])
        # 变样、升级、得了成就：弹「今天的收获」，一样样列出来
        out = self.run_js("const was = HubPlanet.model(); STATE.deck.smoke.days.push('%s'); const news = HubPlanet.grew(was, '今天的收获'); return [news, $('rewardTitle').textContent, $('rewardSay').textContent, $('rewardList').innerHTML];" % TODAY, {"days": back(6, 1)})
        self.assertEqual(out[:2], [None, "今天的收获"])
        self.assertRegex(out[2], r"^\+\d{3} 经验$")
        self.assertIn("星球变样了：" + CATALOG["stages"][4]["name"], out[3])
        self.assertIn("成就：", out[3])
        self.assertIn(CATALOG["items"][6]["did"], out[3])

    def test_smoke_clears_stop_by_stop(self):
        fog = lambda smoke: self.run_js("return HubPlanet.model().fog;", smoke)
        self.assertEqual(fog({"days": []}), 1)
        self.assertEqual(fog({"days": back(9)}), 0)
        self.assertLess(fog({"days": [], "last": "2026-09-19T10:00:00"}), fog({"days": [], "last": "2026-09-20T08:00:00"}))

    def test_logging_cigarettes_is_gone(self):
        """用户的目标是一根不抽：页面、脚本、样式里都不再有「记根数」。"""
        for text in (JS, GAME_JS, CATALOG_JS, HTML, CSS):
            self.assertNotRegex(text, r"planetCount|smoke/count|抽了也没事|记一下根数|is-smoked")

    def test_eggs(self):
        have = lambda smoke: self.run_js("return HubPlanet.eggsOf(HubPlanet.model());", smoke)
        self.assertEqual(have({"days": []}), [])
        ten = [{"at": "2026-09-19T10:%02d:00" % k, "ok": True} for k in range(10)]
        self.assertIn("shield", have({"days": [TODAY], "cravings": ten}))
        self.assertNotIn("shield", have({"days": [TODAY], "cravings": ten[:9]}))

    def test_wish_name_is_always_escaped(self):
        evil = '<img src=x onerror=1>'
        smoke = {"days": back(5), "cigs_per_day": 20, "pack_price": 20, "goal": {"name": evil, "price": 5000}, "got": [{"name": evil, "price": 1, "date": TODAY}]}
        out = self.run_js("HubPlanet.openDex('folk'); return [$('planetTrack').innerHTML, $('planetDexBody').innerHTML, $('planetStage').innerHTML];", smoke)
        self.assertNotIn("<img", "".join(out))
        self.assertIn("&lt;img", out[0])
        self.assertIn("&lt;img", out[1])

    def test_locked_page_shows_nothing(self):
        out = self.run_js("HubPlanet.openDex(); HubPlanet.openCraving(); return [$('smokeBox').hidden, $('planetStage').innerHTML || '', __SENT];", {"days": back(5)}, locked=True)
        self.assertEqual(out, [True, "", []])


class WiringTest(unittest.TestCase):
    def test_loaded_before_the_page_script_and_part_of_the_shell(self):
        catalog, game, planet = (HTML.index('src="/static/smoke-%s.js"' % name) for name in ("catalog", "game", "planet"))
        self.assertTrue(catalog < game < planet < HTML.rindex("<script>"))
        worker = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
        for name in ("smoke-catalog.js", "smoke-game.js", "smoke-planet.js"):
            self.assertIn("'/static/%s'" % name, worker)
            self.assertIn(name, app_module.SHELL_FILES)

    def test_every_node_it_reaches_for_is_in_the_page(self):
        ids = set(re.findall(r"(?:\$|el|bind)\('([\w-]+)'", JS + GAME_JS))
        self.assertGreater(len(ids), 48)
        self.assertEqual(sorted(i for i in ids if 'id="%s"' % i not in HTML), [])

    def test_only_exported_functions_are_used_by_the_page(self):
        exported = set(re.findall(r"\w+", JS[JS.rindex("return {"):]))
        used = set(re.findall(r"HubPlanet\??\.(\w+)", _inline_script())) | set(re.findall(r"\bplanet\.(\w+)\(", _inline_script()))
        self.assertGreaterEqual(len(used), 5)
        self.assertEqual(sorted(used - exported), [])
        self.assertEqual(sorted(set(re.findall(r"planet\(\)\.(\w+)", GAME_JS)) - exported), [])
        exported = set(re.findall(r"\w+", GAME_JS[GAME_JS.rindex("return {"):]))
        self.assertEqual(sorted(set(re.findall(r"\bG\.(\w+)", JS)) - exported), [])

    def test_every_class_it_draws_has_a_style(self):
        names = {"is-in", "is-burnt", "is-waiting", "is-on"}
        for value in re.findall(r'class="([^"]*)"', JS + GAME_JS):
            names |= set(re.findall(r"(?<![\w-])[a-z][\w-]*[a-z0-9](?![\w-])", re.sub(r"\$\{[^}]*\}", " ", value)))
        self.assertGreater(len(names), 25)
        self.assertEqual(sorted(n for n in names if "." + n not in CSS), [])

    def test_stays_still_and_stays_home(self):
        self.assertNotRegex(JS + GAME_JS, r"localStorage|sessionStorage|sendBeacon|XMLHttpRequest|https?://|\bfetch\(|requestAnimationFrame|setInterval|<animate")
        self.assertNotIn("Math.random", GAME_JS)
        self.assertNotRegex(CSS[CSS.index("/* ---------- 戒烟打卡"):CSS.index("/* 触屏按指针判断")], r"infinite|backdrop-filter")
        for path in re.findall(r"deckApi\('([^']+)'", JS + GAME_JS):
            self.assertTrue(path.startswith("/api/deck/smoke/"), path)


if __name__ == "__main__":
    unittest.main()
