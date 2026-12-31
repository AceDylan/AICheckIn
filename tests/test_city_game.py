# -*- coding: utf-8 -*-
"""数字城市的玩法：规则（static/city-rules.js）、开荒（static/city-merge.js）、存档的合并与接口（hub_city.py）。

进度快照怎么来的在 test_city.py；真实浏览器里的走查在 tests/browser/verify_city.py。"""
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module  # 须早于 app 导入
import hub_city
from tests.test_script_boot import NODE

ROOT = Path(__file__).resolve().parents[1]
CITY = {"tower": [72, 13, 1798728544, 40, 1], "lab": [23, 5, 1798723417, 9, 0], "port": [45, 4, 1798702255, 20, 3], "studio": [1, 0, 1798365343, 1, 0]}


def node(code, **data):
    """在 node 里加载两份规则，跑 code，取它最后 out(...) 的东西。"""
    files = "".join("require(%s);" % json.dumps(str(ROOT / "static" / name)) for name in ("city-rules.js", "city-merge.js"))
    head = "const assert = require('assert'); %s const R = CityRules, M = CityMerge.rules, CITY = %s, DATA = %s; const out = (v) => console.log(JSON.stringify(v));" % (files, json.dumps(CITY), json.dumps(data))
    done = subprocess.run([NODE, "-e", head + code], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout) if done.stdout.strip() else None


@unittest.skipUnless(NODE, "需要 node")
class RulesTest(unittest.TestCase):
    def test_every_picture_exists_and_nothing_is_left_over(self):
        want = set(node("out([...R.DECOS.map(d => d.art), ...M.PIECES.filter(Boolean).map(p => 'm-' + p), ...R.LOTS.flatMap(l => [1, 2, 3].map(t => l.id + '-' + t))])"))
        want |= {"sea", "coin", "d-gift", "d-site", "d-sign", "pilot-0", "pilot-1", "pilot-2"}
        self.assertEqual({p.stem for p in (ROOT / "static" / "city").iterdir()}, want)

    def test_buildings_follow_the_real_counts_only(self):
        got = node("""const s = R.fresh(), st = R.stats(CITY, s), by = Object.fromEntries(st.lots.map(l => [l.lot.id, [l.level, l.tier, l.done, l.open, l.fresh]]));
            R.earn(s, 99999); R.give(s, 'castle'); R.put(s, '9-9', 'castle', 1);
            assert.deepEqual(R.stats(CITY, s).lots.map(l => l.level), st.lots.map(l => l.level)); out(by);""")
        self.assertEqual(got["tower"], [8, 3, 72, 1, 72])
        self.assertEqual(got["port"], [7, 2, 45, 3, 45])
        self.assertEqual(got["radar"], [0, 1, 0, 0, 0])

    def test_parcels_and_coins_cannot_be_taken_twice(self):
        node("""const s = R.fresh(), H = 3600000, now = 1.8e12;
            assert.equal(R.openParcel(CITY, s, 'lab'), 23 * R.PER_ITEM); assert.equal(R.openParcel(CITY, s, 'lab'), 0); assert.equal(R.openParcel(CITY, s, 'radar'), 0);
            const first = R.collect(CITY, s, now, '2027-01-01'); assert.ok(first > 0); assert.equal(R.collect(CITY, s, now, '2027-01-01'), 0);
            const a = R.waiting(R.stats(CITY, s), s, now + 2 * H), b = R.waiting(R.stats(CITY, s), s, now + 10 * H), c = R.waiting(R.stats(CITY, s), s, now + 90 * H);
            assert.ok(a > 0 && b > a); assert.equal(b, c);      // 存满十小时为止
            assert.equal(s.day['2027-01-01'].tax, 1);""")

    def test_decorating(self):
        node("""const s = R.fresh(), c0 = R.coins(s);
            assert.equal(R.buyDeco(CITY, s, 'carousel'), false);                    // 等级不够
            assert.equal(R.put(s, '9-9', 'tree', 1), false);                        // 仓库里没有
            assert.ok(R.buyDeco(CITY, s, 'tree')); assert.equal(R.coins(s), c0 - 40); assert.ok(R.decoPrice(s, 'tree') > 40);
            assert.ok(R.put(s, '9-9', 'tree', 1)); assert.equal(R.stock(s).tree, 0);
            for (const bad of ['9-9', '8-9', '5-5', '1-1', '20-20']) { R.give(s, 'lamp'); assert.equal(R.put(s, bad, 'lamp', 1), false, bad); }   // 占了、是路、是楼、还是海
            R.give(s, 'tulip'); const alone = R.charmAt(R.placed(s), '9-9'); R.put(s, '10-9', 'tulip', 1); assert.ok(R.charmAt(R.placed(s), '9-9') > alone);
            assert.equal(R.take(s, '9-9', 1), 'tree'); assert.equal(R.stock(s).tree, 1); assert.equal(R.take(s, '9-9', 1), '');
            s.own.tulip = 0; assert.deepEqual(R.placed(s), {});                     // 摆出来的不能比拥有的多""")

    def test_land_grows_outwards_and_roads_follow(self):
        node("""const s = R.fresh(); R.earn(s, 1e6);
            assert.equal(R.landOffers(s).length, 12); assert.equal(R.buyLand(s, '0-0'), false); assert.equal(R.hasTile(R.landSet(s), 2, 9), false);
            assert.ok(R.buyLand(s, '0-2')); assert.equal(R.buyLand(s, '0-2'), false); assert.ok(R.hasTile(R.landSet(s), 2, 9) && R.hasTile(R.landSet(s), 0, 8));
            const spent = s.n.spent; assert.ok(R.landPrice(1) > R.landPrice(0) && spent === R.landPrice(0));
            while (R.landOffers(s).length) assert.ok(R.buyLand(s, R.landOffers(s)[0])); assert.equal(R.landSet(s).size, 25);""")

    def test_wishes_can_all_be_met_and_pay_once(self):
        node("""const lots = R.LOTS.map(l => l.id);
            for (let i = 0; i < 400; i++) for (const lv of [1, 4, 9, 15]) {
                const w = R.wishOf([i, lv, 0]); assert.deepEqual(w, R.wishOf([i, lv, 0]));
                assert.ok(w.title && w.say && w.coins >= 60 && w.coins % 10 === 0, JSON.stringify(w));
                for (const k of [w.a, w.b]) if (k) { const d = R.DECO.get(k); assert.ok(d && d.level <= lv, w.title); }
                if (w.lot) assert.ok(lots.includes(w.lot));
            }
            const s = R.fresh(); assert.ok(R.fillWishes(CITY, s, 1)); assert.equal(R.fillWishes(CITY, s, 1), false);
            assert.equal(R.claimWish(CITY, s, 0, 2), null);
            s.own.tree = 3; R.put(s, '9-9', 'tree', 1); R.put(s, '10-9', 'tree', 1); R.put(s, '11-9', 'tree', 1);
            const c = R.coins(s), got = R.claimWish(CITY, s, 0, 2); assert.equal(R.coins(s), c + got.coins); assert.equal(R.claimWish(CITY, s, 0, 2), null);
            assert.equal(s.wish.slots.length, 3); assert.equal(new Set(s.wish.slots.map(x => x[0])).size, 3);""")

    def test_today_needs_something_real(self):
        node("""const s = R.fresh(), d = '2027-01-01'; R.addDay(s, d, 'tax'); R.addDay(s, d, 'merge', 30);
            assert.equal(R.boxReady(s, d, false), false); assert.equal(R.openBox(CITY, s, d, false), null);
            const got = R.openBox(CITY, s, d, true, () => .5); assert.ok(got.coins > 0 && s.own[got.gift] === 1); assert.equal(R.openBox(CITY, s, d, true), null);""")


@unittest.skipUnless(NODE, "需要 node")
class MergeTest(unittest.TestCase):
    def test_three_make_the_next_and_chains_run_on(self):
        node("""const run = M.start({ now: 1, seed: 7 }); run.b.fill(0); Object.assign(run, { cur: 1, score: 0, coins: 0 });
            run.b[0] = run.b[1] = 1; run.b[8] = run.b[14] = 2; run.b[3] = run.b[4] = 3;
            const { run: next, events } = M.play(run, 2, 5), merges = events.filter(e => e.type === 'merge');
            assert.deepEqual(merges.map(e => [e.made, e.size]), [[2, 3], [3, 3], [4, 3]]); assert.equal(next.b[2], 4);
            assert.equal(next.b.filter(p => p && p !== M.SLIME).length, 1); assert.ok(next.score > 0 && next.coins > 0 && next.top === 4 && next.turn === 1);
            assert.equal(run.b[2], 0);                                      // 旧的一份没被动过，退一步靠它
            assert.equal(M.play(run, 0, 5), null);""")

    def test_crystal_hammer_slime_and_chests(self):
        node("""const blank = (cur, put) => { const run = M.start({ now: 1, seed: 3 }); run.b.fill(0); Object.assign(run, { cur, hold: 0 }); for (const [c, p] of put) run.b[c] = p; return run; };
            assert.equal(M.play(blank(M.CRYSTAL, [[0, 2], [2, 2], [7, 1], [13, 1]]), 1, 1).run.b[1], 3);       // 两组都能合时挑高级的
            assert.equal(M.play(blank(M.CRYSTAL, [[0, 2]]), 20, 1).run.b[20], M.ROCK);
            assert.equal(M.play(blank(M.HAMMER, [[0, 5]]), 0, 1).run.b[0], 0); assert.equal(M.play(blank(M.HAMMER, [[0, 5]]), 1, 1), null);
            const trapped = M.play(blank(1, [[0, M.SLIME], [1, 4]]), 6, 1).run; assert.equal(trapped.b[0], M.JELLY);
            const open = M.play(blank(1, [[0, M.CHEST]]), 0, 1).run; assert.equal(open.b[0], 0); assert.equal(open.coins, M.OPEN[M.CHEST]); assert.equal(open.turn, 0);
            const full = blank(1, Array.from({ length: 36 }, (_, c) => [c, c % 2 ? 5 : 4])); full.b[35] = 0; full.b[0] = 6; const done = M.play(full, 35, 1).run; assert.ok(done.over || done.cur === M.HAMMER);
            assert.equal(M.keepsake(full), 'villa'); assert.equal(M.keepsake(blank(1, [[0, 3]])), '');""")

    def test_a_board_starts_quiet_and_is_the_same_for_the_same_day(self):
        node("""for (let seed = 1; seed < 60; seed++) for (const kind of ['free', 'day']) { const run = M.start({ now: 1, seed, kind, date: '2027-01-01' }); run.b.forEach((p, c) => assert.ok(!p || !M.canMerge(run.b, c, p))); }
            const g = M.dayGoal('2027-01-01'); assert.deepEqual(M.start({ now: 1, seed: g.seed, kind: 'day' }), M.start({ now: 1, seed: M.dayGoal('2027-01-01').seed, kind: 'day' })); assert.ok(g.piece >= 5 && g.coins > 0);""")


class SaveTest(StoreIsolationMixin, unittest.TestCase):
    def sample(self, **more):
        return dict({"n": {"earned": 900, "spent": 200}, "seen": {"tower": 70}, "own": {"tree": 2}, "land": ["0-2"], "spot": {"at": 10, "map": {"9-9": "tree"}},
                     "tax": 5, "day": {"2027-01-01": {"tax": 1}}, "wish": {"at": 3, "slots": [[0, 1, 0]]}, "run": None}, **more)

    def test_bad_input_is_dropped_not_raised(self):
        for junk in (None, [], "x", {"n": [1], "land": "0-2", "spot": {"map": []}, "run": {"b": [1]}, "wish": {"slots": [[1]]}, "day": {"x": 1}}):
            self.assertEqual(hub_city.coerce(junk), hub_city.coerce({}))
        kept = hub_city.coerce(self.sample(n={"earned": 5, "BAD": 1, "neg": -1, "flag": True, "text": "1"}, land=["0-2", "9-9", "0-2"],
                                           spot={"at": 1, "map": {"9-9": "tree", "21-1": "tree", "9-10": "<b>"}}))
        self.assertEqual((kept["n"], kept["land"], kept["spot"]["map"]), ({"earned": 5}, ["0-2"], {"9-9": "tree"}))

    def test_two_devices_lose_nothing_and_a_repeat_changes_nothing(self):
        phone = hub_city.coerce(self.sample())
        desk = hub_city.coerce(self.sample(n={"earned": 700, "spent": 300, "merges": 4}, own={"lamp": 1}, land=["2-4"], spot={"at": 20, "map": {"9-10": "lamp"}}, wish={"at": 1, "slots": []}))
        both = hub_city.join(phone, desk)
        self.assertEqual(both["n"], {"earned": 900, "spent": 300, "merges": 4})
        self.assertEqual((both["own"], both["land"], both["spot"]["map"], both["wish"]["slots"]), ({"tree": 2, "lamp": 1}, ["0-2", "2-4"], {"9-10": "lamp"}, [[0, 1, 0]]))
        self.assertEqual(hub_city.join(both, desk), both)
        self.assertEqual(hub_city.join(both, phone), both)

    @unittest.skipUnless(NODE, "需要 node")
    def test_the_page_joins_the_same_way_and_its_save_survives_the_server(self):
        a, b = hub_city.coerce(self.sample()), hub_city.coerce(self.sample(n={"earned": 1, "m4": 2}, own={"lamp": 1}, spot={"at": 99, "map": {}}, day={"2027-01-02": {"merge": 3}}))
        self.assertEqual(node("out(R.join(DATA.a, DATA.b))", a=a, b=b), hub_city.join(a, b))
        played = node("""const s = R.fresh(); R.fillWishes(CITY, s, 1.8e12); R.collect(CITY, s, 1.8e12, '2027-01-01'); R.openParcel(CITY, s, 'tower'); R.buyDeco(CITY, s, 'tree'); R.put(s, '9-9', 'tree', 1.8e12); R.buyLand(s, '0-2');
            let run = M.start({ now: 1.8e12, seed: 4294967295, kind: 'day', date: '2027-01-01' }); run = M.play(run, run.b.indexOf(0), 1.8e12).run; s.run = Object.assign(run, { paid: 0 }); out(s);""")
        self.assertEqual(hub_city.coerce(played), played)

    def test_api(self):
        client = app_module.app.test_client()
        with patch.object(app_module, "ADMIN_PASSWORD", ""):
            self.assertEqual(client.get("/api/configs").get_json()["city_game"], hub_city.coerce({}))
            self.assertEqual(client.put("/api/city/game", json={"save": 3}).status_code, 400)
            first = client.put("/api/city/game", json={"save": self.sample()}).get_json()
            self.assertTrue(first["ok"])
            again = client.put("/api/city/game", json={"save": self.sample(n={"earned": 100}, junk="x")}).get_json()
            self.assertEqual(again["save"], first["save"])
            self.assertEqual(client.get("/api/configs").get_json()["city_game"], first["save"])
            self.assertFalse((self.data_dir / "deck.json").exists())       # 打卡的那份不受影响
            (self.data_dir / "city_game.json").write_text("{bad")
            self.assertEqual(client.get("/api/configs").get_json()["city_game"], hub_city.coerce({}))
        with patch.object(app_module, "ADMIN_PASSWORD", "example-long-secret-for-tests"):
            self.assertEqual(client.put("/api/city/game", json={"save": self.sample()}).status_code, 403)


class WiringTest(unittest.TestCase):
    def test_shell_lists_every_city_file(self):
        """漏一个，离线或部署后就会新旧混用。"""
        sw = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
        for path in sorted((ROOT / "static").glob("city*.*")):
            self.assertIn("'/static/%s'" % path.name, sw)
            self.assertIn(path.name, app_module.SHELL_FILES)

    def test_no_endless_animation_and_no_blur(self):
        css = (ROOT / "static" / "city-room.css").read_text(encoding="utf-8")
        self.assertNotIn("infinite", css)
        self.assertNotIn("backdrop-filter", css)
