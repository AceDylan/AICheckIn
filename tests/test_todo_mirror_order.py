# -*- coding: utf-8 -*-
"""待办镜像（HUB_VAULT_TODO_MIRROR=1）：连着快速改几次，笔记里最后留下的必须是最后一次的状态。

以前每次变动起一个线程整篇覆盖，后发的可能先到、镜像停在旧状态。现在只有一个后台写手、按顺序写，
待写的只留最新一份（见 app._TodoMirror）；失败照旧只进日志。
"""
import threading
import time

import app as app_module
from tests.test_ask_and_vault import HubCase


class TodoMirrorOrderTest(HubCase):
    def setUp(self):
        super().setUp()
        app_module.VAULT_TODO_MIRROR = True
        self.writes, self.active, self.peak = [], [0], [0]
        self.lock = threading.Lock()
        original = app_module.vault_call
        self.addCleanup(lambda: setattr(app_module, "vault_call", original))
        self.addCleanup(lambda: app_module._todo_mirror.wait(app_module._todo_mirror._seq, 5))   # 后台写完再换回原来的出站调用

    def fake(self, gate=None, fail_first=False):
        def call(method, path, payload=None, params="", headers=None):
            if method == "GET":
                if path == "/health":
                    return 200, {"capabilities": {"conditionalNoteWrites": True}}
                with self.lock:
                    return (200, {"version": str(len(self.writes)), "content": self.writes[-1]}) if self.writes else (404, {})
            with self.lock:
                self.active[0] += 1
                self.peak[0] = max(self.peak[0], self.active[0])
                first = not self.writes and not getattr(call, "seen", False)
                call.seen = True
            if first and gate is not None:
                gate[0].set()
                gate[1].wait(3)            # 第一次写卡在路上：期间又来了好几份
            time.sleep(0.005)
            with self.lock:
                self.active[0] -= 1
                self.writes.append(payload["content"])
            if first and fail_first:
                raise OSError("network down")
            return 200, {"ok": True}
        app_module.vault_call = call

    def version(self, i):
        return [{"text": "第 %d 版" % i, "done": False}]

    def test_rapid_updates_end_with_the_last_state(self):
        started, release = threading.Event(), threading.Event()
        self.fake(gate=(started, release))
        tickets = [app_module.mirror_todos_later(self.version(0))]
        self.assertTrue(started.wait(3))
        tickets += [app_module.mirror_todos_later(self.version(i)) for i in range(1, 6)]
        release.set()
        self.assertTrue(tickets[-1].join(5))
        self.assertIn("第 5 版", self.writes[-1])
        self.assertEqual(self.peak[0], 1)                # 从不两份同时写
        self.assertEqual(len(self.writes), 2)            # 第 0 版在路上；1–4 版被第 5 版顶掉，不白写
        self.assertTrue(all(t.join(0) for t in tickets))

    def test_many_quick_changes_through_the_api_mirror_the_final_list(self):
        self.fake()
        self.unlock()
        for i in range(8):
            self.client.post("/api/todos", json={"text": "事项 %d" % i})
        app_module._todo_mirror.wait(app_module._todo_mirror._seq, 5)
        final = self.writes[-1]
        for i in range(8):
            self.assertIn("- [ ] 事项 %d" % i, final)
        self.assertEqual(self.peak[0], 1)

    def test_a_failed_write_only_logs_and_the_worker_keeps_going(self):
        self.fake(fail_first=True)
        self.assertTrue(app_module.mirror_todos_later(self.version(1)).join(5))
        self.assertTrue(app_module.mirror_todos_later(self.version(2)).join(5))
        self.assertIn("第 2 版", self.writes[-1])
