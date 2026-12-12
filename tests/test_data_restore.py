# -*- coding: utf-8 -*-
"""「配置恢复」也能恢复待办、首页组件（倒数日 / 戒烟打卡 / 便签）、放假安排。

这三样各自存文件，写入前也各自留 .bak 和按天快照，但以前只能登服务器手工拷回来。
要点和 config.json 的恢复一样：id 只认白名单形态；坏备份不许拿来覆盖；
恢复前的样子落进 .bak，恢复错了还能再恢复回去。
"""
import json
import unittest

from tests._support import StoreIsolationMixin, app_module
from app import app  # noqa: E402

PASSWORD = "data-restore-test-4be19d"


class Base(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super(Base, self).setUp()
        app.config["TESTING"] = True
        self.addCleanup(setattr, app_module, "ADMIN_PASSWORD", app_module.ADMIN_PASSWORD)
        app_module.ADMIN_PASSWORD = PASSWORD
        self.write_config({"configs": [], "schedule": {"enabled": False}, "bookmarks": [], "link_groups": []})
        self.c = app.test_client()
        self.c.environ_base["HTTP_X_ADMIN_PASSWORD"] = PASSWORD

    def add_todo(self, text):
        resp = self.c.post("/api/todos", json={"text": text})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))

    def todo_texts(self):
        return [t["text"] for t in self.c.get("/api/todos").get_json()["todos"]]

    def backups(self, kind):
        return [b for b in self.c.get("/api/backups").get_json()["backups"] if b["kind"] == kind]


class ListingTest(Base):
    def test_config_entries_are_labelled(self):
        self.write_config({"configs": [], "proxy_url": "again", "schedule": {}, "bookmarks": [], "link_groups": []})
        for b in self.c.get("/api/backups").get_json()["backups"]:
            self.assertIn(b["kind"], ("config", "todos", "deck", "holidays"))
            self.assertTrue(b["kind_label"])

    def test_todo_backups_listed_with_a_summary(self):
        self.add_todo("买牛奶")
        self.add_todo("交房租")
        rows = self.backups("todos")
        ids = {b["id"] for b in rows}
        self.assertIn("bak", ids)
        self.assertIn(app_module._today_str(), ids)
        latest = [b for b in rows if b["id"] == "bak"][0]
        self.assertTrue(latest["valid"])
        self.assertIn("待办 1 条", latest["summary"])
        self.assertEqual(latest["kind_label"], "待办")

    def test_listing_needs_the_admin_password(self):
        self.add_todo("一")
        self.add_todo("二")
        self.assertIn(app.test_client().get("/api/backups").status_code, (401, 403))

    def test_broken_snapshot_is_listed_as_invalid(self):
        (self.data_dir / "deck.json.bak").write_text("{broken", encoding="utf-8")
        row = [b for b in self.backups("deck") if b["id"] == "bak"][0]
        self.assertFalse(row["valid"])


class RestoreTest(Base):
    def restore(self, kind, source):
        return self.c.post("/api/configs/restore", json={"kind": kind, "source": source})

    def test_restores_todos_and_keeps_what_it_replaced(self):
        self.add_todo("买牛奶")
        self.add_todo("交房租")          # .bak 里只有「买牛奶」
        self.assertEqual(len(self.todo_texts()), 2)
        resp = self.restore("todos", "bak")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(self.todo_texts(), ["买牛奶"])
        # 恢复前的两条留在 .bak，再恢复一次就回来了。
        saved = json.loads((self.data_dir / "todos.json.bak").read_text(encoding="utf-8"))
        self.assertEqual(len(saved["todos"]), 2)
        self.assertEqual(self.restore("todos", "bak").status_code, 200)
        self.assertEqual(len(self.todo_texts()), 2)

    def test_restores_the_deck(self):
        (self.data_dir / "deck.json.bak").write_text(json.dumps({"memo": {"text": "备忘一下"}}), encoding="utf-8")
        resp = self.restore("deck", "bak")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        on_disk = json.loads((self.data_dir / "deck.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["memo"]["text"], "备忘一下")

    def test_restores_holidays_and_drops_bad_years(self):
        from tests.test_holidays import BUILTIN_2026
        good = dict(BUILTIN_2026, source={})
        (self.data_dir / "holidays.json.bak").write_text(
            json.dumps({"plans": {"2026": good, "1999": good, "oops": good}}), encoding="utf-8")
        app_module._holiday_cache["checks"] = {"stale": (0, {})}
        resp = self.restore("holidays", "bak")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(list(app_module.read_holidays()), ["2026"])
        self.assertEqual(app_module._holiday_cache["checks"], {})

    def test_bad_identifier_is_rejected(self):
        for bad in ("../../etc/passwd", "nope", "", "2026-9-1"):
            self.assertEqual(self.restore("todos", bad).status_code, 400, bad)

    def test_unknown_kind_is_rejected(self):
        self.assertEqual(self.restore("../config", "bak").status_code, 400)
        self.assertEqual(self.restore("history", "bak").status_code, 400)

    def test_missing_backup_is_404(self):
        self.assertEqual(self.restore("deck", "bak").status_code, 404)
        self.assertEqual(self.restore("todos", "2026-01-01").status_code, 404)

    def test_broken_backup_does_not_overwrite(self):
        self.add_todo("留着")
        (self.data_dir / "todos.json.bak").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.restore("todos", "bak").status_code, 400)
        self.assertEqual(self.todo_texts(), ["留着"])

    def test_restore_needs_the_admin_password(self):
        self.add_todo("一")
        self.add_todo("二")
        resp = app.test_client().post("/api/configs/restore", json={"kind": "todos", "source": "bak"},
                                      headers={"Sec-Fetch-Site": "same-origin"})
        self.assertIn(resp.status_code, (401, 403))
        self.assertEqual(len(self.todo_texts()), 2)

    def test_config_restore_still_defaults_to_config(self):
        resp = self.c.post("/api/configs/restore", json={"source": "bak"})
        self.assertEqual(resp.status_code, 404)   # 没写过第二次，config.json.bak 还不存在


if __name__ == "__main__":
    unittest.main()
