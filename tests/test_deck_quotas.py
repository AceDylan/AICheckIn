# -*- coding: utf-8 -*-
"""首页「官方额度」组件：后端换票/拉取/清洗/权限与前端按需刷新行为测试。"""
import copy
import json
import time
import unittest
from unittest import mock

from tests._support import StoreIsolationMixin, app_module  # noqa: F401
from tests.test_home_deck_ui import DeckScriptCase  # noqa: E402
from app import app  # noqa: E402

STRONG_PW = "StrongAdminPassword2026!"
STRONG_SECRET = "a" * 40
CHAT_URL = "https://halo.example.test:3001"
PUBLIC_ORIGIN = "https://hub.example.test:5526"

SAMPLE_UPSTREAM = {
    "fetched_at": 1798123456.5,
    "cache_ttl_seconds": 60,
    "extra_secret_field": "must_be_dropped",
    "quotas": [
        {
            "runner": "openai-codex",
            "label": "Hermes Codex",
            "available": True,
            "checked_at": 1798123450.0,
            "plan": "plus",
            "banked_resets": 2,
            "raw_token": "should-not-leak",
            "windows": [
                {"key": "five_hour", "label": "5 小时窗口", "utilization": 18.4, "resets_at": "2026-12-26T01:00:00+08:00"},
                {"key": "seven_day", "label": "7 天窗口", "utilization": 94.2, "resets_at": "2026-12-30T08:00:00+08:00"},
            ],
        },
        {
            "runner": "offiagy",
            "label": "offiagy",
            "available": True,
            "checked_at": 1798123455.0,
            "windows": [
                {"key": "five_hour", "label": "通用 5h", "utilization": 99, "resets_at": None},
                {"key": "claude_5h", "label": "Claude 5h", "utilization": 50, "resets_at": None},
                {"key": "gemini_5h", "label": "Gemini 5h", "utilization": 32.0, "resets_at": "2026-12-26T00:30:00+08:00"},
                {"key": "gemini_weekly", "label": "Gemini 每周", "utilization": 100.0, "resets_at": "2026-12-29T00:00:00+08:00"},
            ],
        },
        {
            "runner": "officlaude",
            "label": "官方 Claude",
            "available": False,
            "checked_at": 1798123452.0,
            "notice": "令牌续期中，请稍后重试",
            "windows": [],
        },
    ],
}


class QuotasBackendTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = app.test_client()
        app_module._clear_quotas_token_cache()
        self.addCleanup(app_module._clear_quotas_token_cache)

    def _patch_env(self, *, pw=STRONG_PW, chat_url=CHAT_URL, secret=STRONG_SECRET, origin=PUBLIC_ORIGIN, private=False):
        return mock.patch.multiple(
            app_module,
            ADMIN_PASSWORD=pw,
            CHAT_URL=chat_url,
            CHAT_SECRET=secret,
            PUBLIC_ORIGIN=origin,
            PRIVATE_MODE=private,
        )

    def _headers(self, pw=STRONG_PW):
        return {"X-Admin-Password": pw}

    def test_requires_admin_unlock_and_blocks_private_locked(self):
        with self._patch_env():
            resp = self.client.get("/api/deck/quotas")
            self.assertEqual(resp.status_code, 403)
            cfg = self.client.get("/api/configs").get_json()
            self.assertIs(cfg["quotas_ready"], False)
            self.assertEqual(cfg["quotas_reason"], "")

        with self._patch_env(private=True):
            resp = self.client.get("/api/deck/quotas")
            self.assertEqual(resp.status_code, 403)
            cfg = self.client.get("/api/configs").get_json()
            self.assertIs(cfg["quotas_ready"], False)

    def test_blocker_reasons_refuse_without_outbound_call(self):
        for overrides, expected_reason in (
            ({"chat_url": ""}, "chat_off"),
            ({"secret": ""}, "secret_unset"),
            ({"pw": ""}, "no_password"),
            ({"pw": "short"}, "password_short"),
        ):
            with self._patch_env(**overrides), mock.patch.object(app_module, "_quotas_http_request") as http_req:
                pw = overrides.get("pw", STRONG_PW)
                hdrs = self._headers(pw) if pw else {}
                cfg = self.client.get("/api/configs", headers=hdrs).get_json()
                self.assertIs(cfg["quotas_ready"], False, expected_reason)
                self.assertEqual(cfg["quotas_reason"], expected_reason)

                resp = self.client.get("/api/deck/quotas", headers=hdrs)
                self.assertEqual(resp.status_code, 503)
                self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                body = resp.get_json()
                self.assertFalse(body["ok"])
                self.assertEqual(body["reason"], expected_reason)
                http_req.assert_not_called()

    def test_fetches_via_hub_session_caches_token_and_whitelists_payload(self):
        calls = []

        def fake_http(url, method="GET", headers=None, body=None, timeout=10):
            calls.append((method, url, dict(headers or {}), body, timeout))
            if url.endswith("/api/v1/hub/session"):
                self.assertEqual(headers.get("Origin"), CHAT_URL)
                parsed = json.loads(body.decode("utf-8"))
                self.assertTrue(parsed["ticket"].startswith("v2.chat."))
                return 200, {"token": "jwt-admin-1", "expires_at": time.time() + 3600}
            if "/api/v1/hermes/quotas" in url:
                self.assertEqual(headers.get("Authorization"), "Bearer jwt-admin-1")
                return 200, copy.deepcopy(SAMPLE_UPSTREAM)
            raise AssertionError("unexpected url: " + url)

        with self._patch_env(), mock.patch.object(app_module, "_quotas_http_request", side_effect=fake_http):
            cfg = self.client.get("/api/configs", headers=self._headers()).get_json()
            self.assertIs(cfg["quotas_ready"], True)
            self.assertEqual(cfg["quotas_reason"], "")

            r1 = self.client.get("/api/deck/quotas?fresh=1", headers=self._headers())
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.headers.get("Cache-Control"), "no-store")
            d1 = r1.get_json()
            self.assertTrue(d1["ok"])
            self.assertNotIn("extra_secret_field", d1)
            self.assertEqual(len(d1["quotas"]), 3)
            self.assertNotIn("raw_token", json.dumps(d1))
            self.assertNotIn("jwt-admin-1", json.dumps(d1))
            self.assertNotIn(STRONG_SECRET, json.dumps(d1))
            self.assertEqual(d1["quotas"][0]["plan"], "plus")
            self.assertEqual(d1["quotas"][0]["banked_resets"], 2)
            self.assertTrue(calls[1][1].endswith("/api/v1/hermes/quotas?fresh=true"))

            # 第二次请求复用内存里的 token，不重复换票。
            r2 = self.client.get("/api/deck/quotas?fresh=0", headers=self._headers())
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(len(calls), 3)
            self.assertTrue(calls[2][1].endswith("/api/v1/hermes/quotas"))

    def test_reacquires_token_once_on_upstream_401(self):
        app_module._quotas_token_cache.update(token="stale-jwt", expires_at=time.time() + 3600, url=CHAT_URL)
        calls = []

        def fake_http(url, method="GET", headers=None, body=None, timeout=10):
            calls.append((method, url, headers.get("Authorization")))
            if url.endswith("/api/v1/hub/session"):
                return 200, {"token": "fresh-jwt", "expires_at": time.time() + 3600}
            if headers.get("Authorization") == "Bearer stale-jwt":
                return 401, {"detail": "Not authenticated"}
            return 200, copy.deepcopy(SAMPLE_UPSTREAM)

        with self._patch_env(), mock.patch.object(app_module, "_quotas_http_request", side_effect=fake_http):
            resp = self.client.get("/api/deck/quotas?fresh=1", headers=self._headers())
            self.assertEqual(resp.status_code, 200)
            self.assertEqual([c[2] for c in calls], ["Bearer stale-jwt", None, "Bearer fresh-jwt"])

    def test_handles_upstream_failures_and_timeouts_cleanly(self):
        with self._patch_env():
            with mock.patch.object(app_module, "_quotas_http_request", return_value=(401, {"detail": {"reason": "signature"}})):
                r = self.client.get("/api/deck/quotas", headers=self._headers())
                self.assertEqual(r.status_code, 502)
                self.assertEqual(r.get_json()["reason"], "secret_mismatch")
                self.assertIn("HUB_TRUSTED_EMBED_ADMIN_SECRET", r.get_json()["error"])

            with mock.patch.object(
                app_module,
                "_quotas_http_request",
                side_effect=app_module.QuotasError("请求 HaloWebUI 超时，请稍后重试", status=504, reason="timeout"),
            ):
                r = self.client.get("/api/deck/quotas", headers=self._headers())
                self.assertEqual(r.status_code, 504)
                self.assertEqual(r.get_json()["reason"], "timeout")

            with mock.patch.object(
                app_module,
                "_quotas_http_request",
                side_effect=[
                    (200, {"token": "jwt-ok", "expires_at": time.time() + 3600}),
                    (502, {"detail": "连不上 Hermes：请求超时"}),
                ],
            ):
                r = self.client.get("/api/deck/quotas", headers=self._headers())
                self.assertEqual(r.status_code, 502)
                self.assertIn("连不上 Hermes", r.get_json()["error"])


class QuotasFrontendScriptTest(DeckScriptCase):
    def _run_quotas_js(self, code, *, configs=None, cookies=None, wide=False):
        cfg = {"quotas_ready": True, "quotas_reason": ""}
        if configs:
            cfg.update(configs)
        prelude = """
        const _fetchLog = [];
        let _quotaMock = async () => ({ ok: true, quotas: [], fetched_at: 1798123456, cache_ttl_seconds: 60 });
        const _origFetch = globalThis.fetch;
        globalThis.fetch = async (url, opts) => {
          _fetchLog.push({ url: String(url), method: (opts && opts.method) || 'GET' });
          if (String(url).split('?')[0] === '/api/deck/quotas') {
            const payload = await _quotaMock(String(url), opts || {});
            return { ok: payload.ok !== false, status: payload._status || (payload.ok === false ? 502 : 200), json: async () => payload };
          }
          return _origFetch(url, opts);
        };
        """
        self.run_js(code, configs=cfg, cookies=cookies, wide=wide, prelude=prelude)

    def test_never_auto_fetches_on_load_open_toggle_or_tick(self):
        self._run_quotas_js("""
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 0);
            assert.ok($('quotasBox').innerHTML.includes('刷新额度'));
            assert.ok($('quotasBox').innerHTML.includes('不会自动查询'));
            assert.equal($('deckQuotasMeta').textContent, '点击刷新');
            toggleDeckOpen('quotas');
            toggleDeckFold('quotas');
            deckTick();
            renderDeck();
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 0);
        """, wide=False)

    def test_countdown_advances_without_fetching_and_fraction_is_not_empty(self):
        self._run_quotas_js("""
            let now = Date.now();
            Date.now = () => now;
            const win = { key: 'five_hour', utilization: 99.6, resets_at: new Date(now + 120000).toISOString() };
            _quotaMock = async () => ({ ok: true, fetched_at: now / 1000,
              quotas: [{runner:'officlaude', available:true, windows:[win]}] });
            await loadQuotas();
            const html = () => $('quotasBox').innerHTML;
            assert.ok(html().includes('约 2 分钟后'));
            assert.ok(html().includes('剩余 &lt;1%'));
            assert.ok(!html().includes('已用完'));
            assert.equal(deckSummary('quotas'), '最低 <1%');
            now += 60000;
            deckTick();
            assert.ok(html().includes('约 1 分钟后'));
            now += 600000;
            tickHeroClock();
            assert.ok(html().includes('已到重置时间，请刷新'));
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 1);
            win.utilization = 100;
            await loadQuotas();
            assert.equal(deckSummary('quotas'), '有耗尽');
            assert.ok(html().includes('已用完'));
        """)

    def test_backend_does_not_round_to_exhausted(self):
        payload = {"quotas": [{"runner": "officlaude", "available": True,
                               "windows": [{"key": "five_hour", "utilization": 99.999}]}]}
        cleaned = app_module._clean_official_quotas(payload)
        self.assertLess(cleaned["quotas"][0]["windows"][0]["utilization"], 100)

    def test_manual_refresh_renders_ordered_accounts_filters_offiagy_and_updates_summary(self):
        sample = json.dumps(SAMPLE_UPSTREAM)
        self._run_quotas_js(f"""
            _quotaMock = async (url) => {{
              assert.equal(url, '/api/deck/quotas?fresh=1');
              return Object.assign({{ ok: true }}, {sample});
            }};
            await loadQuotas();
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 1);
            const html = $('quotasBox').innerHTML;
            const runners = Array.from(html.matchAll(/data-quota-runner="([^"]+)"/g)).map(m => m[1]);
            assert.deepEqual(runners, ['officlaude', 'offiagy', 'openai-codex']);
            // offiagy 过滤掉 five_hour 与 claude_5h，保留 gemini_5h 与 gemini_weekly
            const offiagyChunk = html.split('data-quota-runner="offiagy"')[1].split('data-quota-runner="openai-codex"')[0];
            assert.ok(offiagyChunk.includes('data-quota-win="gemini_5h"'));
            assert.ok(offiagyChunk.includes('data-quota-win="gemini_weekly"'));
            assert.ok(!offiagyChunk.includes('claude_5h'));
            assert.ok(!offiagyChunk.includes('通用 5h'));
            assert.ok(offiagyChunk.includes('已用完'));
            // codex 显示 plan、备用重置、额度紧张
            const codexChunk = html.split('data-quota-runner="openai-codex"')[1];
            assert.ok(codexChunk.includes('plus'));
            assert.ok(codexChunk.includes('备用重置 2 次'));
            assert.ok(codexChunk.includes('额度紧张'));
            // officlaude 不可用展示 notice
            assert.ok(html.includes('令牌续期中，请稍后重试'));
            // 摘要显示有耗尽
            assert.equal(deckSummary('quotas'), '有耗尽');
        """, wide=True)

    def test_fuel_bay_renders_pilots_best_banner_glass_tanks_and_supply_ship(self):
        self._run_quotas_js("""
            let now = Date.parse('2026-12-26T00:00:00+08:00');
            Date.now = () => now;
            _quotaMock = async () => ({
              ok: true,
              fetched_at: now / 1000,
              quotas: [
                {
                  runner: 'officlaude',
                  available: true,
                  checked_at: now / 1000,
                  windows: [
                    { key: 'five_hour', label: '5 小时', utilization: 20, resets_at: '2026-12-26T02:30:00+08:00' },
                    { key: 'seven_day', label: '每周', utilization: 40, resets_at: '2026-12-29T12:00:00+08:00' },
                  ],
                },
                {
                  runner: 'offiagy',
                  available: true,
                  checked_at: now / 1000,
                  windows: [
                    { key: 'gemini_five_hour', label: 'Gemini 5 小时', utilization: 95, resets_at: '2026-12-26T01:00:00+08:00' },
                    { key: 'argon', label: 'Argon', utilization: 10, resets_at: null },
                  ],
                },
                {
                  runner: 'openai-codex',
                  available: true,
                  checked_at: now / 1000,
                  plan: 'Plus',
                  banked_resets: 1,
                  windows: [
                    { key: 'five_hour', label: '5 小时', utilization: 10, resets_at: '2026-12-26T04:00:00+08:00' },
                  ],
                },
              ],
            });
            // 未点击刷新前零图片请求
            assert.ok(!$('quotasBox').innerHTML.includes('/static/fuel/'));
            await loadQuotas();
            const html = $('quotasBox').innerHTML;
            assert.ok(html.includes('data-quota-fuel-best'));
            assert.ok(html.includes('/static/fuel/icon-battery.webp'));
            assert.ok(html.includes('现在油最多的是 Codex，还剩 90%'));
            assert.ok(html.includes('/static/fuel/pilot-0.webp'));
            assert.ok(html.includes('/static/fuel/pilot-1.webp'));
            assert.ok(html.includes('/static/fuel/pilot-2.webp'));
            assert.ok(html.includes('油够，航线随便挑。'));
            assert.ok(html.includes('油箱是满的，我检查过两遍。'));
            assert.ok(html.includes('呜，只够滑行了……'));
            assert.ok(html.includes('/static/fuel/cargo-freighter.webp'));
            assert.ok(html.includes('translateX(50%)'));
            assert.ok(html.includes('补给船几点到还不知道'));
            assert.ok(html.includes('class="fuel-tank is-low" role="alert"'));

            // 时间推进 1 小时，补给船航程同步前进且不发请求
            now += 3600000;
            deckTick();
            assert.ok($('quotasBox').innerHTML.includes('translateX(70%)'));
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 1);

            // 三位剩余额度相同时提示「三位的油一样多」
            _quotaMock = async () => ({
              ok: true,
              fetched_at: now / 1000,
              quotas: [
                { runner: 'officlaude', available: true, windows: [{ key: 'five_hour', label: '5 小时', utilization: 25 }] },
                { runner: 'offiagy', available: true, windows: [{ key: 'gemini_five_hour', label: 'Gemini 5 小时', utilization: 25 }] },
                { runner: 'openai-codex', available: true, windows: [{ key: 'five_hour', label: '5 小时', utilization: 25 }] },
              ],
            });
            await loadQuotas();
            assert.ok($('quotasBox').innerHTML.includes('三位的油一样多'));
        """, wide=True)

    def test_error_preserves_previous_data_and_escapes_html(self):
        sample = json.dumps(SAMPLE_UPSTREAM)
        self._run_quotas_js(f"""
            _quotaMock = async () => ({{ ok: false, error: '<img src=x onerror=1>网关超时' }});
            await loadQuotas();
            assert.equal(QUOTAS.loaded, false);
            assert.ok($('quotasBox').innerHTML.includes('&lt;img src=x onerror=1&gt;网关超时'));
            assert.ok(!$('quotasBox').innerHTML.includes('<img'));

            _quotaMock = async () => Object.assign({{ ok: true }}, {sample});
            await loadQuotas();
            assert.equal(QUOTAS.loaded, true);

            _quotaMock = async () => ({{ ok: false, error: '刷新失败测试' }});
            await loadQuotas();
            assert.equal(QUOTAS.loaded, true);
            assert.ok($('quotasBox').innerHTML.includes('quotas-err-bar'));
            assert.ok($('quotasBox').innerHTML.includes('刷新失败测试'));
            assert.ok($('quotasBox').innerHTML.includes('data-quota-runner="openai-codex"'));
        """, wide=True)

    def test_locked_and_not_ready_states_block_requests_and_clear_memory(self):
        self._run_quotas_js("""
            assert.equal($('quotasBox').hidden, true);
            assert.equal($('quotasRefresh').hidden, true);
            assert.ok($('quotasState').innerHTML.includes('data-deck-unlock'));
            await loadQuotas();
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 0);
        """, configs={"deck_locked": True, "admin_required": True, "admin_unlocked": False, "quotas_ready": False})

        self._run_quotas_js("""
            assert.equal($('quotasBox').hidden, true);
            assert.equal($('quotasRefresh').hidden, true);
            assert.ok($('quotasState').innerHTML.includes('HUB_CHAT_URL'));
            await loadQuotas();
            assert.equal(_fetchLog.filter(r => r.url.includes('/api/deck/quotas')).length, 0);
        """, configs={"deck_locked": False, "quotas_ready": False, "quotas_reason": "chat_off"})


if __name__ == "__main__":
    unittest.main()
