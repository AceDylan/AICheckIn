import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tests.test_revisit_refresh import PageScriptCase
from tools import city_summary
from tools.city_summary import summarize
from hub_city import yard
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


SECRET = 'example-long-secret-for-tests'
HALO, HUB = 'https://halo.example.test:3001', 'https://hub.example.test:5526'


class CollectTest(StoreIsolationMixin, unittest.TestCase):
    """收星币在首页就收掉：Hub 替管理员去 HaloWebUI 收，拿回来的存档当场换成新的预览。"""

    def setUp(self):
        super().setUp()
        self.client = app_module.app.test_client()
        self.snapshot = self.data_dir / 'city.json'
        self.snapshot.write_text(json.dumps({'tower': [12, 3, 4], 'yard': {'coin': 1}}))
        self.calls, self.answers = [], []
        app_module._clear_quotas_token_cache()
        self.addCleanup(app_module._clear_quotas_token_cache)
        for target in (patch.multiple(app_module, ADMIN_PASSWORD=SECRET, CHAT_URL=HALO, CHAT_SECRET='a' * 40, PUBLIC_ORIGIN=HUB, PRIVATE_MODE=False),
                       patch.object(app_module, '_quotas_http_request', self.halo)):
            target.start()
            self.addCleanup(target.stop)

    def halo(self, url, method='GET', headers=None, body=None, timeout=10):
        if url.endswith('/api/v1/hub/session'):
            return 200, {'token': 'jwt', 'expires_at': time.time() + 3600}
        self.calls.append((method, url[len(HALO):], headers['Authorization']))
        got = self.answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    def post(self, path, **headers):
        return self.client.post(path, headers=headers or {'X-Admin-Password': SECRET})

    def test_collecting_answers_with_the_new_preview_and_keeps_it(self):
        self.answers = [(200, {'coins': 4830, 'gifts': 1, 'state': SAVE['games']['mine'], 'token': 'private'})]
        resp = self.post('/api/city/collect?offset=480')
        got = resp.get_json()
        self.assertEqual((resp.status_code, resp.headers['Cache-Control'], self.calls), (200, 'no-store', [('POST', '/api/v1/hermes/orbit-collect?offset=480', 'Bearer jwt')]))
        self.assertEqual((got['coins'], got['gifts'], got['city'], got['city_yard']['coin'], got['city_yard']['gift']), (4830, 1, {'tower': [12, 3, 4]}, 59, {'tower': 70}))
        self.assertNotIn('private', resp.get_data(as_text=True))
        # Reloading, or another device, sees the same; the counts of finished work stay as they were.
        kept = json.loads(self.snapshot.read_text())
        self.assertEqual((kept['tower'], kept['yard']['coin']), ([12, 3, 4], 59))

    def test_refreshing_collects_nothing(self):
        self.answers = [(200, {'state': SAVE['games']['mine'], 'city': {}})]
        got = self.post('/api/city/refresh').get_json()
        self.assertEqual(self.calls, [('GET', '/api/v1/hermes/orbit-state', 'Bearer jwt')])
        self.assertEqual((got['ok'], got['city_yard']['coin'], 'coins' in got), (True, 59, False))

    def test_only_for_the_owner(self):
        for path in ('/api/city/collect', '/api/city/refresh'):
            self.assertEqual(self.client.post(path).status_code, 403)
            self.assertEqual(self.post(path, **{'X-Admin-Password': SECRET, 'Origin': 'https://evil.example', 'Sec-Fetch-Site': 'cross-site'}).status_code, 403)
            self.assertEqual(self.client.get(path).status_code, 405)
        self.assertEqual(self.calls, [])

    def test_says_what_went_wrong_and_leaves_the_preview_alone(self):
        before = self.snapshot.read_text()
        for answers, status, reason in (
            ([(404, {'detail': 'Not Found'})], 502, 'unsupported'),
            ([(500, None)], 502, 'upstream_error'),
            ([(403, {})], 502, 'upstream_error'),
            ([(200, {'coins': 5})], 502, 'bad_payload'),
            ([(200, {'state': {'n': {}, 'doc': [], 'own': [], 'pref': {}}})], 502, 'bad_payload'),
            ([app_module.QuotasError('timed out', status=504, reason='timeout')], 504, 'timeout'),
        ):
            self.answers = list(answers)
            resp = self.post('/api/city/collect')
            self.assertEqual((resp.status_code, resp.get_json()['ok'], resp.get_json()['reason'], self.snapshot.read_text()), (status, False, reason, before), answers)
        with patch.object(app_module, 'CHAT_SECRET', ''):
            resp = self.post('/api/city/collect')
            self.assertEqual((resp.status_code, resp.get_json()['reason']), (503, 'secret_unset'))

    def test_an_expired_session_is_renewed_once(self):
        ok = (200, {'coins': 0, 'gifts': 0, 'state': SAVE['games']['mine']})
        self.answers = [(401, {}), ok]
        self.assertTrue(self.post('/api/city/collect').get_json()['ok'])
        self.answers = [(401, {}), (401, {})]
        self.assertEqual(self.post('/api/city/collect').status_code, 502)
        self.assertEqual(len(self.calls), 4)

    def test_the_clock_of_the_browser_is_kept_within_reason(self):
        for given, sent in (('99999', 840), ('-99999', -840), ('x', 0), ('', 0)):
            self.answers = [(200, {'coins': 0, 'gifts': 0, 'state': SAVE['games']['mine']})]
            self.post('/api/city/collect?offset=' + given)
            self.assertEqual(self.calls[-1][1], '/api/v1/hermes/orbit-collect?offset=%d' % sent)

    def test_without_any_snapshot_nothing_is_made_up(self):
        self.snapshot.unlink()
        self.answers = [(200, {'coins': 3, 'gifts': 0, 'state': SAVE['games']['mine']})]
        got = self.post('/api/city/collect').get_json()
        self.assertEqual((got['coins'], got['city'], self.snapshot.exists()), (3, None, False))


PORT = """
    const HALO = 'https://halo.example', said = [], kept = new Set();
    STATE.chat = { url: HALO };
    const frame = { focus() {}, contentWindow: { postMessage: (m, to) => { assert.equal(to, HALO); said.push(m); } }, remove() {} };
    $('chatStage').querySelector = () => frame; CHAT.ready = true;
    Object.assign($('view-chat').classList, { add: (...c) => c.forEach(x => kept.add(x)), remove: (...c) => c.forEach(x => kept.delete(x)), contains: (c) => kept.has(c), toggle: (c, on) => { on ? kept.add(c) : kept.delete(c); } });
    const hear = (data, over) => { fire(WIN_ON, 'message', { source: frame.contentWindow, origin: HALO, data: { source: 'halowebui', type: 'port', ...data }, ...over }); };
    const asked = () => said.filter(m => m.type === 'open' || m.type === 'port-leave');
    const went = []; const realSwitch = switchView; switchView = (name) => { went.push(name); realSwitch(name); }; window.focus = () => {};
    const waits = []; const realTimeout = setTimeout; setTimeout = (fn, ms, ...a) => ms === PORT.askMs || ms === PORT.loadMs ? (waits.push([fn, ms]), 0) : realTimeout(fn, ms, ...a);
"""


@unittest.skipUnless(NODE, '需要 node')
class PortWindowTest(PageScriptCase):
    """进城、开荒、点楼在首页上开窗口：用的是「AI 聊天」那一个框，开没开、关没关由框里的星港说了算。"""

    def test_opens_over_the_home_page_and_closes_when_the_port_says_so(self):
        self.run_js(PORT + """
            assert.equal(openPort('/port/reclaim'), true);
            assert.deepEqual(asked(), [{ source: 'hub', type: 'open', path: '/port/reclaim', window: true }]);
            assert.ok(portOpen()); assert.equal($('portCover').hidden, false);
            assert.ok(['modal-mask', 'show'].every(c => kept.has(c)));                       // 手上有事：不自动换新版、不打字就搜
            for (const over of [{ origin: 'https://evil.example' }, { source: {} }]) hear({ open: true }, over);
            assert.equal(PORT.live, false);
            hear({ open: true, wide: true });
            assert.equal(PORT.live, true); assert.equal($('portCover').hidden, true); assert.ok(kept.has('is-wide'));
            said.length = 0; leavePort();                                                    // 玩到一半由框里先问：窗口等它答
            assert.deepEqual(asked(), [{ source: 'hub', type: 'port-leave' }]); assert.ok(portOpen());
            hear({ open: false });
            assert.ok(!portOpen()); assert.equal(kept.size, 0); assert.deepEqual(went, []);
        """)

    def test_going_elsewhere_from_inside_carries_on_in_the_chat(self):
        self.run_js(PORT + """
            openPort('/port/city'); hear({ open: true }); hear({ open: false, away: true });
            assert.ok(!portOpen()); assert.deepEqual(went, ['chat']);
        """)

    def test_a_port_that_never_opens_falls_back_to_the_chat(self):
        self.run_js(PORT + """
            openPort('/port/city'); said.length = 0;
            assert.equal(waits.at(-1)[1], PORT.askMs); waits.at(-1)[0]();
            assert.ok(!portOpen()); assert.deepEqual(went, ['chat']);
            assert.deepEqual(asked(), [{ source: 'hub', type: 'open', path: '/port/city' }]);
        """)

    def test_changing_ones_mind_while_it_opens(self):
        self.run_js(PORT + """
            openPort('/port/city'); said.length = 0;
            leavePort(); assert.ok(!portOpen()); assert.deepEqual(asked(), []);              // 还没开：直接收起
            hear({ open: true }); assert.deepEqual(asked(), [{ source: 'hub', type: 'port-leave' }]);   // 晚到的「开了」：请它关上
            assert.ok(!portOpen()); assert.deepEqual(went, []);
        """)

    def test_without_a_chat_there_is_no_window(self):
        self.run_js(PORT + """STATE.chat = null; assert.equal(openPort('/port/city'), false); assert.ok(!portOpen());""")

    def test_locking_the_page_closes_it(self):
        self.run_js(PORT + """
            openPort('/port/city'); hear({ open: true });
            fresh(d => { d.locked = true; d.chat = null; }); await loadConfigs(); await tick();
            assert.ok(!portOpen());
        """)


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
