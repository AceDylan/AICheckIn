import json
import unittest
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tools.city_summary import summarize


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
            dict(item, id=3, title='PMP 错题'),
            old, cam, misc,
        ], now=now)
        self.assertEqual(res, {
            'tower': [1, 1, now - 3600, 1],
            'library': [1, 0, now - 10 * 86400, 0],
            'studio': [1, 0, now - 1800, 1],
            'port': [1, 0, now - 1800, 1],
        })

    def test_city_only_for_unlocked_users(self):
        client = app_module.app.test_client()
        snapshot = self.data_dir / 'city.json'
        # Accepts both legacy 3-int and new 4-int rows; rejects text, unknown keys, and inconsistent counts.
        snapshot.write_text(json.dumps(dict(
            tower=[12, 3, 4],
            plaza=[18, 2, 100, 5],
            power=[5, 1, 100, 9],
            lab=['private', 1, 3],
            other=[1, 0, 3],
        )))
        with patch.object(app_module, 'ADMIN_PASSWORD', ''):
            self.assertEqual(
                client.get('/api/configs').get_json()['city'],
                {'tower': [12, 3, 4], 'plaza': [18, 2, 100, 5]},
            )
            snapshot.write_text('bad')
            self.assertIsNone(client.get('/api/configs').get_json()['city'])
        snapshot.write_text('{"tower":[12, 3, 4]}')
        with patch.object(app_module, 'ADMIN_PASSWORD', 'example-long-secret-for-tests'):
            self.assertIsNone(client.get('/api/configs').get_json().get('city'))
