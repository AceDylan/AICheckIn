import json
import unittest
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tools.city_summary import summarize


class CityTest(StoreIsolationMixin, unittest.TestCase):
    def test_only_done_and_no_text(self):
        item = dict(id=1, state='done', project='HaloWebUI', title='修复 private', at=3)
        self.assertEqual(summarize([item, item, dict(item, id=2, state='open'),
                                    dict(item, id=3, title='PMP')]), {'tower': [1, 1, 3]})

    def test_city_only_for_unlocked_users(self):
        client = app_module.app.test_client()
        snapshot = self.data_dir / 'city.json'
        snapshot.write_text(json.dumps(dict(tower=[12, 3, 4], lab=['private', 1, 3], other=[1, 0, 3])))
        with patch.object(app_module, 'ADMIN_PASSWORD', ''):
            self.assertEqual(client.get('/api/configs').get_json()['city'], {'tower': [12, 3, 4]})
            snapshot.write_text('bad')
            self.assertIsNone(client.get('/api/configs').get_json()['city'])
        snapshot.write_text('{"tower":[12, 3, 4]}')
        with patch.object(app_module, 'ADMIN_PASSWORD', 'example-long-secret-for-tests'):
            self.assertIsNone(client.get('/api/configs').get_json().get('city'))
