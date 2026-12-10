# -*- coding: utf-8 -*-
"""真实调度 tick + 临时数据目录；签到函数是替身，不发任何平台请求。"""
import datetime
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch

from tests._support import StoreIsolationMixin, app_module as hub


class ScheduleClaimTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.datetime.combine(datetime.date.today(), datetime.time(10))
        self.day = self.now.date().isoformat()
        self.configs = [
            {"name": key, "base_url": "https://invalid.example", "user_id": key, "enabled": True}
            for key in ("A", "B")]
        self.write_config({"schedule": {"enabled": True, "time": "08:00"}, "configs": self.configs})
        self.claims = []
        self.calls = []
        self.client = hub.app.test_client()
        self.start_patch("_schedule_now", lambda: self.now)
        self.start_patch("run_checkin", self.run_fake)

    def start_patch(self, attr, value):
        patcher = patch.object(hub, attr, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_fake(self, configs, proxy):
        # 从实际文件读取、而非从传给执行器的内存对象断言；claim 在调用前已存在。
        self.claims.append(self.read_config()["schedule"]["batch_claim"])
        self.calls.append(([x["name"] for x in configs], proxy))
        return [{"name": c["name"], "status": "failed"} for c in configs]

    def change(self, **updates):
        data = self.read_config()
        data["schedule"].update(updates)
        self.write_config(data)

    def as_retry(self):
        self.change(last_run_date=self.day, retry_count=0, last_attempt_ts=0)
        return hub._retry_tick

    def while_waiting(self, callback):
        # 在进入真正的执行锁之前精确插入一次并发修改，不靠线程睡眠碰运气。
        class InterceptLock:
            def __enter__(self):
                callback()

            def __exit__(self, *exc):
                pass

        self.start_patch("_run_lock", InterceptLock())

    def test_daily_claim_present_on_disk_then_released_once(self):
        hub._scheduler_tick()
        hub._scheduler_tick()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self.claims[0]["day"], self.claims[0]["kind"], self.claims[0]["attempt"]),
                         (self.day, "scheduled", 0))
        schedule = self.read_config()["schedule"]
        self.assertEqual(schedule["last_run_date"], self.day)
        self.assertNotIn("batch_claim", schedule)

    def test_retry_slot_reserved_before_dispatch(self):
        self.as_retry()()
        self.assertEqual((self.claims[0]["day"], self.claims[0]["kind"], self.claims[0]["attempt"]),
                         (self.day, "retry", 1))
        self.assertEqual(self.read_config()["schedule"]["retry_count"], 1)

    def test_no_dispatch_or_bookmark_fetch_if_claim_write_fails(self):
        for kind in ("scheduled", "retry"):
            tick = hub._scheduler_tick if kind == "scheduled" else self.as_retry()
            with patch.object(hub, "write_store", side_effect=RuntimeError("read only")), \
                    patch.object(hub, "refresh_all_bookmarks") as refresh:
                tick()
                refresh.assert_not_called()
                self.assertEqual(self.calls, [])
                self.assertIn("未派发", hub.read_history()[0]["error"])

    def test_uncertain_directory_sync_refuses_dispatch(self):
        # 只让最后的目录确认失败，模拟重命名已可见但无法保证掉电后仍存在。
        original_write = hub.write_store
        def fail_after_visible_write(store):
            original_write(store)
            fsync = patch.object(hub.os, "fsync", side_effect=OSError("fsync failed"))
            fsync.start()
            self.addCleanup(fsync.stop)

        with patch.object(hub, "write_store", side_effect=fail_after_visible_write):
            hub._scheduler_tick()
        self.assertFalse(self.calls)
        self.assertIn("batch_claim", self.read_config()["schedule"])

    def crash(self, configs, proxy):
        self.run_fake(configs, proxy)
        raise SystemExit("interrupted after dispatch, before any results")

    def interrupt(self, tick):
        with patch.object(hub, "run_checkin", self.crash):
            with self.assertRaises(SystemExit):
                tick()
        # 没有活动执行器。后续 tick 只能从磁盘取得状态，等同于重启后的进程。
        self.assertIsNone(hub._active_schedule_claim)
        data = self.client.get("/api/configs").get_json()["schedule"]
        self.assertEqual(data["batch_state"], "unconfirmed")
        self.assertNotIn("id", data)
        diag = next(x for x in hub.collect_diagnostics()["checks"] if x["label"] == "定时签到")
        self.assertEqual(diag["status"], "error")
        self.assertIn("未确认", diag["detail"])

    def tick_later(self, minutes):
        self.now += datetime.timedelta(minutes=minutes)
        hub._scheduler_tick()
        hub._retry_tick()

    def test_interrupted_main_is_picked_up_by_a_retry_after_the_delay(self):
        # 一次重启不该让当天漏签。补签前逐账户先查是否已签，重来不会重复签到。
        self.interrupt(hub._scheduler_tick)
        self.tick_later(hub.SCHEDULE_RETRY_DELAY_MIN - 1)
        self.assertEqual(len(self.calls), 1)
        self.tick_later(1)
        self.assertEqual([(c["kind"], c["attempt"]) for c in self.claims], [("scheduled", 0), ("retry", 1)])
        schedule = self.read_config()["schedule"]
        self.assertNotIn("batch_claim", schedule)
        self.assertEqual(schedule["last_run_date"], self.day)   # 主轮次不再整个重来
        hub._scheduler_tick()
        self.assertEqual(len(self.calls), 2)

    def test_recovery_skips_accounts_already_signed_by_hand(self):
        self.interrupt(hub._scheduler_tick)
        hub.update_metric(self.configs[0], {}, mark_signed=True)
        self.tick_later(120)
        self.assertEqual(self.calls[1][0], ["B"])

    def test_nothing_left_to_sign_after_an_interruption_is_not_an_error(self):
        self.interrupt(hub._scheduler_tick)
        for cfg in self.configs:
            hub.update_metric(cfg, {}, mark_signed=True)
        self.tick_later(120)
        self.assertEqual(len(self.calls), 1)
        diag = next(x for x in hub.collect_diagnostics()["checks"] if x["label"] == "定时签到")
        self.assertEqual(diag["status"], "ok")
        self.assertIn("全部签成", diag["detail"])

    def test_repeated_crashes_stop_at_the_retry_limit(self):
        self.interrupt(hub._scheduler_tick)
        with patch.object(hub, "run_checkin", self.crash):
            for _ in range(hub.SCHEDULE_RETRY_LIMIT):
                with self.assertRaises(SystemExit):
                    self.tick_later(60)
            self.tick_later(60)
        self.assertEqual(len(self.calls), 1 + hub.SCHEDULE_RETRY_LIMIT)
        self.assertEqual(self.read_config()["schedule"]["retry_count"], hub.SCHEDULE_RETRY_LIMIT)
        diag = next(x for x in hub.collect_diagnostics()["checks"] if x["label"] == "定时签到")
        self.assertIn("次数已用完", diag["detail"])

    def test_interrupted_retry_uses_the_next_slot(self):
        self.interrupt(self.as_retry())
        self.assertEqual(self.read_config()["schedule"]["retry_count"], 1)
        self.tick_later(120)
        self.assertEqual([(c["kind"], c["attempt"]) for c in self.claims], [("retry", 1), ("retry", 2)])

    def test_next_day_starts_a_fresh_main_batch(self):
        self.interrupt(hub._scheduler_tick)
        self.now += datetime.timedelta(days=1)
        hub._scheduler_tick()
        self.assertEqual([(c["day"], c["kind"]) for c in self.claims],
                         [(self.day, "scheduled"), (self.now.date().isoformat(), "scheduled")])

    def test_new_process_reads_same_claim_and_respects_the_delay(self):
        with patch.object(hub, "run_checkin", self.crash), self.assertRaises(SystemExit):
            hub._scheduler_tick()
        # 子进程重新导入 app，只共享配置文件，不继承任何锁或运行中标记。
        script = """
import datetime, sys
from unittest.mock import Mock
from tests._support import app_module as hub
now = datetime.datetime.fromisoformat(sys.argv[1])
hub._schedule_now = lambda: now
hub.run_checkin = Mock(return_value=[{"status": "failed"}, {"status": "failed"}])
hub._scheduler_tick()
hub._retry_tick()
hub.run_checkin.assert_not_called()
now += datetime.timedelta(minutes=hub.SCHEDULE_RETRY_DELAY_MIN)
hub._scheduler_tick()
hub.run_checkin.assert_not_called()
hub._retry_tick()
hub.run_checkin.assert_called_once()
"""
        proc = subprocess.run([sys.executable, "-c", script, self.now.isoformat()],
                              env=dict(os.environ, GYQD_CONFIG_FILE=hub.CONFIG_FILE),
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_failed_completion_is_settled_by_a_retry(self):
        with patch.object(hub, "_finish_batch", side_effect=RuntimeError("disk busy")):
            hub._scheduler_tick()
        self.assertIn("待核实", hub.read_history()[0]["error"])
        self.assertIn("batch_claim", self.read_config()["schedule"])
        self.tick_later(120)
        self.assertEqual(len(self.calls), 2)
        self.assertNotIn("batch_claim", self.read_config()["schedule"])

    def test_missing_outcome_snapshot_is_reported(self):
        def signed(configs, proxy):
            return [dict(r, status="signed") for r in self.run_fake(configs, proxy)]
        with patch.object(hub, "run_checkin", signed), patch.object(hub, "record_outcomes"):
            hub._scheduler_tick()
        self.assertIn("签到日期没有落盘", hub.read_history()[0]["error"])
        self.assertIn("batch_claim", self.read_config()["schedule"])

    def test_disabling_schedule_while_waiting_prevents_main(self):
        # 真实线程等待一把已占用的锁，其间通过真实 HTTP 路由关闭定时。
        lock, queued = threading.Lock(), threading.Event()
        class Waitable:
            def __enter__(self):
                queued.set()
                lock.acquire()
            def __exit__(self, *exc):
                lock.release()
        self.start_patch("_run_lock", Waitable())
        with lock:
            worker = threading.Thread(target=hub._scheduler_tick, daemon=True)
            worker.start()
            self.assertTrue(queued.wait(2))
            saved = self.client.put("/api/settings", json={"schedule": {"enabled": False}})
            self.assertEqual(saved.status_code, 200)
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.calls)
        self.assertNotIn("batch_claim", self.read_config()["schedule"])

    def test_moving_time_later_prevents_main_and_retry(self):
        self.while_waiting(lambda: self.change(time="11:00"))
        hub._scheduler_tick()
        self.change(time="08:00")
        self.as_retry()()
        self.assertFalse(self.calls)

    def test_disabling_schedule_while_waiting_prevents_retry(self):
        tick = self.as_retry()
        self.while_waiting(lambda: self.change(enabled=False))
        tick()
        self.assertFalse(self.calls)

    def test_new_day_requires_fresh_qualification(self):
        self.while_waiting(lambda: setattr(self, "now", self.now + datetime.timedelta(days=1)))
        hub._scheduler_tick()
        self.assertFalse(self.calls)

    def test_rechecks_retry_delay_and_budget(self):
        tick = self.as_retry()
        with patch.object(hub, "_run_lock", MagicMock()) as lock:
            lock.__enter__.side_effect = lambda: self.change(last_attempt_ts=self.now.timestamp())
            tick()
            self.change(last_attempt_ts=0)
            lock.__enter__.side_effect = lambda: self.change(retry_count=hub.SCHEDULE_RETRY_LIMIT)
            tick()
        self.assertFalse(self.calls)

    def test_retry_across_midnight_never_dispatches_yesterdays_remainder(self):
        tick = self.as_retry()
        self.while_waiting(lambda: setattr(self, "now", self.now + datetime.timedelta(days=1)))
        tick()
        self.assertFalse(self.calls)

    def test_retry_rechecks_accounts_signed_while_it_waited(self):
        tick = self.as_retry()
        self.while_waiting(lambda: hub.update_metric(self.configs[0], {}, mark_signed=True))
        tick()
        self.assertEqual(self.calls, [(["B"], "")])

    def test_dispatch_uses_updated_proxy_and_only_still_enabled_accounts(self):
        def edit():
            data = self.read_config()
            data["configs"][0]["enabled"] = False
            data["proxy_url"] = "mock-new-proxy"
            self.write_config(data)
        self.while_waiting(edit)
        hub._scheduler_tick()
        self.assertEqual(self.calls, [(["B"], "mock-new-proxy")])

    def test_provider_call_does_not_hold_config_lock_and_finish_preserves_edits(self):
        def run(configs, proxy):
            self.assertEqual(self.client.get("/api/configs").get_json()["schedule"]["batch_state"], "running")
            edited = threading.Event()
            def edit():
                with hub._store_lock:
                    self.change(time="09:15")
                    edited.set()
            thread = threading.Thread(target=edit, daemon=True)
            thread.start()
            try:
                self.assertTrue(edited.wait(2), "执行器运行时其他请求无法取得配置锁")
            finally:
                thread.join(0.1)
            return self.run_fake(configs, proxy)
        with patch.object(hub, "run_checkin", run):
            hub._scheduler_tick()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.read_config()["schedule"]["time"], "09:15")


if __name__ == "__main__":
    unittest.main()
