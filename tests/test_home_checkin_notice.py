# -*- coding: utf-8 -*-
"""起始页提醒条：今天有账号没签上时直接说出来，点一下进签到中心的「今日待处理」。

以前签到失败只在「系统设置」标签上亮一个小点，打开起始页的人根本看不到。
把模板里的主脚本放进 node + DOM 替身里真跑，换 STATE / RESULTS 再 renderHomeNotice()。
"""
import copy
import json
import os
import re
import subprocess
import tempfile
import unittest

from tests.test_script_boot import CONFIGS_RESPONSE, NODE, RESPONSES, STUB, TEMPLATE, _inline_script

SCENARIO = r"""
__SCRIPT__
setTimeout(() => {
  const out = {};
  const base = { enabled: true, time: '08:30', retry_limit: 3, retry_count: 0, pending_today: 1,
                 last_run_date: '2026-09-27', dispatch: 'retry', clock: { now: '2026-09-27 17:00:00' } };
  const fail = { status: 'failed', message: '登录失效' };
  const cases = {
    nothing_failed: [base, [], true],
    one_failed_with_retries: [base, [fail], true],
    retries_used_up: [Object.assign({}, base, { retry_count: 3 }), [fail], true],
    still_running: [base, [{ status: 'running' }], true],
    locked: [base, [fail], false],
  };
  for (const [name, [sched, results, unlocked]] of Object.entries(cases)) {
    STATE.schedule = sched; STATE.scheduler_running = true; STATE.admin_unlocked = unlocked;
    STATE.bookmarks = [];
    RESULTS = results;
    renderHomeNotice();
    out[name] = { hidden: !!el('homeNotice').hidden, html: el('homeNotice').innerHTML || '' };
  }
  out.errors = __CALLS.errors;
  console.log(JSON.stringify(out));
}, 60);
"""


@unittest.skipIf(NODE is None, "未安装 node，跳过")
class HomeCheckinNoticeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        responses = copy.deepcopy(RESPONSES)
        responses["/api/configs"] = copy.deepcopy(CONFIGS_RESPONSE)
        with open(STUB, encoding="utf-8") as fh:
            stub = fh.read()
        harness = "\n".join([stub, "globalThis.__RESPONSES = %s;" % json.dumps(responses),
                             SCENARIO.replace("__SCRIPT__", _inline_script())])
        with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False, encoding="utf-8") as fh:
            fh.write(harness)
            path = fh.name
        try:
            proc = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(path)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr[-2000:])
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_script_runs_without_errors(self):
        self.assertEqual(self.out["errors"], [])

    def test_quiet_when_nothing_failed(self):
        self.assertTrue(self.out["nothing_failed"]["hidden"])
        self.assertNotIn("data-home-checkin", self.out["nothing_failed"]["html"])

    def test_shows_how_many_accounts_failed(self):
        row = self.out["one_failed_with_retries"]
        self.assertFalse(row["hidden"])
        self.assertIn("data-home-checkin", row["html"])
        self.assertIn("1 个账号今天没签上", row["html"])
        self.assertIn("还会自动补签", row["html"])

    def test_says_when_no_more_automatic_retries(self):
        self.assertIn("不会再自动补签", self.out["retries_used_up"]["html"])

    def test_not_shown_while_the_account_is_still_running(self):
        self.assertNotIn("data-home-checkin", self.out["still_running"]["html"])

    def test_not_shown_to_a_locked_visitor(self):
        # 没解锁的人进不了签到中心，提示了也只能白点。
        self.assertNotIn("data-home-checkin", self.out["locked"]["html"])


class TemplateWiringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(TEMPLATE, encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_click_opens_todays_pending_list(self):
        handler = re.search(r"\$\('homeNotice'\)\.addEventListener\('click'(.*?)\n    \}\);", self.html, re.S)
        self.assertIsNotNone(handler)
        body = handler.group(1)
        self.assertIn("[data-home-checkin]", body)
        checkin = body[body.index("if (!btn.dataset.homeAlert)"):body.index("return;", body.index("if (!btn.dataset.homeAlert)"))]
        self.assertIn("switchView('checkin')", checkin)
        self.assertIn("setTodayFilter('pending')", checkin)

    def test_dot_sits_on_the_checkin_tab_not_settings(self):
        tab = re.search(r'data-view="checkin"[^>]*>(.*?)</button>', self.html, re.S)
        self.assertIsNotNone(tab)
        self.assertIn('id="schedDot"', tab.group(1))
        settings = re.search(r'data-view="settings"[^>]*>(.*?)</button>', self.html, re.S)
        if settings:
            self.assertNotIn('id="schedDot"', settings.group(1))
        self.assertIn('id="schedDotMore"', self.html)


if __name__ == "__main__":
    unittest.main()
