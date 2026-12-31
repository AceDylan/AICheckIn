"""戒烟打卡省钱换算、健康里程碑与 Bearer 外部联动接口测试。"""
import datetime as dt
import unittest
from unittest import mock

from tests._support import StoreIsolationMixin, app_module  # noqa: F401
import app as hub_app  # noqa: E402
from app import app, read_deck  # noqa: E402
from hub_smoke import compute_stats  # noqa: E402

TOKEN = "smoke-test-token-" + "x" * 24


class SmokeEnhancementTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = app.test_client()

    def test_config_persists_across_day_checkins_and_clears(self):
        r = self.client.put("/api/deck/smoke/config", json={"cigs_per_day": 15, "pack_price": 25})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["deck"]["smoke"], {"days": [], "cigs_per_day": 15, "pack_price": 25.0})

        r2 = self.client.put("/api/deck/smoke", json={"date": "2026-12-06", "done": True})
        self.assertEqual(r2.status_code, 200)
        smoke = r2.get_json()["deck"]["smoke"]
        self.assertEqual(smoke["days"], ["2026-12-06"])
        self.assertEqual(smoke["cigs_per_day"], 15)
        self.assertEqual(smoke["pack_price"], 25.0)

        r3 = self.client.put("/api/deck/smoke/config", json={"cigs_per_day": None, "pack_price": 0})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.get_json()["deck"]["smoke"], {"days": ["2026-12-06"]})

    def test_config_rejects_invalid_values(self):
        for body in ({}, {"cigs_per_day": -1}, {"cigs_per_day": 201}, {"cigs_per_day": 1.5},
                     {"cigs_per_day": True}, {"pack_price": 1001}, {"cigs_per_pack": 101}):
            resp = self.client.put("/api/deck/smoke/config", json=body)
            self.assertEqual(resp.status_code, 400, body)

    def test_compute_stats_milestones_and_savings(self):
        smoke = {
            "days": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-05", "2026-12-06", "2026-12-07"],
            "cigs_per_day": 20,
            "pack_price": 30,
        }
        st = compute_stats(smoke, today="2026-12-07")
        self.assertTrue(st["done_today"])
        self.assertEqual(st["streak"], 3)
        self.assertEqual(st["best"], 3)
        self.assertEqual(st["total"], 6)
        self.assertEqual(st["next_milestone"], 7)
        self.assertEqual(st["avoided_cigs"], 120)
        self.assertEqual(st["saved_yuan"], 180.0)
        self.assertIn("72 小时", st["health_tip"])

    def test_bearer_api_disabled_returns_404(self):
        with mock.patch.object(hub_app, "SMOKE_API_TOKEN", ""):
            self.assertEqual(self.client.get("/api/smoke/status").status_code, 404)
            self.assertEqual(self.client.put("/api/smoke/checkin", json={"done": True}).status_code, 404)

    def test_bearer_api_private_mode_auth_and_checkin(self):
        with mock.patch.object(hub_app, "SMOKE_API_TOKEN", TOKEN), \
             mock.patch.object(hub_app, "ADMIN_PASSWORD", "super-secret-admin-pw"):
            # Missing or wrong token -> 403
            self.assertEqual(self.client.get("/api/smoke/status").status_code, 403)
            self.assertEqual(
                self.client.put("/api/smoke/checkin", json={"done": True}, headers={"Authorization": "Bearer wrong"}).status_code,
                403,
            )
            hdr = {"Authorization": f"Bearer {TOKEN}"}
            # Valid checkin & config in private mode without admin cookie
            r = self.client.put(
                "/api/smoke/checkin",
                json={"date": "2026-12-07", "done": True, "cigs_per_day": 10, "pack_price": 20},
                headers=hdr,
            )
            self.assertEqual(r.status_code, 200, r.get_json())
            body = r.get_json()
            self.assertEqual(body["smoke"]["days"], ["2026-12-07"])
            self.assertEqual(body["stats"]["avoided_cigs"], 10)
            self.assertEqual(body["stats"]["saved_yuan"], 10.0)

            # Future date rejected
            far = (dt.date.today() + dt.timedelta(days=3)).isoformat()
            self.assertEqual(
                self.client.put("/api/smoke/checkin", json={"date": far, "done": True}, headers=hdr).status_code,
                400,
            )

            # Status works
            rs = self.client.get("/api/smoke/status?today=2026-12-07", headers=hdr)
            self.assertEqual(rs.status_code, 200)
            self.assertTrue(rs.get_json()["stats"]["done_today"])

            # Undo works idempotently
            ru = self.client.put("/api/smoke/checkin", json={"date": "2026-12-07", "done": False}, headers=hdr)
            self.assertEqual(ru.status_code, 200)
            self.assertEqual(read_deck()["smoke"]["days"], [])


if __name__ == "__main__":
    unittest.main()
