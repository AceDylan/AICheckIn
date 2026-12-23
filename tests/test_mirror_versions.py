"""Hub's real todo mirror writer + local synthetic versioned note API; never contact a provider."""
from types import SimpleNamespace
from unittest.mock import patch

import app as hub
from tests.test_ask_and_vault import HubCase


class MirrorVersionsTest(HubCase):
    def setUp(self):
        super().setUp()
        self.unlock()
        self.note = None
        self.revision = 0
        self.trace = []
        self.cap = True
        self.race = False
        self.versioned = True
        fake = patch.object(hub, "vault_call", self.remote)
        fake.start()
        self.addCleanup(fake.stop)

    def remote(self, method, path, payload=None):
        self.trace.append((method, path, payload))
        if path == "/health":
            return 200, {"version": "v1", "capabilities": {"conditionalNoteWrites": self.cap}}
        if method == "GET":
            if self.note is None:
                return 404, {"error": "Not found"}
            return 200, dict(content=self.note, **({"version": str(self.revision)} if self.versioned else {}))
        self.assertEqual(method, "PUT")
        if self.race:
            self.note = "笔记编辑器写入"
            self.revision += 1
        token = payload.get("expectedVersion")
        if (self.note is None and token is not None) or (self.note is not None and token != str(self.revision)):
            return 409, {}
        self.note = payload["content"]
        self.revision += 1
        return 200, {"ok": True, "version": str(self.revision)}

    def sync(self):
        self.trace.clear()
        status, _error = hub.vault_overwrite(hub.vault_todo_note(), hub.vault_todo_markdown(hub.read_todos()))
        return SimpleNamespace(status_code=status)

    def test_create_once_then_update_with_the_read_version(self):
        self.assertEqual(self.sync().status_code, 200)
        self.assertEqual([row[0] for row in self.trace], ["GET", "GET", "PUT"])
        self.assertNotIn("expectedVersion", self.trace[-1][2])
        self.client.post("/api/todos", json={"text": "事项"})
        self.assertEqual(self.sync().status_code, 200)
        self.assertEqual([row[0] for row in self.trace], ["GET", "PUT"])
        self.assertEqual(self.trace[-1][2]["expectedVersion"], "1")
        self.assertIn("- [ ] 事项", self.note)

    def test_existing_manual_content_and_changed_managed_body_survive_repeated_sync(self):
        self.assertEqual(self.sync().status_code, 200)
        pristine = self.note
        for content in ("自己的记录", pristine.replace("（空）", "自己的补充", 1), pristine + "\n补充"):
            self.note = content
            for _ in range(2):
                self.assertEqual(self.sync().status_code, 409)
                self.assertEqual(len(self.trace), 1)
                self.assertEqual(self.note, content)

    def test_both_create_and_replace_races_fail_without_retry(self):
        for existing in (False, True):
            self.race = False
            self.note = None
            if existing:
                self.assertEqual(self.sync().status_code, 200)
            self.race = True
            self.assertEqual(self.sync().status_code, 409)
            self.assertEqual(self.note, "笔记编辑器写入")
            self.assertEqual(sum(method == "PUT" for method, _, _ in self.trace), 1)

    def test_legacy_mirror_only_migrates_if_it_matches_current_todos_exactly(self):
        self.assertEqual(self.sync().status_code, 200)
        old = self.note.split("<!-- bookmark-hub:todo:v1:")[0].replace(hub._MIRROR_HINT, hub._LEGACY_MIRROR_HINT)
        self.note = hub._MIRROR_TIME.sub("> 最近同步：2001-03-04 05:06:07", old)
        self.assertEqual(self.sync().status_code, 200)
        self.assertIn("<!-- bookmark-hub:todo:v1:", self.note)
        self.note = old.replace("（空）", "我的待办", 1)
        self.assertEqual(self.sync().status_code, 409)
        self.assertEqual(len(self.trace), 1)
        self.assertIn("我的待办", self.note)

    def test_old_servers_are_never_probed_with_a_write(self):
        self.cap = False
        self.assertEqual(self.sync().status_code, 502)
        self.assertEqual([t[0] for t in self.trace], ["GET", "GET"])
        self.versioned = False
        self.note = "旧端手写"
        self.assertEqual(self.sync().status_code, 502)
        self.assertEqual(len(self.trace), 1)
        self.assertEqual(self.note, "旧端手写")

    def test_read_scope_or_temporary_read_failure_is_not_permission_to_create(self):
        for status in (403, 500, 0):
            with patch.object(hub, "vault_call", return_value=(status, {})) as get:
                response = self.sync()
                self.assertEqual(response.status_code, 502)
                self.assertEqual(get.call_count, 1)
                self.assertEqual(get.call_args.args[0], "GET")
