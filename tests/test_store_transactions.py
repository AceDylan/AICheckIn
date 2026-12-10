# -*- coding: utf-8 -*-
"""配置编辑只能从锁内读到的版本提交。每个交错都通过真实 Flask 路由和临时文件。"""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module


class StoreTransactionTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write_config({"configs": [], "bookmarks": [], "link_groups": []})
        self.addCleanup(setattr, app_module, "ADMIN_PASSWORD", app_module.ADMIN_PASSWORD)
        app_module.ADMIN_PASSWORD = "transaction-test-password"

    def _client(self):
        client = app_module.app.test_client()
        client.environ_base["HTTP_X_ADMIN_PASSWORD"] = "transaction-test-password"
        return client

    def _race(self, first, second):
        """停在第一个请求读取数据后，等第二个请求尝试取事务锁，再放行。

        在只锁 write_store 的旧实现中，此时第二个请求也已经读了旧版本；在正确实现
        中，它还没机会读。这不依赖线程调度速度或反复压测来碰运气。
        """
        first_read = threading.Event()
        second_lock = threading.Event()
        local = threading.local()
        read, lock = app_module.read_store, app_module._store_lock

        def read_and_pause():
            store = read()
            if getattr(local, "first", False):
                first_read.set()
                self.assertTrue(second_lock.wait(5), "第二个请求没到达事务锁")
            return store

        class ObservedLock:
            def __enter__(self):
                if getattr(local, "first", True) is False:
                    second_lock.set()
                return lock.__enter__()

            def __exit__(self, *exc):
                return lock.__exit__(*exc)

        def run(is_first, action):
            local.first = is_first
            return action(self._client())

        with patch.object(app_module, "read_store", read_and_pause), \
             patch.object(app_module, "_store_lock", ObservedLock()), \
             ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(run, True, first)
            self.assertTrue(first_read.wait(5), "首个请求没有读取配置")
            b = pool.submit(run, False, second)
            responses = [a.result(timeout=10), b.result(timeout=10)]
        for response in responses:
            self.assertEqual(response.status_code, 200, response.get_json())
        return [resp.get_json() for resp in responses]

    @staticmethod
    def _add(name):
        return lambda client: client.post("/api/bookmarks", json={"name": name, "url": "https://example.test/" + name})

    def test_concurrent_creates_return_distinct_indices_and_persist_both(self):
        responses = self._race(self._add("first"), self._add("second"))
        self.assertEqual([entry["index"] for entry in responses], [0, 1])
        self.assertEqual([b["name"] for b in self.read_config()["bookmarks"]], ["first", "second"])

    def test_import_that_omits_bookmarks_keeps_concurrent_addition(self):
        self._race(self._add("kept"),
                   lambda client: client.post("/api/configs/import", json={"configs": [], "proxy_url": "updated"}))
        data = self.read_config()
        self.assertEqual([b["name"] for b in data["bookmarks"]], ["kept"])
        self.assertEqual(data["proxy_url"], "updated")
