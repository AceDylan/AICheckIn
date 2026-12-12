# -*- coding: utf-8 -*-
"""2026-12 加固：请求头密码也进防爆破计数、限流认反代写的真实来源、
拒绝别的网站借登录 Cookie 发起的修改、待办等数据按天留快照、curl_cffi 自报浏览器身份。"""
import json
import threading
import unittest
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module  # noqa: F401  须早于 app 导入
from app import app  # noqa: E402
import gyqd  # noqa: E402

PASSWORD = "hardening-test-admin-7c1e"


class Base(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super(Base, self).setUp()
        app.config["TESTING"] = True
        orig = app_module.ADMIN_PASSWORD
        app_module.ADMIN_PASSWORD = PASSWORD
        self.addCleanup(setattr, app_module, "ADMIN_PASSWORD", orig)
        self.write_config({"configs": [], "schedule": {"enabled": False}, "bookmarks": [], "link_groups": []})


class HeaderPasswordThrottleTest(Base):
    def test_wrong_header_on_open_endpoint_counts_toward_lockout(self):
        # /api/configs 对谁都开放，以前带错的请求头密码不记失败，可以无限次试。
        bad = app.test_client()
        bad.environ_base["HTTP_X_ADMIN_PASSWORD"] = "wrong-password"
        for _ in range(app_module.LOGIN_MAX_FAILS):
            self.assertEqual(bad.get("/api/configs").status_code, 200)
        self.assertEqual(app.test_client().post(
            "/api/auth", headers={"X-Admin-Password": "wrong-password"}).status_code, 429)

    def test_correct_header_is_not_honoured_while_locked(self):
        for _ in range(app_module.LOGIN_MAX_FAILS):
            app.test_client().post("/api/auth", headers={"X-Admin-Password": "wrong-password"})
        good = app.test_client()
        good.environ_base["HTTP_X_ADMIN_PASSWORD"] = PASSWORD
        # 锁定期内猜对也不放行，否则锁定只挡住了「错的」，成了无限次的对错判断。
        self.assertEqual(good.get("/api/configs/export").status_code, 429)
        self.assertFalse(good.get("/api/configs").get_json()["admin_unlocked"])

    def test_non_ascii_header_is_a_wrong_password_not_a_crash(self):
        resp = app.test_client().get("/api/configs/export", headers={"X-Admin-Password": "密码"})
        self.assertEqual(resp.status_code, 403)

    def test_correct_header_still_works(self):
        resp = app.test_client().get("/api/configs/export", headers={"X-Admin-Password": PASSWORD})
        self.assertEqual(resp.status_code, 200)


class ClientIpTest(Base):
    def ip(self, remote, **headers):
        with app.test_request_context("/", headers=headers, environ_base={"REMOTE_ADDR": remote}):
            return app_module.client_ip()

    def test_local_proxy_prefers_x_real_ip(self):
        self.assertEqual(self.ip("127.0.0.1", **{"X-Real-IP": "203.0.113.5",
                                                  "X-Forwarded-For": "1.2.3.4, 203.0.113.5"}), "203.0.113.5")

    def test_local_proxy_uses_rightmost_forwarded_hop(self):
        # 最左一跳是客户端自己填的，换一个就能重新拿到一轮次数；最右一跳才是 nginx 看到的地址。
        self.assertEqual(self.ip("172.18.0.1", **{"X-Forwarded-For": "1.2.3.4, 203.0.113.5"}), "203.0.113.5")

    def test_public_peer_headers_are_ignored(self):
        # 端口被直接暴露在公网时，转发头谁都能填，一律不信。（198.51.100.x 这类文档地址 Python 算内网，这里用真实公网地址。）
        self.assertEqual(self.ip("8.8.8.8", **{"X-Real-IP": "1.2.3.4",
                                                "X-Forwarded-For": "1.2.3.4"}), "8.8.8.8")


class ForeignWriteTest(Base):
    def setUp(self):
        super(ForeignWriteTest, self).setUp()
        self.client = app.test_client()
        self.client.environ_base["HTTP_X_ADMIN_PASSWORD"] = PASSWORD

    def add(self, **headers):
        return self.client.post("/api/todos", json={"text": "买牛奶"}, headers=headers)

    def test_cross_site_and_same_site_posts_are_refused(self):
        self.assertEqual(self.add(**{"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        # same-site 也挡：同一主域下别的子站（可能是别人的服务）不该能替你改数据。
        self.assertEqual(self.add(**{"Sec-Fetch-Site": "same-site"}).status_code, 403)
        self.assertFalse((self.data_dir / "todos.json").exists())

    def test_same_origin_and_scripts_without_browser_headers_pass(self):
        self.assertEqual(self.add(**{"Sec-Fetch-Site": "same-origin"}).status_code, 200)
        self.assertEqual(self.add(**{"Sec-Fetch-Site": "none"}).status_code, 200)
        self.assertEqual(self.add().status_code, 200)  # curl / 脚本不带这些头

    def test_origin_is_checked_when_fetch_metadata_is_missing(self):
        self.assertEqual(self.add(Origin="https://evil.example").status_code, 403)
        self.assertEqual(self.add(Origin="http://localhost").status_code, 200)  # 测试客户端的 Host 是 localhost

    def test_origin_may_match_forwarded_host_when_proxy_drops_host(self):
        # 反代没转发 Host 时，本站页面的 Origin 对不上 127.0.0.1:5525，再看 X-Forwarded-Host。
        resp = self.add(Origin="https://hub.example", **{"X-Forwarded-Host": "hub.example"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.add(Origin="https://evil.example", **{"X-Forwarded-Host": "hub.example"}).status_code, 403)

    def test_reads_are_not_affected(self):
        resp = self.client.get("/api/todos", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(resp.status_code, 200)

    def test_bearer_endpoints_are_exempt(self):
        for path, method in (("/api/route-status", "post"), ("/api/smoke/checkin", "put")):
            resp = getattr(app.test_client(), method)(path, json={}, headers={"Sec-Fetch-Site": "cross-site"})
            self.assertNotEqual(resp.get_json().get("error"), "只接受本站页面发起的修改请求", path)


class DailySnapshotTest(Base):
    def test_backup_before_write_keeps_bak_and_one_snapshot_per_day(self):
        path = self.data_dir / "todos.json"
        app_module._backup_before_write(path)  # 文件还不存在：什么也不做
        self.assertEqual(sorted(p.name for p in self.data_dir.glob("todos.json*")), [])
        path.write_text("v1", encoding="utf-8")
        app_module._backup_before_write(path)
        path.write_text("v2", encoding="utf-8")
        app_module._backup_before_write(path)
        snap = self.data_dir / "todos.json.{0}.bak".format(app_module._today_str())
        self.assertEqual(snap.read_text(encoding="utf-8"), "v1")  # 当天第一次改动之前的样子
        self.assertEqual((self.data_dir / "todos.json.bak").read_text(encoding="utf-8"), "v2")

    def test_todo_edits_leave_a_daily_snapshot(self):
        client = app.test_client()
        client.environ_base["HTTP_X_ADMIN_PASSWORD"] = PASSWORD
        for text in ("一", "二"):
            self.assertEqual(client.post("/api/todos", json={"text": text}).status_code, 200)
        snap = self.data_dir / "todos.json.{0}.bak".format(app_module._today_str())
        self.assertEqual([t["text"] for t in json.loads(snap.read_text(encoding="utf-8"))["todos"]], ["一"])

    def test_deck_and_holiday_writers_use_the_same_backup(self):
        import inspect
        for writer in (app_module._write_todos_locked, app_module._write_deck_locked, app_module.save_holiday_plans):
            self.assertIn("_backup_before_write(path)", inspect.getsource(writer), writer.__name__)


class NonJsonMessageTest(unittest.TestCase):
    class Client(object):
        startup_error = None

        def __init__(self, body):
            self.body = body

        def request_json(self, method, url, headers=None, timeout=None):
            return 403, gyqd.parse_json_body(self.body)

    CFG = {"name": "站", "base_url": "https://a.example", "access_token": "t", "user_id": "1"}

    def message(self, body):
        return gyqd.run_one(self.CFG, self.Client(body))["message"]

    def test_protection_page_becomes_one_sentence(self):
        page = "<!DOCTYPE html><html><head><title>Just a moment...</title></head><body>" + "x" * 50000 + "</body></html>"
        msg = self.message(page)
        self.assertIn("Just a moment...", msg)
        self.assertNotIn("<", msg)
        self.assertLess(len(msg), 120)

    def test_plain_text_and_odd_json_stay_short(self):
        self.assertIn("Bad Gateway", self.message("Bad Gateway"))
        self.assertLess(len(self.message("x" * 5000)), 200)
        self.assertIn("不是 JSON 对象", self.message("[]"))
        self.assertLess(len(gyqd.api_message({"message": "y" * 5000})), 200)

    def test_already_checked_in_text_is_still_recognised(self):
        class Post(self.Client):
            def request_json(self, method, url, headers=None, timeout=None):
                return 400, gyqd.parse_json_body("今日已签到")
        self.assertEqual(gyqd.do_checkin(self.CFG, Post(""))["status"], "skipped")


class SingleCheckinTest(Base):
    CFG = {"name": "站", "base_url": "https://a.example", "access_token": "t", "user_id": "1"}

    def setUp(self):
        super(SingleCheckinTest, self).setUp()
        self.write_config({"configs": [self.CFG], "schedule": {"enabled": False}, "bookmarks": [], "link_groups": []})
        self.client = app.test_client()
        self.client.environ_base["HTTP_X_ADMIN_PASSWORD"] = PASSWORD
        self.release = threading.Event()

    def slow_run(self, config, proxy_url):
        self.release.wait(5)
        return gyqd.result_item("站", "signed", "签到成功", quota=5)

    def test_fast_checkin_answers_in_the_same_request(self):
        self.release.set()
        with patch.object(app_module, "run_single", self.slow_run):
            data = self.client.post("/api/checkin/0").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["result"]["status"], "signed")

    def test_slow_checkin_returns_pending_then_the_result(self):
        with patch.object(app_module, "run_single", self.slow_run), \
                patch.object(app_module, "SINGLE_CHECKIN_WAIT", 0.05):
            resp = self.client.post("/api/checkin/0")
            self.assertEqual(resp.status_code, 202)
            job_id = resp.get_json()["single_id"]
            # 同一个账户再点一次：接着等那一次，不重复签。
            self.assertEqual(self.client.post("/api/checkin/0").get_json()["single_id"], job_id)
            self.assertTrue(self.client.get("/api/checkin/single/" + job_id).get_json()["pending"])
            self.release.set()
            app_module._single_jobs[job_id]["event"].wait(5)
        done = self.client.get("/api/checkin/single/" + job_id).get_json()
        self.assertTrue(done["ok"])
        self.assertEqual(done["result"]["status"], "signed")
        self.assertEqual(app_module.read_history()[0]["trigger"], "manual-single")
        self.assertEqual(self.client.get("/api/checkin/single/nope").status_code, 404)
        self.assertEqual(app.test_client().get("/api/checkin/single/" + job_id).status_code, 403)


class CurlHeadersTest(unittest.TestCase):
    def test_browser_identity_headers_are_left_to_curl_cffi(self):
        out = gyqd.curl_headers({"User-Agent": "Mozilla/5.0 Chrome/136", "sec-ch-ua": '"Chrome";v="136"',
                                 "Sec-CH-UA-Platform": '"Windows"', "Accept": "application/json",
                                 "Authorization": "Bearer x"})
        self.assertEqual(out, {"Accept": "application/json", "Authorization": "Bearer x"})
        self.assertEqual(gyqd.curl_headers(None), {})


if __name__ == "__main__":
    unittest.main()
