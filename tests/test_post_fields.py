# -*- coding: utf-8 -*-
"""看板里用 POST 取值的字段，和 GET 一样走 curl_cffi（带浏览器 TLS 指纹，支持 SOCKS 代理）。

以前 POST 只走标准库 urllib：遇到按 TLS 指纹拦请求的站点容易被挡，配了 SOCKS 代理则直接报「暂不支持」。
没装 curl_cffi 时照旧退回 urllib。
"""
import json
import unittest
from unittest.mock import patch

from tests._support import app_module  # noqa: F401  须早于 app 导入
import gyqd  # noqa: E402

CFG = {"method": "POST", "url": "https://api.example/balance", "headers": {"X-Key": "k"},
       "body": '{"q": "余额"}', "json_path": "data.balance"}


class FakeClient(object):
    def __init__(self, status=200, text='{"data": {"balance": 12.5}}', curl=True, boom=None):
        self.curl_requests = object() if curl else None
        self.status, self.text, self.boom = status, text, boom
        self.calls = []

    def _fetch_raw(self, method, url, headers, timeout, data=None):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "data": data})
        if self.boom:
            raise self.boom
        return self.status, self.text, ""


class PostFieldTest(unittest.TestCase):
    def fetch(self, client, proxy=""):
        with patch.object(app_module, "_build_client", return_value=client), \
                patch.object(app_module, "_fetch_url", side_effect=AssertionError("不该走 urllib")) as legacy:
            return app_module._fetch_json_value(dict(CFG), proxy), legacy

    def test_post_goes_through_the_curl_client_with_its_body(self):
        client = FakeClient()
        (value, err), _ = self.fetch(client)
        self.assertEqual(value, 12.5)
        self.assertFalse(err)
        call = client.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(json.loads(call["data"].decode("utf-8")), {"q": "余额"})
        self.assertEqual(call["headers"].get("content-type"), "application/json")
        self.assertEqual(call["headers"].get("X-Key"), "k")

    def test_own_content_type_is_kept(self):
        client = FakeClient()
        cfg = dict(CFG, headers={"Content-Type": "application/x-www-form-urlencoded"}, body="a=1")
        with patch.object(app_module, "_build_client", return_value=client):
            app_module._fetch_json_value(cfg, "")
        headers = client.calls[0]["headers"]
        self.assertEqual(headers, {"Content-Type": "application/x-www-form-urlencoded"})

    def test_socks_proxy_no_longer_refused(self):
        client = FakeClient()
        (value, err), legacy = self.fetch(client, proxy="socks5://127.0.0.1:1080")
        self.assertEqual(value, 12.5)
        self.assertFalse(err)
        legacy.assert_not_called()

    def test_http_error_reported_as_status(self):
        (value, err), _ = self.fetch(FakeClient(status=503, text="busy"))
        self.assertIsNone(value)
        self.assertEqual(err, "HTTP 503")

    def test_network_error_reported(self):
        (value, err), _ = self.fetch(FakeClient(boom=gyqd.CheckinError("网络请求失败：timeout")))
        self.assertIsNone(value)
        self.assertIn("timeout", err)

    def test_falls_back_to_urllib_without_curl_cffi(self):
        with patch.object(app_module, "_build_client", return_value=FakeClient(curl=False)), \
                patch.object(app_module, "_fetch_url", return_value=(200, '{"data": {"balance": 3}}', None)) as legacy:
            value, err = app_module._fetch_json_value(dict(CFG), "")
        self.assertEqual(value, 3)
        self.assertFalse(err)
        self.assertEqual(legacy.call_args[0][0], "POST")
        self.assertEqual(legacy.call_args[0][3], CFG["body"])

    def test_falls_back_to_urllib_when_client_fails_to_start(self):
        with patch.object(app_module, "_build_client", side_effect=gyqd.CheckinError("缺少依赖")), \
                patch.object(app_module, "_fetch_url", return_value=(0, "", "网络请求失败：x")):
            self.assertEqual(app_module._fetch_json_value(dict(CFG), ""), (None, "网络请求失败：x"))


class HttpClientBodyTest(unittest.TestCase):
    def test_curl_path_sends_the_body(self):
        seen = {}

        class Resp(object):
            status_code, text, cookies = 200, "{}", {}

        class Curl(object):
            def request(self, **kwargs):
                seen.update(kwargs)
                return Resp()

        client = gyqd.HttpClient.__new__(gyqd.HttpClient)
        client.curl_requests = Curl()
        client.proxy_url = ""
        client._fetch_raw("POST", "https://x.example", {"a": "b"}, 5, data=b"payload")
        self.assertEqual(seen["data"], b"payload")
        self.assertEqual(seen["method"], "POST")

    def test_get_sends_no_body(self):
        seen = {}

        class Resp(object):
            status_code, text, cookies = 200, "{}", {}

        class Curl(object):
            def request(self, **kwargs):
                seen.update(kwargs)
                return Resp()

        client = gyqd.HttpClient.__new__(gyqd.HttpClient)
        client.curl_requests = Curl()
        client.proxy_url = ""
        client._fetch_raw("GET", "https://x.example", {}, 5)
        self.assertNotIn("data", seen)


if __name__ == "__main__":
    unittest.main()
