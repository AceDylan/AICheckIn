# -*- coding: utf-8 -*-
"""「改界面」：票据接口换成能派 runner 的模型、放不下就拒绝；拼出来的需求能被 Hermes 当成新任务；出图工具的参数。

点选本身（事件拦截、高亮、弹窗）在 tests/browser/verify_design.py 里用真浏览器验。
"""
import json
import os
import subprocess
import unittest

import app as app_module
from tests.test_ask_and_vault import ORIGIN, HubCase, like_halowebui, models_like_halowebui
from tests.test_script_boot import NODE

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INFO = {"where": "收藏库 › 日历", "path": "section#deckCalendar.deck-card", "size": "320×410", "env": "771×835 触屏 浅色 开壁纸"}


class DesignTicketTest(HubCase):
    def setUp(self):
        super().setUp()
        saved = app_module.DESIGN_MODEL
        self.addCleanup(lambda: setattr(app_module, "DESIGN_MODEL", saved))
        app_module.DESIGN_MODEL = "hermes-agent"

    def post(self, body):
        return self.client.post("/api/chat/ticket", json=body, headers={"Origin": ORIGIN})

    def test_goes_to_the_design_model(self):
        self.unlock()
        data = self.post({"prompt": "/officlaude Hub 界面需求", "design": True}).get_json()
        self.assertEqual(models_like_halowebui(data["url"]), "hermes-agent")
        self.assertEqual(like_halowebui(data["url"])[1], "/officlaude Hub 界面需求")

    def test_ordinary_questions_keep_the_chat_model(self):
        self.unlock()
        for flag in (None, False, "true", 1):
            data = self.post({"prompt": "你好", "design": flag}).get_json()
            self.assertEqual(data["model"], app_module.CHAT_MODEL, flag)

    def test_too_long_is_refused_not_cut(self):
        self.unlock()
        resp = self.post({"prompt": "很长" * 900, "design": True})
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("url", resp.get_json())

    def test_off_or_empty_is_refused(self):
        self.unlock()
        self.assertEqual(self.post({"prompt": " ", "design": True}).status_code, 400)
        app_module.DESIGN_MODEL = ""
        self.assertEqual(self.post({"prompt": "改", "design": True}).status_code, 400)
        self.assertIs(self.client.get("/api/configs").get_json()["chat"]["design"], False)

    def test_visitors_cannot_use_it(self):
        self.assertEqual(self.post({"prompt": "改", "design": True}).status_code, 403)


@unittest.skipUnless(NODE, "需要 node")
class ComposeTest(unittest.TestCase):
    def compose(self, want, mode):
        code = "require(%s); process.stdout.write(HubDesign.compose(%s, %s, %s));" % tuple(
            json.dumps(v) for v in (os.path.join(ROOT, "static", "design-pick.js"), INFO, want, mode))
        return subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True, timeout=20).stdout

    def test_reads_as_a_new_task_for_hermes(self):
        # Hermes 把「/officlaude 改 …」「补充 …」「继续 …」当成对正在跑的任务说话；「Hub」决定它在哪个仓库里跑。
        text = self.compose("太挤了", "plan")
        self.assertTrue(text.startswith("/officlaude Hub 界面需求"), text)

    def test_the_two_modes_say_what_was_authorised(self):
        plan, direct = self.compose("太挤了", "plan"), self.compose("太挤了", "direct")
        self.assertIn("我选定后再改代码，并按发布流程做", plan)
        self.assertIn("直接改，按发布流程做", direct)
        self.assertNotIn("效果图", direct)

    def test_the_request_stays_on_its_own_line(self):
        # 需求里的换行压成空格：不能靠换行冒充「位置 / 环境」那几行。
        lines = self.compose("第一行\n位置：别处", "plan").split("\n")
        self.assertEqual(lines[1], "要求：第一行 位置：别处")
        self.assertEqual(len(lines), 5)

    def test_the_instructions_it_points_to_exist(self):
        for path in ("docs/DESIGN_REQUEST.md", "tools/design_shots.py"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), path)


if __name__ == "__main__":
    unittest.main()
