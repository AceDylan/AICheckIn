"""签到中心的今日队列 / 人工标记：真实 Flask 入口 + 页面脚本，无平台请求。"""
import datetime
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests._support import StoreIsolationMixin, app_module as hub
from tests.test_revisit_refresh import PageScriptCase, NODE


class CheckinTodayApiTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.datetime(2026, 12, 9, 20)
        self.day = self.now.date().isoformat()
        self.auto = dict(name="同名", base_url="https://same.invalid", user_id="1")
        self.manual = dict(self.auto, enabled=False, user_id="2")
        self.write_config({"configs": [self.auto, self.manual], "schedule": {}})
        self.a, self.b = hub.app.test_client(), hub.app.test_client()
        self.patch("_schedule_now", lambda: self.now)
        for fn in ("run_checkin", "run_checkin_parallel", "run_single", "test_single"):
            self.patch(fn, Mock(side_effect=AssertionError("展示和人工标记不能触发平台请求")))

    def patch(self, key, new):
        obj = patch.object(hub, key, new)
        self.addCleanup(obj.stop)
        return obj.start()

    def mark(self, done=True, day=None, idx=1, expect=True, key=None, client=None):
        return (client or self.a).put("/api/configs/%d/manual-done" % idx,
                                      query_string={"expect": key or hub.metrics_key(self.manual)} if expect else {},
                                      json={"done": done, "day": day or self.day})

    def state(self, client=None):
        return (client or self.b).get("/api/configs").get_json()

    def test_cross_device_reversible_mark_does_not_claim_a_reward_or_touch_history(self):
        key = hub.metrics_key(self.manual)
        original = {key: {"wallet_balance": "10", "quota_awarded": "2", "last_status": "failed",
                          "last_message": "old", "last_checkin_date": "2001-01-01"}}
        Path(hub.METRICS_FILE).write_text(json.dumps(original))
        for done in (True, True, False, False):
            self.assertEqual(self.mark(done).status_code, 200)
            cfg = self.state()["configs"][1]
            self.assertEqual(cfg["manual_done_today"], done)
            self.assertFalse(cfg["checked_in_today"])
            snap = dict(hub.read_metrics()[key])
            self.assertEqual(snap.pop("manual_done_date", None), self.day if done else None)
            self.assertEqual(snap, original[key])
            self.assertEqual(hub.read_history(), [])
            self.assertEqual(hub.pending_configs(hub.read_store()), [self.auto])

    def test_server_midnight_ignores_old_marks_and_rejects_overnight_tabs(self):
        self.assertEqual(self.mark().status_code, 200)
        self.now += datetime.timedelta(days=1)
        self.assertFalse(self.state()["configs"][1]["manual_done_today"])
        self.assertEqual(self.mark().status_code, 409)
        self.assertEqual(self.mark(day=self.now.date().isoformat()).status_code, 200)
        self.assertTrue(self.state()["configs"][1]["manual_done_today"])

    def test_stale_identity_missing_enabled_and_explicit_boolean(self):
        self.assertEqual(self.mark(idx=0, key=hub.metrics_key(self.auto)).status_code, 409)
        self.assertEqual(self.mark(expect=False).status_code, 400)
        self.assertEqual(self.mark(done="false").status_code, 400)
        self.write_config({"configs": [self.manual, dict(self.manual, user_id="3")]})
        self.assertEqual(self.mark().status_code, 409)
        self.write_config({"configs": [self.manual]})
        self.assertEqual(self.mark().status_code, 409)
        self.assertEqual(hub.read_metrics(), {})

    def test_no_marks_public_or_without_admin(self):
        self.assertEqual(self.mark().status_code, 200)
        self.patch("ADMIN_PASSWORD", "fixture-admin")
        self.assertEqual(self.mark().status_code, 403)
        value = self.state()
        self.assertEqual(value["configs"], [])
        self.assertFalse(value["schedule"].get("dispatch"))
        self.assertNotIn(self.manual["base_url"], str(value))

    def test_corrupt_metrics_and_write_failure_never_acknowledge_a_save(self):
        path = Path(hub.METRICS_FILE)
        path.write_text("broken")
        self.assertTrue(self.state()["configs"][1]["snapshot_unknown"])
        self.assertEqual(self.mark().status_code, 500)
        self.assertEqual(path.read_text(), "broken")
        path.write_text("{}")
        with patch.object(hub, "_write_text_atomic", side_effect=OSError("full")):
            self.assertEqual(self.mark().status_code, 500)
        self.assertEqual(path.read_text(), "{}")

    def test_queue_decisions_are_only_as_strong_as_the_scheduler_evidence(self):
        thread = Mock()
        thread.is_alive.return_value = True
        self.patch("_sched_thread", thread)
        self.patch("SCHEDULER_ENABLED", True)
        self.patch("SCHEDULE_RETRY_LIMIT", 3)
        self.patch("SCHEDULE_RETRY_DELAY_MIN", 30)
        base = dict(enabled=True, time="08:30", last_run_date=self.day, retry_count=1,
                    last_attempt_ts=self.now.timestamp())
        def mode(**changes):
            self.write_config({"configs": [self.auto], "schedule": dict(base, **changes)})
            return self.state()["schedule"]["dispatch"]
        self.assertEqual(mode(), "retry")
        self.assertEqual(mode(enabled=False), "action")
        self.assertEqual(mode(retry_count=3), "action")
        self.assertEqual(mode(last_run_date="2001-01-01"), "scheduled")
        self.assertEqual(mode(retry_count=-1), "unknown")
        self.assertEqual(mode(time="never"), "unknown")
        self.assertEqual(mode(last_attempt_ts=None), "unknown")
        self.assertEqual(mode(batch_claim={"day": self.day, "id": "sample"}), "unconfirmed")
        with patch.object(hub, "_active_schedule_claim", "sample"):
            self.assertEqual(mode(batch_claim={"day": self.day, "id": "sample"}), "running")
        with patch.object(hub, "SCHEDULER_ENABLED", False):
            self.assertEqual(mode(), "action")
        thread.is_alive.return_value = False
        self.assertEqual(mode(), "action")
        thread.is_alive.return_value = True
        with patch.object(hub, "SCHEDULE_RETRY_LIMIT", 0):
            self.assertEqual(mode(), "action")
        self.now = self.now.replace(hour=23, minute=50)
        self.assertEqual(mode(last_attempt_ts=self.now.timestamp()), "action")


@unittest.skipUnless(NODE, "需要 node")
class CheckinTodayUiTest(PageScriptCase):
    def test_pending_resolves_on_new_snapshot_not_display_name_or_browser_day(self):
        self.run_js("""
            const failed = {last_run_at:'2001-04-05 17:00:00', last_status:'failed', last_message:'bad <b>tag</b>'};
            fresh(d => {
              d.configs = [
                {key:'A', name:'重名', user_id:'A', base_url:'https://a.invalid', enabled:true, metrics:failed},
                {key:'B', name:'重名', user_id:'B', base_url:'https://b.invalid', enabled:false, manual_done_today:true},
                {key:'C', name:'第三个', user_id:'C', base_url:'https://c.invalid', enabled:true, checked_in_today:true}];
              d.schedule = {day:'2001-04-05',clock:{now:'2001-04-05 18:00:00'}, dispatch:'retry',dispatch_note:'等待自动补签'};
            });
            await loadConfigs({quiet:true});
            todayFilter = 'pending'; renderOverview();
            let html = $('queueRows').innerHTML;
            assert.ok(html.includes('等待自动补签') && html.includes('data-key="A"') && html.includes('bad &lt;b&gt;tag'));
            assert.ok(!html.includes('data-key="B"') && !html.includes('data-key="C"'));
            assert.ok(!/checkinOne|runCheckin|manual-done/.test(html));
            todayFilter = 'manual'; renderOverview();
            assert.ok($('queueRows').innerHTML.includes('人工已标记') && !$('queueRows').innerHTML.includes('data-key="A"'));
            todayFilter = 'pending';
            RESULTS[0] = {status:'failed', message:'old tab'};
            fresh(d => { d.configs[0].checked_in_today = true; d.configs[0].metrics = {last_status:'signed'};
                         d.configs.reverse(); });
            await refreshCheckinQueue();
            assert.ok(!$('queueRows').innerHTML.includes('失败') && !$('queueRows').innerHTML.includes('data-key'));
            assert.equal(RESULTS.length,0);
            fresh(d => {d.configs[0].checked_in_today = false; d.schedule.dispatch='unconfirmed'; d.schedule.dispatch_note='先核对记录';});
            await refreshCheckinQueue();
            assert.ok($('queueRows').innerHTML.includes('结果待核实') && !$('queueRows').innerHTML.includes('等待自动补签'));
            const calls = __CALLS.fetches.filter(s => s.includes('/api/checkin') && s !== '/api/checkin/jobs');
            assert.deepEqual(calls, []);
        """)

    def test_manual_button_only_sends_day_identity_and_intent(self):
        self.run_js("""
            const day='2026-12-09', c={key:'https://manual.invalid|2',name:'重名',user_id:'2',
                  base_url:'https://manual.invalid',enabled:false,manual_done_today:false};
            STATE.configs=[c]; STATE.schedule={day,clock:{now:day+' 20:00:00'}};
            let calls=[];
            const savedFetch=fetch;
            fetch=async (url,opts)=>{
              calls.push([url,opts.method,JSON.parse(opts.body)]);
              return {status:200,json:async()=>({ok:true,day,done:JSON.parse(opts.body).done})};
            };
            function btn(done){return {disabled:false,dataset:{manualDone:'0',key:c.key,day,done:String(done)}};}
            todayFilter='pending';
            await markManualDone(btn(true));
            assert.ok($('disabledCards').innerHTML.includes('人工已完成 · 撤销'));
            assert.ok(!$('queueRows').innerHTML.includes('data-key'));
            await markManualDone(btn(false));
            assert.ok($('disabledCards').innerHTML.includes('标记今日已完成'));
            assert.ok($('queueRows').innerHTML.includes('data-key'));
            assert.deepEqual(calls,[true,false].map(done=>['/api/configs/0/manual-done?expect='+encodeURIComponent(c.key),'PUT',{day,done}]));
            assert.ok(toasts[0].includes('不计入平台签到'));
            fetch=savedFetch;
        """)
