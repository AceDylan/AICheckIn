"""Shared config and real Flask routes, with controlled provider responses and no network."""
import datetime
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module as m


class FieldSamplingTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = m.app.test_client()
        self.day = datetime.date.today().isoformat()
        self.before = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.site = {"name": "test", "url": "https://app.example", "fields": [
            {"id": name, "label": name, "type": "amount", "enabled": name != "off",
             "method": "GET", "url": "https://api.example/v1", "headers": {},
             "json_path": name, "value": "1.00", "updated_at": self.before + " 12:00:00"}
            for name in ("a", "b", "off")]}
        self.write_config({"configs": [], "bookmarks": [self.site]})

    def refresh(self, field):
        return m.app.test_client().post("/api/bookmarks/0/fields/%s/refresh" % field)

    def overlap(self, first, action, *, new_value=20):
        """Park the first request; perform a second action and wait for its reply first."""
        started, resume = threading.Event(), threading.Event()

        def provider(field, proxy_url):
            if threading.current_thread() is threading.main_thread():
                return new_value, ""
            started.set()
            if not resume.wait(5):
                raise AssertionError("refresh held lock across provider I/O")
            return 10, ""

        with patch.object(m, "_fetch_json_value", provider), ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(first)
            try:
                self.assertTrue(started.wait(5))
                second = action()
            finally:
                resume.set()
            return old.result(timeout=5), second

    def point(self, fid):
        return m.read_field_history().get("https://app.example|test|%s" % fid)

    def test_distinct_fields_preserve_each_other_on_disk_and_in_both_responses(self):
        old, new = self.overlap(lambda: self.refresh("a"), lambda: self.refresh("b"))
        self.assertEqual((old.status_code, new.status_code), (200, 200))
        self.assertEqual([r["id"] for r in old.json["results"]], ["a"])
        self.assertEqual([r["id"] for r in new.json["results"]], ["b"])
        self.assertEqual([f["value"] for f in old.json["bookmark"]["fields"]], ["10.00", "20.00", "1.00"])
        latest = self.client.get("/api/configs").json["bookmarks"][0]
        self.assertEqual(old.json["bookmark"], latest)
        self.assertEqual(self.point("a"), [[self.day, 10.0]])
        self.assertEqual(self.point("b"), [[self.day, 20.0]])
        self.assertIsNone(self.point("off"))

    def test_older_same_field_cannot_return_or_save_superseded_value(self):
        old, new = self.overlap(lambda: self.refresh("a"), lambda: self.refresh("a"))
        self.assertEqual(new.status_code, 200)
        self.assertEqual(old.status_code, 409)
        self.assertTrue(old.json["stale"])
        self.assertEqual(old.json["results"], [])
        self.assertEqual(old.json["bookmark"], new.json["bookmark"])
        self.assertEqual(m.read_store()["bookmarks"][0]["balance"], "20.00")
        self.assertEqual(self.point("a"), [[self.day, 20.0]])
        self.assertIsNone(self.point("b"))

    def test_old_request_finishing_while_new_request_is_pending_is_not_accepted(self):
        older_started, newer_started, release_newer = threading.Event(), threading.Event(), threading.Event()
        def provider(field, proxy_url):
            if not older_started.is_set():
                older_started.set()
                self.assertTrue(newer_started.wait(5))
                return 10, ""
            newer_started.set()
            self.assertTrue(release_newer.wait(5))
            return 20, ""
        with patch.object(m, "_fetch_json_value", provider), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.refresh, "a")
            self.assertTrue(older_started.wait(5))
            second = pool.submit(self.refresh, "a")
            try:
                old = first.result(timeout=5)
                self.assertEqual(old.status_code, 409)
                self.assertEqual(old.json["bookmark"]["balance"], "1.00")
                self.assertIsNone(self.point("a"))
            finally:
                release_newer.set()
            self.assertEqual(second.result(timeout=5).json["bookmark"]["balance"], "20.00")

    def test_full_refresh_reports_only_accepted_fields_when_another_request_wins_one(self):
        old, new = self.overlap(
            lambda: m.app.test_client().post("/api/bookmarks/0/refresh_balance"),
            lambda: self.refresh("b"))
        self.assertEqual((old.status_code, new.status_code), (409, 200))
        self.assertEqual([r["id"] for r in old.json["results"]], ["a"])
        self.assertEqual([f["value"] for f in old.json["bookmark"]["fields"]], ["10.00", "20.00", "1.00"])
        self.assertEqual(self.point("b"), [[self.day, 20.0]])

    def test_in_flight_field_change_discards_old_result_and_returns_latest_view(self):
        def edit():
            new = dict(self.site, fields=[dict(f, json_path="different") for f in self.site["fields"]])
            return self.client.put("/api/bookmarks/0", json=new)
        old, edit_response = self.overlap(lambda: self.refresh("a"), edit)
        self.assertEqual(edit_response.status_code, 200)
        self.assertEqual(old.status_code, 409)
        self.assertNotIn("value", old.json["bookmark"]["fields"][0])
        self.assertNotIn("value", m.read_store()["bookmarks"][0]["fields"][0])
        self.assertIsNone(self.point("a"))

    def test_deleted_site_does_not_reappear_in_late_response_or_history(self):
        old, delete_response = self.overlap(lambda: self.refresh("a"), lambda: self.client.delete("/api/bookmarks/0"))
        self.assertTrue(delete_response.json["ok"])
        self.assertEqual(old.status_code, 409)
        self.assertNotIn("bookmark", old.json)
        self.assertEqual(m.read_store()["bookmarks"], [])
        self.assertIsNone(self.point("a"))

    def test_batch_reserves_all_enabled_fields_before_fetching_and_does_not_sample_cached_values(self):
        def run_batch():
            return m.persist_field_snapshots(m.refresh_all_bookmarks(m.read_store()), refresh_run=True)
        store, new = self.overlap(run_batch, lambda: self.refresh("b"))
        self.assertEqual(new.status_code, 200)
        self.assertEqual([f["value"] for f in store["bookmarks"][0]["fields"]], ["10.00", "20.00", "1.00"])
        self.assertEqual(self.point("b"), [[self.day, 20.0]])
        self.assertIsNone(self.point("off"))

    def test_failed_target_keeps_last_good_value_and_does_not_resample_any_cached_field(self):
        with patch.object(m, "_fetch_json_value", return_value=(None, "unavailable")):
            response = self.refresh("a")
        self.assertFalse(response.json["ok"])
        self.assertEqual(response.json["bookmark"]["fields"][0]["value"], "1.00")
        self.assertEqual(response.json["bookmark"]["fields"][0]["error"], "unavailable")
        self.assertEqual(m.read_field_history(), {})

    def test_delayed_batch_uses_actual_sample_date_not_the_date_of_writeback(self):
        with patch.object(m, "_now_str", return_value=self.before + " 23:59:59"), \
                patch.object(m, "_fetch_json_value", return_value=(5, "")):
            samples = m.refresh_all_bookmarks(m.read_store())
        m.persist_field_snapshots(samples, refresh_run=True)
        self.assertEqual(self.point("a"), [[self.before, 5.0]])
        m.persist_field_snapshots({}, schedule_run={"last_run_date": self.day})
        self.assertEqual(self.point("a"), [[self.before, 5.0]])
        self.assertIsNone(self.point("off"))
