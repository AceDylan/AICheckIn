import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tools import city_summary
from tools.city_summary import summarize, yard
from tests.test_script_boot import NODE

with patch.dict(sys.modules, city_summary=city_summary):  # installed side by side, imported by bare name
    from tools import sync_city

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_798_720_000
SAVE = {'games': {
    'older': {'at': 5, 'n': {'gift.tower': 1}, 'own': ['plot.0-0'], 'doc': {}},
    'mine': {'at': 9, 'n': {'gift.tower': 70, 'coin.in': 99, 'coin.out': 40, 'lv.aqua': 5, 'heart.1': 3}, 'own': ['plot.2-4', 'plot.9-9', 'port.3'],
             'pref': {'yard.deck': 'mint', 'yard.hour': 'night', 'yard.talk': 'off', 'st.task': 'space', 'yard.things': '<b>'},
             'doc': {'base': {'at': 9, 'v': 'dock@2.2 road@21.1 lamp@29.9f castle@30.10 tree@5.5 tree@9.9 private text@1'}}},
}}


class CityTest(StoreIsolationMixin, unittest.TestCase):
    def test_only_done_and_no_text(self):
        now = 1_798_720_000
        item = dict(id=1, state='done', project='HaloWebUI', title='修复 private', at=now - 3600)
        old = dict(id=4, state='done', project='', title='知识库自动提交前先拉取', at=now - 10 * 86400)
        cam = dict(id=5, state='done', project='', title='原生相机代按助手', at=now - 1800)
        misc = dict(id=6, state='done', project='', title='清理过期路由规则', at=now - 1800)
        res = summarize([
            item, item,
            dict(item, id=2, state='open'),
            dict(item, id=3, title='PMP 错题'), dict(item, id=7, state='open', title='PMP 刷题'), dict(item, id=8, state='dropped'),
            old, cam, misc,
        ], now=now)
        self.assertEqual(res, {
            'tower': [1, 1, now - 3600, 1, 1],      # 第 5 个数：还等着用户拿主意的（id=2）
            'library': [1, 0, now - 10 * 86400, 0, 0],
            'studio': [1, 0, now - 1800, 1, 0],
            'port': [1, 0, now - 1800, 1, 0],
        })

    def test_finished_items_stay_after_the_source_forgets_them(self):
        now = 1_798_720_000
        with tempfile.TemporaryDirectory() as tmp:
            source, receipt, ledger = (Path(tmp) / name for name in ('source.json', 'receipt.json', 'ledger.json'))
            sent = []

            def sync(*items):
                source.write_text(json.dumps({'items': items}))
                with patch.object(sync_city.subprocess, 'run', lambda args, **_kw: sent.append(args)), \
                        patch.object(city_summary.time, 'time', lambda: now):
                    sync_city.main(source, 'ctl', 'host', receipt, ledger, Path(tmp) / 'no-halo')
                return json.loads(receipt.read_text())

            one = dict(id=1, state='done', project='HaloWebUI', title='修复 secret words', at=now - 20 * 86400)
            two = dict(id=2, state='done', project='Hermes', title='b', at=now - 60)
            self.assertEqual(sync(one, two), {'tower': [1, 1, now - 20 * 86400, 0, 0], 'lab': [1, 0, now - 60, 1, 0]})
            self.assertNotIn('secret', ledger.read_text())
            # Item 1 is forgotten by the source: still counted, and nothing new to send.
            self.assertEqual(sync(two)['tower'], [1, 1, now - 20 * 86400, 0, 0])
            self.assertEqual(len(sent), 1)
            # One taken back by the user is no longer done.
            self.assertEqual(sync(dict(two, state='open')), {'tower': [1, 1, now - 20 * 86400, 0, 0], 'lab': [0, 0, 0, 0, 1]})
            # A damaged ledger must stop the run, not restart the count.
            ledger.write_text('{"1": [')
            with self.assertRaises(ValueError):
                sync(two)
            self.assertEqual(len(sent), 2)

    def test_halowebui_gets_the_counts_and_the_hub_what_stands_in_the_city(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, receipt, ledger, halo = (Path(tmp) / name for name in ('source.json', 'receipt.json', 'ledger.json', 'halo'))
            halo.mkdir()
            source.write_text(json.dumps({'items': [dict(id=1, state='done', project='Hub', title='a', at=NOW - 60)]}))

            def sync():
                with patch.object(sync_city.subprocess, 'run'), patch.object(city_summary.time, 'time', lambda: NOW):
                    sync_city.main(source, 'ctl', 'host', receipt, ledger, halo)
                return json.loads(receipt.read_text())

            rows = {'plaza': [1, 0, NOW - 60, 1, 0]}
            self.assertEqual(sync(), rows)          # nobody has played yet: the houses alone
            self.assertEqual(json.loads((halo / 'orbit_city.json').read_text()), rows)
            (halo / 'orbit_state.json').write_text(json.dumps(SAVE))
            self.assertEqual(sync(), {**rows, 'yard': yard(SAVE)})
            self.assertEqual(json.loads((halo / 'orbit_city.json').read_text()), rows)

    def test_the_yard_is_the_newest_save_in_cells_of_the_city(self):
        # 9.9 lies beside the deck of 8 × 8: water. Of the settings only what shows in a picture goes along.
        self.assertEqual(yard(SAVE), {
            'land': ['2-4'], 'map': {'1-1': 'road', '9-9': 'lamp.f', '10-10': 'castle'}, 'gift': {'tower': 70},
            'deck': {'size': 8, 'map': {'2-2': 'dock', '5-5': 'tree'}, 'level': {'aqua': 5, 'dock': 1}},
            'look': {'deck': 'mint', 'hour': 'night'}, 'coin': 59,
        })
        self.assertIsNone(yard({'games': {}}))

    def test_what_lies_in_the_till_can_be_reckoned_once_halowebui_wrote_the_rate(self):
        def till(at, text):
            return yard({'games': {'x': {'at': 1, 'n': {'base.at': at}, 'doc': {'till': {'v': text, 'at': 1}}}}}).get('till')
        self.assertEqual(till(NOW, '717'), [717, NOW])
        for at, text in ((NOW, ''), (NOW, '7e3'), (NOW, '-5'), (NOW, 7.5), (0, '717')):
            self.assertIsNone(till(at, text))

    def test_a_deck_nobody_moved_anything_on_stands_as_it_was_given(self):
        got = yard({'games': {'new': {'at': 1, 'n': {'base.land': 9}}}})
        self.assertEqual((got['deck']['size'], got['deck']['map']['3-3'], len(got['deck']['map']), got['map'], got['coin']), (18, 'dock', 7, {}, 0))

    def test_city_only_for_unlocked_users(self):
        client = app_module.app.test_client()
        snapshot = self.data_dir / 'city.json'
        # Accepts 3-, 4- and 5-int rows (older snapshots stay readable); rejects text, unknown keys, and inconsistent counts.
        snapshot.write_text(json.dumps(dict(
            tower=[12, 3, 4],
            plaza=[18, 2, 100, 5],
            power=[5, 1, 100, 9],
            lab=['private', 1, 3], port=[45, 4, 100, 45, 3], radar=[0, 0, 0, 0, 2], studio=[1, 0, 3, 1, 'x'],
            other=[1, 0, 3],
            yard=dict(land=['2-4', '9-9', 3], map={'9-9': 'lamp.f', '30-1': 'tree', '1-1': '../x'}, gift=dict(tower=3, other=1, lab='x'), note='private',
                      deck=dict(size=10, map={'2-2': 'dock', '3-9': '<b>', 'x': 'tree'}, level={'dock': 2, 'aqua': -1, 'A B': 3}, note='private'),
                      look=dict(deck='mint', hour=3, note='private', people='"x'), coin=59, till=[717, 1000]),
        )))
        with patch.object(app_module, 'ADMIN_PASSWORD', ''):
            self.assertEqual(
                client.get('/api/configs').get_json()['city'],
                {'tower': [12, 3, 4], 'plaza': [18, 2, 100, 5], 'port': [45, 4, 100, 45, 3], 'radar': [0, 0, 0, 0, 2]},
            )
            self.assertEqual(client.get('/api/configs').get_json()['city_yard'], {
                'land': ['2-4'], 'map': {'9-9': 'lamp.f'}, 'gift': {'tower': 3}, 'look': {'deck': 'mint'}, 'coin': 59, 'till': [717, 1000],
                'deck': {'size': 10, 'map': {'2-2': 'dock'}, 'level': {'dock': 2}},
            })
            # A snapshot from before the deck came along, and damaged parts: what is left still shows.
            snapshot.write_text(json.dumps(dict(tower=[1, 0, 1], yard=dict(land=['2-4'], map=[], gift=3, deck=dict(size='8'), look=[], coin=-1, till=[7, 'x']))))
            self.assertEqual(client.get('/api/configs').get_json()['city_yard'], {'land': ['2-4'], 'map': {}, 'gift': {}, 'look': {}})
            snapshot.write_text('bad')
            self.assertIsNone(client.get('/api/configs').get_json()['city'])
            self.assertIsNone(client.get('/api/configs').get_json()['city_yard'])
        snapshot.write_text('{"tower":[12, 3, 4]}')
        with patch.object(app_module, 'ADMIN_PASSWORD', 'example-long-secret-for-tests'):
            locked = client.get('/api/configs').get_json()
            self.assertIsNone(locked.get('city'))
            self.assertIsNone(locked.get('city_yard'))


@unittest.skipUnless(NODE, '需要 node')
class CardTest(unittest.TestCase):
    def card(self, code):
        head = 'const assert = require("assert"); globalThis.document = { addEventListener() {} }; require(%s); const C = HubCity; const out = (v) => console.log(JSON.stringify(v));' % json.dumps(str(ROOT / 'static' / 'city.js'))
        done = subprocess.run([NODE, '-e', head + code], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    def test_every_picture_exists_and_nothing_is_left_over(self):
        want = set(self.card('out([...C.LOTS.flatMap(l => [1, 2, 3].map(t => `${l.id}-${t}`)), ...C.BUILDINGS.flatMap(b => [`bld-${b}-0`, `bld-${b}-1`]), ...C.PARTS])')) \
            | {'sky', 'gift', 'site', 'icon-coin', 'pilot-0', 'pilot-1', 'pilot-2'}
        have = {p.stem for p in (ROOT / 'static' / 'city').iterdir()}
        self.assertEqual({name for name in have if not name.startswith('deco-')}, want)
        kinds = {name[5:] for name in have if name.startswith('deco-')}
        self.assertLessEqual(set(self.card('out([...Object.keys(C.WIDTHS), ...Object.keys(C.POP), ...Object.keys(C.LIGHTS)])')), kinds)
        self.assertTrue(all(re.fullmatch('[a-z]{1,16}', kind) for kind in kinds))

    def test_floors_follow_the_real_counts(self):
        got = self.card("""const st = C.model({ tower: [117, 9, 1, 90, 2], radar: [3, 0, 1, 3, 0] }, { land: ['2-4'], map: { '9-9': 'lamp.f', '10-10': 'castle', '5-5': 'tree', '4-4': 'tree', '1-1': 'tree', '9-10': 'road' }, gift: { tower: 100 } });
            out([st.floors, st.pop, st.fresh, st.open, st.week, st.things, [...st.roads], st.lots.map(l => l.tier), st.land.size, C.model({ tower: [5, 0, 1, 0, 0] }, null).fresh, st.size, st.bridge]);""")
        # 1-1 lies in the sea, 5-5 under a house, 4-4 on a road: not drawn. Without a save no gifts are claimed to wait.
        # The city begins at 20 of the map it shares with the deck; an old snapshot has no deck, and so no bridge.
        self.assertEqual(got, [12, 80, 20, 2, 93, [{'x': 29, 'y': 9, 'kind': 'lamp', 'flip': True}, {'x': 30, 'y': 10, 'kind': 'castle', 'flip': False}], ['29-10'], [3, 1, 1, 1, 1, 1, 1, 1], 10, 0, 0, []])

    def test_the_deck_and_its_bridge_belong_to_the_picture(self):
        got = self.card("""const st = C.model({}, { deck: { size: 10, map: { '2-2': 'dock', '4-4': 'aqua', '9-8': 'road', '8-8': 'road', '12-1': 'tree' }, level: { aqua: 5 } } });
            const ways = (area) => C.waysOf(st, area);
            out([st.things, st.bridge[0], st.bridge.at(-1), [...ways('deck').keys()], ways('city').has('9-8'), ways('city').has('24-8'), ways('all').has('15-8')]);""")
        # 12-1 would float beside a deck of 10 × 10. A building counts as raised once even when its level is unknown.
        self.assertEqual(got, [[{'x': 2, 'y': 2, 'kind': 'dock', 'flip': False, 'level': 1}, {'x': 4, 'y': 4, 'kind': 'aqua', 'flip': False, 'level': 5}],
                               [10, 8], [23, 8], ['9-8', '8-8'], False, True, True])
