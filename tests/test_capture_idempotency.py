# -*- coding: utf-8 -*-
"""速记的幂等键：手机上超时后再点一次提交，不能写成两条。

  - 浏览器每次提交带一把键（请求头 Idempotency-Key），本站校验格式后原样转给 WebObsidian；格式不对就当没带；
  - 本站记住最近的键：同一把键写成功过就直接回上次的结果（deduped），不再打扰对面；
    同一把键的重试一直写第一次那篇（跨零点也不换到第二天）；
  - 对面说 deduped:true 时原样告诉浏览器；
  - 页面：同一次提交失败重试沿用键，改了字 / 成功之后换新键（node 里真跑 askToVault）。
"""
import copy
import http.server
import json
import os
import subprocess
import tempfile
import threading
import unittest

import app as app_module
from tests.test_ask_and_vault import HubCase, INBOX
from tests.test_script_boot import CONFIGS_RESPONSE, NODE, RESPONSES, STUB, _inline_script

KEY = "k3y-0123456789abcdef"


class CaptureKeyCase(HubCase):
    def setUp(self):
        super().setUp()
        saved = (dict(app_module._capture_keys), app_module.CAPTURE_KEYS_MAX)
        app_module._capture_keys.clear()
        self.addCleanup(lambda: (app_module._capture_keys.clear(), app_module._capture_keys.update(saved[0]),
                                 setattr(app_module, "CAPTURE_KEYS_MAX", saved[1])))

    def stub(self, *answers):
        """替掉出站调用：按顺序回 answers 里的 (状态码, 字典)，用完了一直回最后一个；记下每次的路径、请求体和请求头。"""
        calls, queue = [], list(answers) or [(200, {"ok": True})]

        def fake(method, path, payload=None, params="", headers=None):
            calls.append({"method": method, "path": path, "payload": payload, "headers": dict(headers or {})})
            return queue.pop(0) if len(queue) > 1 else queue[0]

        original = app_module.vault_call
        app_module.vault_call = fake
        self.addCleanup(lambda: setattr(app_module, "vault_call", original))
        return calls

    def post(self, text="记一笔", key=KEY):
        headers = {"Idempotency-Key": key} if key is not None else {}
        return self.client.post("/api/vault/capture", json={"text": text, "source": "memo"}, headers=headers)


class CaptureKeyTest(CaptureKeyCase):
    def test_the_key_is_passed_on_untouched(self):
        calls = self.stub()
        self.unlock()
        resp = self.post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls[0]["headers"], {"Idempotency-Key": KEY})
        self.assertFalse(resp.get_json()["deduped"])

    def test_a_malformed_key_counts_as_no_key(self):
        calls = self.stub()
        self.unlock()
        for bad in ("short", "x" * 65, "has space-012345", "ключ-0123456789", "<script>alert(1)</script>", "a/b-0123456789", ""):
            calls.clear()
            resp = self.post(key=bad)
            self.assertEqual(resp.status_code, 200, bad)
            self.assertEqual(calls[0]["headers"], {}, bad)    # 照旧追加，只是不带键
            self.assertNotIn("deduped", resp.get_json(), bad)
        self.assertEqual(app_module._capture_keys, {})
        for good in ("abcdefgh", "A" * 64, "0f8e2b1c-5d4a-4e3b-9c7d-112233445566", "____----"):
            self.assertEqual(app_module.clean_capture_key(good), good)

    def test_without_a_key_nothing_changes(self):
        calls = self.stub()
        self.unlock()
        self.assertEqual(self.post(key=None).status_code, 200)
        self.assertEqual(self.post(key=None).status_code, 200)
        self.assertEqual(len(calls), 2)   # 没带键 = 用户真的发了两次：两条

    def test_a_retry_after_a_lost_answer_is_not_written_twice(self):
        calls = self.stub()
        self.unlock()
        first = self.post().get_json()
        again = self.post().get_json()
        self.assertEqual(len(calls), 1)            # 第二次根本没去打扰对面
        self.assertTrue(again["ok"] and again["deduped"])
        self.assertEqual(again["path"], first["path"])
        self.assertEqual(again["url"], first["url"])

    def test_a_retry_after_a_failure_tries_again_with_the_same_key(self):
        calls = self.stub((0, {}), (200, {"ok": True}))
        self.unlock()
        self.assertEqual(self.post().status_code, 502)
        resp = self.post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c["headers"].get("Idempotency-Key") for c in calls], [KEY, KEY])
        self.assertEqual(calls[0]["path"], calls[1]["path"])
        self.assertEqual(self.post().get_json()["deduped"], True)
        self.assertEqual(len(calls), 2)

    def test_the_other_side_saying_deduped_is_passed_through(self):
        # 第一次其实写进去了、只是本站等超时了：重试时对面认出同一把键，回 deduped:true
        self.stub((0, {}), (200, {"ok": True, "deduped": True}))
        self.unlock()
        self.post()
        data = self.post().get_json()
        self.assertTrue(data["ok"] and data["deduped"])

    def test_a_retry_across_midnight_stays_in_the_first_note(self):
        calls = self.stub((0, {}), (200, {"ok": True}))
        self.unlock()
        self.assertEqual(self.post().status_code, 502)
        original = app_module.vault_capture_note
        app_module.vault_capture_note = lambda: INBOX + "/2099-01-02.md"
        self.addCleanup(lambda: setattr(app_module, "vault_capture_note", original))
        data = self.post().get_json()
        self.assertNotIn("2099-01-02", data["path"])
        self.assertEqual(calls[0]["path"], calls[1]["path"])
        calls.clear()
        self.post(key="another-key-0001")          # 新的一次提交才按新的日期
        self.assertIn("2099-01-02", calls[0]["path"])

    def test_two_submissions_with_the_same_text_are_two_entries(self):
        calls = self.stub()
        self.unlock()
        self.post(key="first-submit-0001")
        self.post(key="second-submit-002")
        self.assertEqual(len(calls), 2)

    def test_the_memory_is_bounded(self):
        calls = self.stub()
        self.unlock()
        app_module.CAPTURE_KEYS_MAX = 3
        for i in range(5):
            self.post(key="bounded-key-%04d" % i)
        self.assertEqual(len(app_module._capture_keys), 3)
        self.assertNotIn("bounded-key-0000", app_module._capture_keys)
        self.post(key="bounded-key-0004")
        self.assertEqual(len(calls), 5)            # 最近的还记得

    def test_a_locked_hub_never_reaches_the_key_memory(self):
        calls = self.stub()
        app_module.PRIVATE_MODE = True
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual((calls, app_module._capture_keys), ([], {}))


class CaptureKeyHeaderOnTheWireTest(CaptureKeyCase):
    """真的起一个本机 HTTP 服务：键确实在发给 WebObsidian 的请求头里，key 本身不能被这条请求头冒充覆盖。"""

    def setUp(self):
        super().setUp()
        self.seen = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PATCH(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                outer.seen.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true, "deduped": true}')

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        app_module.VAULT_URL = "http://127.0.0.1:%d" % self.server.server_address[1]

    def test_the_header_reaches_the_vault(self):
        self.unlock()
        data = self.post().get_json()
        self.assertEqual(self.seen[0]["idempotency-key"], KEY)
        self.assertEqual(self.seen[0]["x-api-key"], "wok_unit_test_key")
        self.assertTrue(data["deduped"])

    def test_extra_headers_cannot_replace_the_api_key(self):
        app_module.vault_call("PATCH", "/notes/a.md", {"append": "x"}, headers={"X-API-Key": "evil", "Idempotency-Key": KEY})
        self.assertEqual(self.seen[0]["x-api-key"], "wok_unit_test_key")
        self.assertEqual(self.seen[0]["idempotency-key"], KEY)


# ---------------------------------------------------------------------------
# 页面：同一次提交的重试沿用键
# ---------------------------------------------------------------------------

SCENARIO = r"""
el('askText').setSelectionRange = () => {};
__SCRIPT__
const sent = [];
let answer = { ok: false, error: '没收到回执' }, fail = false;
const realFetch = globalThis.fetch;
globalThis.fetch = function (url, opts) {
  if (String(url) !== '/api/vault/capture') return realFetch(url, opts);
  sent.push({ key: (opts.headers || {})['Idempotency-Key'] || '', body: JSON.parse(opts.body) });
  if (fail) return Promise.reject(new TypeError('Failed to fetch'));
  const body = JSON.parse(JSON.stringify(answer));
  return Promise.resolve({ ok: body.ok, status: body.ok ? 200 : 502, json: () => Promise.resolve(body) });
};
setTimeout(async () => {
  const out = { hints: [] };
  const submit = async (text) => { $('askText').value = text; await askToVault(); out.hints.push($('askHint').textContent); };
  openAsk('第一条', 'memo', '把便签发给 AI');
  fail = true; await submit('第一条');              // 网络断了
  fail = false; await submit('第一条');             // 对面没回执（502）
  out.keptText = $('askText').value;
  answer = { ok: true, path: '收件箱/2026-12-01.md', url: 'x' };
  await submit('第一条');                            // 重试成功
  openAsk('第一条', 'memo', '把便签发给 AI');
  await submit('第一条');                            // 用户真的又发了一次：新键
  answer = { ok: false, error: '没收到回执' };
  await submit('第二条');                            // 失败
  await submit('第二条，改了字');                    // 改了字：新键
  answer = { ok: true, path: '收件箱/2026-12-01.md', url: 'x', deduped: true };
  await submit('第二条，改了字');                    // 重试：对面说之前那次已经写进去了
  out.sent = sent.map((s) => s.key);
  out.texts = sent.map((s) => s.body.text);
  out.hasKeyInBody = sent.some((s) => 'key' in s.body || 'idempotency_key' in s.body);
  out.errors = __CALLS.errors;
  console.log(JSON.stringify(out));
}, 60);
"""


@unittest.skipIf(NODE is None, "未安装 node，跳过")
class CaptureKeyPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        responses = copy.deepcopy(RESPONSES)
        responses["/api/configs"] = dict(copy.deepcopy(CONFIGS_RESPONSE), vault={"url": "https://notes.example", "inbox": INBOX})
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

    def test_keys_have_the_accepted_shape_and_ride_in_the_header(self):
        for key in self.out["sent"]:
            self.assertRegex(key, r"^[A-Za-z0-9_-]{8,64}$")
        self.assertFalse(self.out["hasKeyInBody"])

    def test_a_retry_of_the_same_submission_reuses_its_key(self):
        k = self.out["sent"]
        self.assertEqual(len(k), 7)
        self.assertEqual(k[0], k[1])      # 网络断了 → 没回执：同一次提交
        self.assertEqual(k[1], k[2])      # → 重试成功：还是那把键

    def test_after_a_success_the_next_submission_gets_a_new_key(self):
        k = self.out["sent"]
        self.assertNotEqual(k[3], k[2])   # 同样的字、用户又发了一次：两条

    def test_changing_the_text_gets_a_new_key(self):
        k = self.out["sent"]
        self.assertNotEqual(k[4], k[3])
        self.assertNotEqual(k[5], k[4])   # 改了字
        self.assertEqual(k[6], k[5])      # 改完后的重试沿用

    def test_failures_reassure_that_a_retry_is_safe_and_keep_the_text(self):
        hints = self.out["hints"]
        for hint in (hints[0], hints[1], hints[4]):
            self.assertIn("再点一次", hint)
            self.assertIn("不会重复写入", hint)
        self.assertEqual(self.out["keptText"], "第一条")


if __name__ == "__main__":
    unittest.main()
