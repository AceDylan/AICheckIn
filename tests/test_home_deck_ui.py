# -*- coding: utf-8 -*-
"""首页组件（今日 / 待办 / 戒烟打卡）：页面结构、偏好白名单、样式护栏，
以及把真实页面脚本放进 node 里跑：组件的添加 / 移除 / 排序、旧版布局的迁移、今日一行、农历与节日、戒烟打卡。"""
import copy
import json
import os
import re
import subprocess
import unittest
from pathlib import Path

from tests._support import StoreIsolationMixin, app_module  # noqa: F401  须早于 app 导入
from tests.test_script_boot import NODE, STUB, RESPONSES, _inline_script
from app import app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KINDS = ["calendar", "today", "todo", "smoke", "quotas", "later", "feeds", "city"]
CARD_IDS = {"calendar": "deckCalendar", "today": "deckToday", "todo": "homeTodo", "smoke": "deckSmoke", "quotas": "deckQuotas",
            "later": "deckLater", "feeds": "deckFeeds", "city": "deckCity"}


def deck_section(script):
    return script[script.index("// ===== 首页组件 ====="):script.index("// ===== 首页待办 =====")]


class DeckMarkupTest(StoreIsolationMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
        cls.script = _inline_script()

    def block(self, start, end):
        return self.html[self.html.index(start):self.html.index(end, self.html.index(start))]

    def test_every_card_is_a_static_labelled_node_outside_the_rerendered_list(self):
        """renderHome() 每敲一个搜索字符都会重写 #homeList：组件放在里面，便签写到一半的字和焦点就没了。"""
        deck = self.block('id="homeDeck"', 'class="home-main"')
        self.assertNotIn('id="homeList"', deck)
        self.assertLess(self.html.index('id="homeDeck"'), self.html.index('id="homeList"'))
        self.assertIn('<div class="home-deck" id="homeDeck" hidden>', self.html)            # 数据到位前不露面
        self.assertRegex(deck, r'id="deckTabs" role="group" aria-label="首页组件"')
        for kind in KINDS:
            card = CARD_IDS[kind]
            tag = re.search(r'<section class="deck-card[^"]*" id="%s" data-deck="%s" aria-labelledby="(\w+)" hidden>' % (card, kind), deck)
            self.assertIsNotNone(tag, kind)
            self.assertRegex(deck, r'<h2[^>]*id="%s"' % tag.group(1))
            # 标题行两个按钮：菜单（移动 / 移除）与收起，都声明了自己的状态。
            self.assertRegex(deck, r'data-deck-menu="%s" aria-haspopup="menu" aria-expanded="false"' % kind)
            self.assertRegex(deck, r'data-deck-fold="%s" aria-expanded="true" aria-controls="\w+Body"' % kind)
        self.assertEqual(sorted(re.findall(r'data-deck="(\w+)"', deck)), sorted(KINDS))

    def test_script_and_markup_agree_on_the_kinds(self):
        kinds = re.findall(r"\{ id: '(\w+)', el: '(\w+)', name: '", deck_section(self.script))
        self.assertEqual(dict(kinds), CARD_IDS)
        self.assertIn("const DECK_DEFAULT = ['calendar', 'today', 'todo', 'smoke', 'quotas'];", self.script)

    def test_inputs_live_in_their_own_forms_and_are_ignored_by_password_managers(self):
        """页面上有管理密码框：不在自己表单里的文本框会被当成「用户名」，手机上一点就弹已存密码。"""
        form = self.block('id="weatherForm"', "</form>")
        self.assertIn('autocomplete="off"', form)
        self.assertNotIn('type="password"', form)
        tag = re.search(r'<input[^>]*id="weatherQuery"[^>]*>', form).group(0)
        for marker in ("data-1p-ignore", 'data-lpignore="true"', "data-bwignore", 'data-form-type="other"'):
            self.assertIn(marker, tag)
        # 戒烟打卡：按钮 + 热力图 + 可选折叠烟价表单（独立表单且避开密码管理器）。
        smoke = self.block('id="deckSmoke"', "</section>")
        smoke_form = self.block('id="smokeCfgForm"', "</form>")
        self.assertIn('autocomplete="off"', smoke_form)
        self.assertNotIn('type="password"', smoke_form)
        for fid in ("smokeCigsInput", "smokePriceInput", "smokeStartInput", "smokeGoalInput", "smokeGoalPriceInput"):
            stag = re.search(rf'<input[^>]*id="{fid}"[^>]*>', smoke_form).group(0)
            for marker in ("data-1p-ignore", 'data-lpignore="true"', "data-bwignore", 'data-form-type="other"'):
                self.assertIn(marker, stag)
        self.assertIn('<button type="button" class="smoke-check" id="smokeCheck" aria-pressed="false">', smoke)
        self.assertIn('id="smokeMap" role="group" aria-label=', smoke)

    def test_menu_and_manager_live_outside_the_workspace(self):
        """菜单挂在 <body> 下：放在卡片里会被卡片边缘裁掉、被后面的卡片盖住。"""
        menu = self.block('id="deckMenu"', "</div>")
        self.assertIn('role="menu"', menu)
        self.assertIn(" hidden>", menu)
        self.assertEqual(re.findall(r'role="menuitem" data-deck-act="(\w+)"', menu), ["up", "down", "remove", "manage"])
        self.assertLess(self.html.index("</main>"), self.html.index('id="deckMenu"'))
        modal = self.block('id="deckModal"', 'id="todoSortMenu"')
        self.assertIn('role="dialog" aria-modal="true" aria-labelledby="deckModalTitle"', modal)
        for needle in ('id="deckPicker"', 'id="deckLive" aria-live="polite"', 'id="deckSortHint"', 'id="deckReset"', 'id="deckModalClose"'):
            self.assertIn(needle, modal)
        # 入口：首页工具条、「外观」弹窗、标签条末尾。
        self.assertIn('id="homeDeckBtn"', self.block('id="homeTools"', 'id="homeSearchBox"'))
        self.assertIn('id="openDeckModal"', self.block('id="homeLookModal"', 'id="deckMenu"'))
        self.assertIn("data-deck-manage", self.script)

    def test_layout_cookies_are_whitelisted(self):
        section = deck_section(self.script)
        self.assertIn("new RegExp('(?:^|; )' + name + '=([a-z.]{1,80})(?:;|$)')", section)
        self.assertIn("filter(id => DECK_IDS.includes(id) && !seen.has(id) && seen.add(id))", section)
        self.assertIn("readPref('bh_home_deck_open', DECK_IDS.concat('none'), 'none')", section)
        names = set(re.findall(r"write(?:Pref|DeckList)\('(bh_\w+)'", section))
        self.assertEqual(names, {"bh_home_deck", "bh_home_deck_fold", "bh_home_deck_open"})

    def test_no_browser_storage_polling_or_third_party_requests(self):
        section = deck_section(self.script)
        for banned in ("localStorage", "sessionStorage", "setInterval", "eval(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(banned, section)
        # 日历、节日全在浏览器里现算，不问任何外部服务；同步放假安排也只问本站（由服务端去中国政府网取）。
        self.assertNotRegex(section, r"https?://")
        urls = re.findall(r"(?:deckApi|holidayApi)\('([^']+)'", section)
        self.assertGreaterEqual(len(urls), 5)
        for url in urls:
            self.assertTrue(url.startswith(("/api/deck/", "/api/holidays/")), url)
        self.assertEqual(re.findall(r"fetch\(([^,)]+)", section), ["url"])          # 只有 deckApi 这一处发请求
        # 不另开定时器：每分钟跟着首页时钟走一次。
        self.assertNotRegex(section, r"setTimeout\(")
        self.assertIn("deckTick();", self.script[self.script.index("function tickHeroClock()"):])

    def test_user_text_is_escaped_before_it_reaches_html(self):
        section = deck_section(self.script)
        self.assertIn("${escapeHtml(pl.name)}", section)                     # 搜到的城市名
        self.assertIn("escapeHtml(WEATHER.error)", section)
        self.assertIn("${escapeHtml(f.name)}", section)
        self.assertIn("escapeHtml(alert)", section)
        self.assertNotRegex(section, r"\$\{(?:pl|place|f|span)\.name\}")

    def test_page_is_served_with_the_deck_and_unchanged_csp(self):
        resp = app.test_client().get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn('id="homeDeck"', resp.get_data(as_text=True))
        csp = resp.headers["Content-Security-Policy"]
        self.assertIn("img-src 'self' data:", csp)
        self.assertIn("connect-src 'self'", csp)


class DeckStyleGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        css = (ROOT / "static" / "app-v3.css").read_text(encoding="utf-8")
        cls.css = css
        cls.deck = css[css.index("首页组件（"):css.index("首页待办（")]

    def test_hidden_attribute_wins_over_display_rules(self):
        rule = re.search(r"\n(\.home-deck\[hidden\][^{]*)\{ display: none; \}", self.deck).group(1)
        for sel in (".deck-card[hidden]", ".deck-state[hidden]", ".weather-form[hidden]", ".smoke-box[hidden]"):
            self.assertIn(sel, rule)

    def test_narrow_layout_is_a_tab_strip_with_one_open_card(self):
        self.assertIn(".deck-card:not(.is-open) { display: none; }", self.deck)
        self.assertIn(".home-deck { width: 100%; min-width: 0; margin-inline: 0; }", self.deck)
        tabs = re.search(r"\n\.deck-tabs \{([^}]*)\}", self.deck).group(1)
        self.assertIn("overflow-x: auto", tabs)
        # 靠左起排、不居中（不用 justify-content:center，溢出时左端绝不会被裁掉）。
        self.assertNotIn("justify-content", tabs)
        self.assertNotIn(".deck-tab:first-child { margin-left: auto; }", self.deck)

    def test_board_only_on_wide_screens_and_follows_the_nav(self):
        self.assertIn("container-type: inline-size;", re.search(r"\n\.deck-card \{([^}]*)\}", self.deck).group(1))
        rail = self.deck[self.deck.index("@media (min-width: 1100px)"):self.deck.index("@media (min-width: 1280px)")]
        full = self.deck[self.deck.index("@media (min-width: 1280px)"):self.deck.index("@media (max-width: 760px)")]
        for block, prefix in ((rail, "html.nav-rail "), (full, "")):
            self.assertIn(prefix + ".home-body.has-deck .home-deck { order: 1; }", block)                        # 图标在上、组件在下
            self.assertIn(prefix + ".home-body.has-deck .deck-tabs { display: none; }", block)
            self.assertIn(prefix + ".home-body.has-deck .deck-card:not([hidden]) { display: block; grid-area: 1 / 1; width: var(--deck-w, 100%);", block)      # 不能把 hidden 的卡片也放出来
            self.assertIn(prefix + ".home-body.has-deck .deck-card.is-folded .deck-body { display: none; }", block)
            self.assertNotIn("sticky", block)
            self.assertNotIn("overflow-y", block)
        # 两段规则只差前缀；脚本里判断「是不是看板」用的是同一对门槛。
        self.assertEqual(rail.replace("html.nav-rail ", "").replace("1100px", "1280px").strip(), full.strip())
        script = _inline_script()
        self.assertIn("const DECK_BOARD_QUERIES = { rail: '(min-width: 1100px)', full: '(min-width: 1280px)' };", script)

    def test_fuel_docks_switch_layout_by_card_width(self):
        """几个账号总是同宽同高：窄时竖排，中等宽度一个账号一条，够宽就并排；不再有单独一张被拉成整行。"""
        self.assertIn("@container ((min-width: 600px) and (max-width: 999.9px)) or (min-width: 1800px) {", self.deck)
        self.assertIn(".fuel-bay { grid-template-columns: repeat(var(--docks, 3), minmax(0, 1fr)); gap: 12px; }", self.deck)
        self.assertNotIn(":last-child:nth-of-type(odd)", self.deck)
        self.assertIn('<div class="fuel-bay" style="--docks:${ordered.length}">', _inline_script())

    def test_touch_targets_and_ios_zoom(self):
        mobile = self.deck[self.deck.rindex("@media (max-width: 760px)"):]
        self.assertRegex(mobile, r"\.deck-tab \{[^}]*min-height: 40px")
        self.assertIn("@media (pointer: coarse) { .smoke-check { min-height: 46px; } .today-chip, .cal-chip { min-height: 32px; } .cal-day { min-height: 44px; } }", self.deck)   # 折叠屏内屏超过 760px 也是触屏
        self.assertRegex(mobile, r"\.memo-text \{ font-size: 16px; \}")
        self.assertRegex(self.deck, r"\.deck-pick-grip|touch-action")
        self.assertRegex(self.css, r"\.todo-grip \{[^}]*touch-action: none")      # 弹窗里的把手复用它

    def test_focus_and_degradation_paths(self):
        self.assertRegex(self.deck, r"\.deck-tab:focus-visible[^{]*\{ outline: 2px solid var\(--accent\)")
        self.assertIn(".smoke-check:focus-visible, .smoke-cell:focus-visible { outline: 2px solid var(--accent);", self.deck)
        self.assertIn("@media (forced-colors: active) { .smoke-cell { border: 1px solid CanvasText; }", self.deck)
        self.assertIn(".cal-day:focus-visible { outline: 2px solid var(--accent);", self.deck)
        self.assertIn("@media (forced-colors: active) { .cal-day.is-picked { outline: 2px solid Highlight; }", self.deck)
        # 打卡的动画只播一次；减弱动态时关掉。
        self.assertNotIn("infinite", self.deck[self.deck.index("/* ---------- 戒烟打卡"):])
        self.assertIn("@media (prefers-reduced-motion: reduce) { .smoke-cell.is-pop, .smoke-check.is-pop { animation: none; }", self.deck)
        self.assertRegex(self.deck, r"@media \(prefers-reduced-motion: reduce\) \{ \.deck-tab, \.deck-fold \.ic")
        self.assertNotIn("backdrop-filter", self.deck)


@unittest.skipIf(NODE is None, "未安装 node")
class DeckScriptCase(unittest.TestCase):
    DECK = {"days": [], "memo": {"text": "", "updated_at": ""}, "weather": None, "clocks": None, "smoke": {"days": []}}
    # 夹具里的「今天」：2026-09-20（周日，国庆调休上班日），离中秋节（9 月 25 日）5 天。
    NOW = "CAL.now = () => new Date(2026, 8, 20, 10, 30);"

    def run_js(self, assertions, configs=None, cookies=None, wide=False, tz=None, extra=None, prelude=""):
        """tz：给 node 进程设时区；extra：其它接口的桩响应 {路径: 响应体}；
        prelude：在页面脚本之前执行的代码（比如包一层 fetch 记下请求体）。"""
        responses = copy.deepcopy(RESPONSES)
        responses["/api/configs"].update({"todos": [], "todos_locked": False, "todos_error": "",
                                          "deck": copy.deepcopy(self.DECK), "deck_locked": False, "deck_error": ""})
        responses["/api/configs"].update(configs or {})
        responses.update(copy.deepcopy(extra or {}))
        script = "\n".join([
            Path(STUB).read_text(),
            "globalThis.__RESPONSES = " + json.dumps(responses) + ";",
            # DOM 桩的 document.cookie 只是个字符串属性，写一个会冲掉其它的；这里换成一只真正按名字存取的罐子。
            "{ const jar = new Map(); Object.defineProperty(document, 'cookie', { configurable: true,"
            "  get() { return Array.from(jar, ([k, v]) => k + '=' + v).join('; '); },"
            "  set(text) { const m = /^\\s*([^=;]+)=([^;]*)/.exec(String(text)); if (!m) return;"
            "    if (/max-age=0/.test(text)) jar.delete(m[1]); else jar.set(m[1], m[2]); } }); }",
            "for (const [k, v] of Object.entries(" + json.dumps(cookies or {}) + ")) document.cookie = k + '=' + v;",
            "globalThis.matchMedia = () => ({ matches: " + ("true" if wide else "false") + ", addEventListener() {} });",
            "const assert = require('node:assert/strict');",
            prelude,
            "document.querySelectorAll('.tab').forEach(t => { t.addEventListener = (name, fn) => { t[name] = fn; }; });",
            _inline_script().replace("const CAL = { now: () => new Date(),", "const CAL = { now: () => new Date(2026, 8, 20, 10, 30),"),
            "const tick = () => new Promise(r => setTimeout(r, 5));",
            "const shown = () => " + json.dumps(list(CARD_IDS.items())) + ".filter(([, el]) => !$(el).hidden).map(([id]) => id);",
            "setTimeout(async () => { try {", assertions,
            "assert.deepEqual(__CALLS.errors, []); assert.deepEqual(__CALLS.rejections, []);",
            "console.log('ok'); } catch(e) { console.error(e); process.exitCode = 1; } }, 30);",
        ])
        env = dict(os.environ, TZ=tz) if tz else None
        proc = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=20, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr[-3000:])
        self.assertIn("ok", proc.stdout)


class DeckLayoutScriptTest(DeckScriptCase):
    def test_defaults_are_calendar_today_todo_smoke_and_quotas(self):
        self.run_js("""
            assert.deepEqual(deckOrder(), ['calendar', 'today', 'todo', 'smoke', 'quotas']);
            assert.deepEqual(shown(), ['calendar', 'today', 'todo', 'smoke', 'quotas']);
            assert.equal($('homeDeck').hidden, false);
            assert.ok($('homeBody').classList.contains('has-deck'));
            assert.deepEqual(deckFolds(), []);
            assert.equal(deckOpenId(), '');                                  // 手机上默认全收着，只露一行标签
        """)

    def test_cookie_values_outside_the_whitelist_are_dropped(self):
        self.run_js("""
            assert.deepEqual(deckOrder(), ['smoke', 'todo']);                // 不认识的 id、重复的 id 都丢掉，顺序保留
            assert.deepEqual(shown().sort(), ['smoke', 'todo']);
            assert.deepEqual(deckFolds(), ['smoke']);
            assert.equal(deckOpenId(), '');                                  // 展开的那张已经不在首页上：作废
            document.cookie = 'bh_home_deck=<img src=x>'; renderDeck();      // 整个格式不对：当没写过，回落到默认
            assert.deepEqual(deckOrder(), ['calendar', 'today', 'todo', 'smoke', 'quotas']);
            document.cookie = 'bh_home_deck=none'; renderDeck();             // 明确的「一个都不要」
            assert.deepEqual(deckOrder(), []);
            assert.equal($('homeDeck').hidden, true);
            assert.ok(!$('homeBody').classList.contains('has-deck'));
            assert.deepEqual(shown(), []);
        """, cookies={"bh_home_deck": "smoke.evil.todo.smoke", "bh_home_deck_fold": "smoke.nope", "bh_home_deck_open": "today"})

    def test_old_layouts_keep_the_calendar_fold_the_rest_into_today_and_gain_smoke(self):
        """2026-12 以前的组件：日历照旧，天气 / 时间进度并成「今日」，其余下架；戒烟打卡补在最后，升级后不用自己去挑。"""
        self.run_js("""
            assert.deepEqual(deckOrder(), ['calendar', 'today', 'todo', 'smoke']);
            assert.deepEqual(deckFolds(), ['calendar', 'today']);             // 收着的天气 → 收着的今日；折叠列表不补组件
            document.cookie = 'bh_home_deck=memo.todo'; renderDeck();
            assert.deepEqual(deckOrder(), ['todo', 'smoke']);                  // 只放过便签和待办的：便签没了，戒烟补上
            document.cookie = 'bh_home_deck=todo'; renderDeck();
            assert.deepEqual(deckOrder(), ['todo']);                           // 新格式写过的值原样尊重
            document.cookie = 'bh_home_deck=constructor.todo'; renderDeck();
            assert.deepEqual(deckOrder(), ['todo']);                           // 原型链上的名字不算旧组件
        """, cookies={"bh_home_deck": "calendar.weather.todo.days.progress.clocks", "bh_home_deck_fold": "calendar.weather"})

    def test_add_remove_and_reorder_persist_to_the_cookie(self):
        self.run_js("""
            setDeckOn('smoke', true);
            assert.deepEqual(deckOrder(), ['today', 'todo', 'smoke']);
            assert.equal(deckOpenId(), 'smoke');                              // 标签条布局：顺手展开给人看
            assert.ok($('deckSmoke').classList.contains('is-open'));
            assert.equal(moveDeck('smoke', -1), true);
            assert.deepEqual(deckOrder(), ['today', 'smoke', 'todo']);
            assert.equal($('deckLive').textContent, '「戒烟」移到第 2 位，共 3 个');
            assert.equal(moveDeck('today', -1), false);                       // 已经在头上
            assert.equal(moveDeck('todo', 1), false);
            setDeckOn('today', false);
            assert.deepEqual(deckOrder(), ['smoke', 'todo']);
            assert.deepEqual(shown().sort(), ['smoke', 'todo']);
            assert.equal(moveDeck('today', 1), false);                        // 没放上首页的挪不了
            setDeckOn('bogus', true); setDeckOn('weather', true);   // 下架的组件加不回来
            assert.deepEqual(deckOrder(), ['smoke', 'todo']);
            setDeckOn('smoke', false); setDeckOn('todo', false);
            assert.equal(document.cookie.includes('bh_home_deck=none'), true);
            assert.equal($('homeDeck').hidden, true);
        """, cookies={"bh_home_deck": "today.todo"})

    def test_fold_button_means_different_things_in_the_two_layouts(self):
        self.run_js("""
            toggleDeckFold('today');                                           // 看板：各收各的
            assert.deepEqual(deckFolds(), ['today']);
            assert.ok($('deckToday').classList.contains('is-folded'));
            assert.ok(!$('homeTodo').classList.contains('is-folded'));
            toggleDeckFold('today');
            assert.deepEqual(deckFolds(), []);
            assert.equal(document.cookie.includes('bh_home_deck_fold=none'), true);
        """, wide=True)
        self.run_js("""
            toggleDeckOpen('todo');                                            // 标签条：同一时间只展开一张
            assert.equal(deckOpenId(), 'todo');
            toggleDeckOpen('smoke');
            assert.equal(deckOpenId(), 'smoke');
            assert.ok($('deckSmoke').classList.contains('is-open') && !$('homeTodo').classList.contains('is-open'));
            toggleDeckFold('smoke');                                           // 卡片上的按钮此时就是「收起来」
            assert.equal(deckOpenId(), '');
            assert.deepEqual(deckFolds(), []);                                 // 不去动看板的收起状态
        """)

    def test_board_plan_fills_the_gaps_and_picks_flexible_widths(self):
        self.run_js("""
            const clash = (ps) => ps.some((p, i) => ps.slice(i + 1).some(q => p.c < q.c + q.span && q.c < p.c + p.span && p.y < q.y + q.h && q.y < p.y + p.h));
            const at = (ps, id) => ps.find(p => p.id === id);
            // 五列、全部展开：额度挑两列，正好填进「今日」「待办」下面；谁也不压谁。
            const all = [{ id: 'calendar', h: { 1: 540 } }, { id: 'today', h: { 1: 170 } }, { id: 'todo', h: { 1: 170 } }, { id: 'smoke', h: { 1: 820 } },
                { id: 'quotas', h: { 1: 870, 2: 640, 3: 384, 4: 384, 5: 310 } }, { id: 'city', h: { 1: 440, 2: 380 } }];
            let p = planDeck(all, 5);
            assert.equal(clash(p), false);
            assert.deepEqual([at(p, 'quotas').c, at(p, 'quotas').span, at(p, 'quotas').y], [1, 2, 186]);
            assert.deepEqual([at(p, 'city').c, at(p, 'city').y], [4, 0]);
            // 三列：额度竖排占一列，三列差不多齐。
            p = planDeck(all.map(c => c.id === 'quotas' ? { id: c.id, h: { 1: 870, 2: 640, 3: 384 } } : c), 3);
            assert.equal(clash(p), false);
            assert.equal(at(p, 'quotas').span, 1);
            // 只剩额度展开：铺满整行。
            assert.deepEqual(planDeck([all[4]], 5), [{ id: 'quotas', span: 5, h: 310, c: 0, y: 0 }]);
            assert.deepEqual(planDeck([], 4), []);
            // 内容变高：列和宽度不动，只把下面的往下推。
            const kept = settleDeck([{ id: 'a', c: 0, span: 1, y: 0, h: 300 }, { id: 'b', c: 1, span: 1, y: 0, h: 100 }, { id: 'c', c: 0, span: 2, y: 116, h: 50 }]);
            assert.deepEqual(kept.map(s => [s.id, s.c, s.span, s.y]), [['a', 0, 1, 0], ['b', 1, 1, 0], ['c', 0, 2, 316]]);
        """)

    def test_board_writes_positions_only_on_wide_screens(self):
        script = """
            globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
            $('deckCards').clientWidth = 2416;
            for (const id of ['deckCalendar', 'deckToday', 'homeTodo', 'deckSmoke', 'deckQuotas']) $(id).offsetHeight = 50;
            renderDeck();
            const px = (id, k) => parseFloat($(id).style['--deck-' + k]);
        """
        cookies = {"bh_home_deck": "calendar.today.todo.smoke.quotas", "bh_home_deck_fold": "calendar.today.todo.smoke"}
        self.run_js(script + """
            // 收起的四张在最上面均分一行，展开的额度在下面铺满。
            assert.deepEqual(['deckCalendar', 'deckToday', 'homeTodo', 'deckSmoke'].map(id => [px(id, 'x'), px(id, 'y'), px(id, 'w')]), [[0, 0, 592], [608, 0, 592], [1216, 0, 592], [1824, 0, 592]]);
            assert.deepEqual([px('deckQuotas', 'x'), px('deckQuotas', 'y'), px('deckQuotas', 'w')], [0, 66, 2416]);
        """, cookies=cookies, wide=True)
        self.run_js(script + "assert.ok(Number.isNaN(px('deckCalendar', 'x')));", cookies=cookies)

    def test_tab_strip_carries_a_one_line_summary(self):
        self.run_js("""
            const tabs = $('deckTabs').innerHTML;
            assert.ok(tabs.includes('data-deck-tab="today"') && tabs.includes('9月20日'));
            assert.ok(tabs.includes('data-deck-tab="todo"') && tabs.includes('2 项'));
            assert.ok(tabs.includes('data-deck-tab="smoke"') && tabs.includes('>3 天<'));
            assert.ok(tabs.includes('data-deck-manage'));
            assert.ok(tabs.indexOf('data-deck-tab="todo"') < tabs.indexOf('data-deck-tab="today"'));   // 跟着 Cookie 里的顺序
            // 内容没变就不重写（重写会丢掉标签上的焦点）。
            $('deckTabs').innerHTML = 'UNTOUCHED'; renderDeck();
            assert.equal($('deckTabs').innerHTML, 'UNTOUCHED');
        """, cookies={"bh_home_deck": "todo.today.smoke"}, configs={
            "todos": [{"id": "a", "text": "x", "done": False}, {"id": "b", "text": "y", "done": False}, {"id": "c", "text": "z", "done": True}],
            "deck": dict(DeckScriptCase.DECK, smoke={"days": ["2026-09-17", "2026-09-18", "2026-09-19"]})})

    def test_private_shell_hides_every_card(self):
        self.run_js("assert.equal($('homeDeck').hidden, true); assert.deepEqual(shown(), []);",
                    configs={"private": True, "locked": True, "todos": [], "todos_locked": True, "deck_locked": True,
                             "link_groups": [], "bookmarks": [], "configs": []})

    def test_locked_visitor_sees_prompts_not_data(self):
        self.run_js("""
            assert.ok($('smokeState').innerHTML.includes('data-deck-unlock'));
            assert.equal($('smokeBox').hidden, true);
            assert.equal($('deckToday').hidden, false);                       // 日期、农历、节日不含私人数据，访客也能看
            assert.equal($('deckCalendar').hidden, false);
            assert.ok($('calNext').innerHTML.includes('中秋节') && $('calGrid').innerHTML.includes('>休<'));
            const strip = $('todayStrip').innerHTML;
            assert.ok(strip.includes('中秋节') && !strip.includes('看天气'));   // 天气要管理权限：不出现
            assert.equal($('weatherEdit').hidden, true);
            assert.equal($('calPlan').hidden, true);
            const smokeTab = $('deckTabs').innerHTML.split('data-deck-tab="smoke"')[1].split('</button>')[0];
            assert.ok(!smokeTab.includes(' 天'), smokeTab);                     // 标签上也不露打卡天数
        """, configs={"admin_required": True, "admin_unlocked": False, "todos_locked": True, "deck_locked": True,
                     "configs": [], "configs_hidden": True})

    def test_picker_lists_enabled_first_then_the_rest(self):
        self.run_js("""
            renderDeckPicker();
            const html = $('deckPicker').innerHTML;
            const order = Array.from(html.matchAll(/data-deck-pick="(\\w+)"/g)).map(m => m[1]);
            assert.deepEqual(order, ['smoke', 'today', 'calendar', 'todo', 'quotas', 'later', 'feeds', 'city']);
            assert.equal((html.match(/ is-on"/g) || []).length, 2);
            assert.equal((html.match(/data-deck-grip/g) || []).length, 2);       // 只有已添加的能排序
            assert.equal((html.match(/data-deck-toggle checked/g) || []).length, 2);
            assert.ok(html.includes('aria-label="在首页显示戒烟"'));
            assert.equal(deckSummaryText(), '戒烟、今日');
        """, cookies={"bh_home_deck": "smoke.today"})


class CalendarScriptTest(DeckScriptCase):
    """农历与节日的计算（「今日」那一行用它们）。"""

    def test_lunar_dates_and_festivals(self):
        self.run_js("""
            const N = (y, m, d) => dayNum(y, m, d);
            assert.equal(lunarText(lunarOf(N(2026, 9, 25))), '八月十五');
            assert.equal(lunarText(lunarOf(N(2025, 7, 25))), '闰六月初一');
            assert.deepEqual(festivalsOf(N(2026, 9, 25)), ['中秋节']);
            assert.deepEqual(festivalsOf(N(2026, 2, 17)), ['春节']);
            assert.deepEqual(festivalsOf(N(2026, 2, 16)), ['除夕']);             // 乙巳年腊月只有 29 天：除夕是廿九
            assert.deepEqual(festivalsOf(N(2025, 1, 28)), ['除夕']);             // 甲辰年腊月也只有 29 天
            assert.deepEqual(festivalsOf(N(2024, 2, 9)), ['除夕']);              // 癸卯年腊月有三十
            assert.deepEqual(festivalsOf(N(2024, 2, 8)), []);
            assert.deepEqual(festivalsOf(N(2026, 6, 19)), ['端午节']);
            assert.deepEqual(festivalsOf(N(2026, 10, 18)), ['重阳节']);
            assert.deepEqual(festivalsOf(N(2026, 5, 10)), ['母亲节']);
            assert.deepEqual(festivalsOf(N(2026, 6, 21)), ['父亲节']);
            assert.deepEqual(festivalsOf(N(2026, 10, 1)), ['国庆节']);
            assert.deepEqual(festivalsOf(N(2025, 7, 29)), []);                   // 闰六月初五不是端午
            assert.deepEqual(festivalsOf(N(2026, 9, 21)), []);
            // 清明是节气：2024–2028 分别落在 4、4、5、5、4 日。
            assert.deepEqual([2024, 2025, 2026, 2027, 2028].map(qingmingDay), [4, 4, 5, 5, 4]);
            assert.deepEqual(festivalsOf(N(2026, 4, 5)), ['清明节']);
            // 同一天两个节日：放假的排前面。2020-10-01 既是国庆也是中秋。
            assert.deepEqual(festivalsOf(N(2020, 10, 1)), ['国庆节', '中秋节']);
        """)

    def test_next_festival_headline_and_official_holiday_plan(self):
        self.run_js("""
            const today = todayNum();
            assert.equal(dayKey(today), '2026-09-20');
            const next = upcomingFestivals(today, 3);
            assert.deepEqual(next.map(f => [f.name, f.in, f.off]), [['中秋节', 5, true], ['国庆节', 11, true], ['重阳节', 28, false]]);
            const head = $('calNext').innerHTML;
            assert.ok(head.includes('下一个节日') && head.includes('<strong class="cal-next-name">中秋节</strong>'));
            assert.ok(head.includes('<b>5</b>') && head.includes('9月25日 周五 · 放假 9/25–9/27 共 3 天'));
            assert.ok(head.includes('国庆节<b>11 天</b>') && head.includes('重阳节<b>28 天</b>'));
            assert.equal($('deckCalendarMeta').textContent, '9月20日 周日 · 调休上班');      // 今天正好是国庆的调休上班日
            assert.equal($('calMonth').textContent, '2026年9月');
            assert.equal($('calToday').hidden, true);
            // 月历：周一起头；今天那格标「班」，中秋三天标「休」，节日名顶替农历。
            const grid = $('calGrid').innerHTML;
            assert.ok(grid.indexOf('data-cal-day="' + dayNum(2026, 8, 31) + '"') < grid.indexOf('data-cal-day="' + dayNum(2026, 9, 1) + '"'));
            const cell = (n) => { const at = grid.indexOf('data-cal-day="' + n + '"'); return grid.slice(grid.lastIndexOf('<button', at)).split('</button>')[0]; };
            assert.ok(/is-today is-picked[^"]*is-work/.test(cell(today)) && cell(today).includes('>班<'));
            assert.ok(cell(today).includes('tabindex="0"') && cell(today).includes('农历八月初十'));
            const moon = cell(dayNum(2026, 9, 25));
            assert.ok(moon.includes('is-fest') && moon.includes('is-off') && moon.includes('>休<') && moon.includes('<span class="cal-sub">中秋节</span>'));
            assert.ok(moon.includes('tabindex="-1"') && moon.includes('中秋节假期') && moon.includes('5 天后'));
            assert.ok(cell(dayNum(2026, 9, 11)).includes('<span class="cal-sub">八月</span>'));            // 初一显示月名
            assert.equal($('calDetail').textContent, '9月20日 周日 · 农历八月初十 · 调休上班 · 今天');
        """)

    def test_headline_on_a_festival_day_and_inside_a_holiday(self):
        self.run_js("""
            const at = (y, m, d) => { CAL.now = () => new Date(y, m - 1, d, 9); CAL.y = 0; CAL.picked = 0; renderDeck(); return $('calNext').innerHTML; };
            let html = at(2026, 9, 25);
            assert.ok(html.includes('>今天<') && html.includes('>中秋节<') && html.includes('放假 9/25–9/27 共 3 天 · 第 1 天'));
            assert.ok($('deckTabs').innerHTML.includes('今天 中秋节'));
            html = at(2026, 10, 3);
            assert.ok(html.includes('>放假中<') && html.includes('国庆节假期') && html.includes('10/1–10/7 · 第 3 天，共 7 天'));
            assert.ok(html.includes('<b>4</b>') && html.includes('天后收假'));
            assert.ok(html.includes('重阳节<b>15 天</b>'));
            assert.ok(/is-off[^>]*>元旦<b>90 天<\\/b>/.test(html));                  // 后面几个里总带一个放假的
            html = at(2026, 2, 16);
            assert.ok(html.includes('>今天<') && html.includes('>除夕<') && html.includes('放假 2/15–2/23 共 9 天 · 第 2 天'));
            // 还没公布放假安排的年份：节日照常，只是没有「休 / 班」和放假区间。
            html = at(2027, 9, 10);
            assert.ok(html.includes('>今天<') && html.includes('>教师节<'));
            assert.ok(html.includes('中秋节<b>5 天</b>'));
            assert.ok(!$('calGrid').innerHTML.includes('cal-badge'));
        """)

    def test_picking_days_and_changing_months(self):
        self.run_js("""
            const today = todayNum();
            pickCalDay(dayNum(2026, 10, 1));
            assert.equal($('calMonth').textContent, '2026年10月');
            assert.equal($('calToday').hidden, false);
            assert.equal($('calDetail').textContent, '10月1日 周四 · 农历八月廿一 · 国庆节 · 国庆节假期 · 11 天后');
            assert.ok(/is-picked[^>]*data-cal-day="%d"/.test($('calGrid').innerHTML.replace(/\\n\\s*/g, ' ')) || $('calGrid').innerHTML.includes('is-picked'));
            shiftCalMonth(1); shiftCalMonth(1); shiftCalMonth(1);
            assert.equal($('calMonth').textContent, '2027年1月');
            shiftCalMonth(-1);
            assert.equal($('calMonth').textContent, '2026年12月');
            pickCalDay(today);
            assert.equal(CAL.picked, 0);                                        // 点回今天 = 跟着今天走
            assert.equal($('calMonth').textContent, '2026年9月');
            assert.equal($('calToday').hidden, true);
            // 没变就不重画：搜索框每敲一个字都会 renderHome()，月历里的键盘焦点不能因此丢掉。
            $('calGrid').innerHTML = 'UNTOUCHED'; renderHome();
            assert.equal($('calGrid').innerHTML, 'UNTOUCHED');
        """.replace("%d", "\\\\d+"))

    def test_midnight_rollover_follows_today(self):
        self.run_js("""
            assert.ok($('calDetail').textContent.startsWith('9月20日'));
            CAL.now = () => new Date(2026, 8, 21, 0, 0, 30);
            tickHeroClock();
            assert.ok($('calDetail').textContent.startsWith('9月21日'));
            assert.ok($('calNext').innerHTML.includes('<b>4</b>'));
            assert.equal($('deckCalendarMeta').textContent, '9月21日 周一');
        """)

    def test_holiday_sync_entry_sits_under_the_calendar_for_admins(self):
        self.run_js("""
            assert.equal($('calPlan').hidden, false);
            assert.equal($('calPlanText').textContent, '放假安排：2026 年已收录 · 2027 年未收录');
            STATE.holidays = { plans: { 2027: { off: [['元旦', '2027-01-01', '2027-01-01']], work: [] } } };
            renderCalendar();                                                  // 放假安排一变，签名跟着变：不用手动清
            assert.equal($('calPlan').hidden, false);                          // 两年都有了也留着入口：随时可以再查一遍
            assert.equal($('calPlanText').textContent, '放假安排：2026 年已收录 · 2027 年已收录');
        """)

    def test_lunar_table_matches_the_reference_day_by_day(self):
        """农历表逐日锁定：1900-01-31 到 2100-12-31 共 73384 天的换算结果，校验值取自与香港天文台数据逐日核对过的一份。

        表里任何一位数字被改错，这里都会红。特意不用浏览器的 Intl 农历：它把 2027 年春节算成 2 月 7 日。"""
        self.run_js("""
            let h = 0x811c9dc5, days = 0;
            for (let n = dayNum(1900, 1, 31); n <= dayNum(2100, 12, 31); n++) {
                const lu = lunarOf(n);
                LUNAR.cache.clear();
                for (const ch of [lu.y, lu.m, lu.d, lu.leap ? 1 : 0].join('.') + ';') { h ^= ch.charCodeAt(0); h = Math.imul(h, 0x01000193) >>> 0; }
                days++;
            }
            assert.equal(days, 73384);
            assert.equal(h.toString(16), '2a6fd7a');
            // 表的范围之外：不给农历，别的照常。
            assert.equal(lunarOf(dayNum(1900, 1, 30)), null);
            assert.equal(lunarOf(dayNum(2101, 1, 29)), null);
            assert.deepEqual(festivalsOf(dayNum(2150, 10, 1)), ['国庆节']);
        """)

    def test_well_known_festival_dates(self):
        self.run_js("""
            const on = (name, from, to) => { for (let n = from; n <= to; n++) if (festivalsOf(n).includes(name)) return dayKey(n); return ''; };
            const year = (name, y) => on(name, dayNum(y, 1, 1), dayNum(y, 12, 31));
            assert.deepEqual([2024, 2025, 2026, 2027, 2028, 2029, 2030].map(y => year('春节', y)),
                ['2024-02-10', '2025-01-29', '2026-02-17', '2027-02-06', '2028-01-26', '2029-02-13', '2030-02-03']);
            assert.deepEqual([2025, 2026, 2027].map(y => year('中秋节', y)), ['2025-10-06', '2026-09-25', '2027-09-15']);
            assert.deepEqual([2025, 2026, 2027].map(y => year('端午节', y)), ['2025-05-31', '2026-06-19', '2027-06-09']);
            assert.deepEqual([year('元宵节', 2026), year('七夕', 2026), year('重阳节', 2026), year('腊八节', 2026)],
                ['2026-03-03', '2026-08-19', '2026-10-18', '2026-01-26']);
        """)

    def test_holiday_plan_table_is_well_formed(self):
        """放假安排是照抄的：每段假期起止有序、调休上班日不落在假期里、2026 年七个法定节日一个不少。"""
        self.run_js("""
            const plan = holidayPlan();
            assert.deepEqual(plan.spans.filter(s => dayOf(s.from).y === 2026).map(s => s.name), STATUTORY_FESTIVALS);
            for (const s of plan.spans) assert.ok(s.to >= s.from && s.to - s.from < 10, s.name);
            for (const n of plan.work) { assert.ok(!plan.off.has(n)); assert.ok([0, 6].includes(dayOf(n).w), dayKey(n)); }   // 调休上班只会占周末
            // 每个法定节日当天都落在它自己的假期里。
            for (const s of plan.spans) {
                let hit = false;
                for (let n = s.from; n <= s.to; n++) if (festivalsOf(n).includes(s.name)) hit = true;
                assert.ok(hit, s.name);
            }
            assert.equal(plan.spans.filter(s => dayOf(s.from).y === 2026).reduce((sum, s) => sum + s.to - s.from + 1, 0), 3 + 9 + 3 + 5 + 3 + 3 + 7);   // 以后加了别的年份也不受影响
        """)




class TodayScriptTest(DeckScriptCase):
    """夹具时间：2026-09-20（周日，国庆调休上班日）10:30，离中秋节（9 月 25 日）5 天。"""

    def test_strip_shows_date_lunar_festival_and_year(self):
        self.run_js("""
            const strip = $('todayStrip').innerHTML;
            assert.ok(strip.includes('<b>9月20日</b><span>周日</span><span class="today-lunar">农历八月初十</span>'), strip);
            assert.ok(strip.includes('today-chip is-work">今天调休上班'), strip);
            assert.ok(/today-chip is-off" title="9月25日 周五 · 放假 9\\/25–9\\/27 共 3 天">中秋节 <b>5<\\/b> 天/.test(strip), strip);
            assert.equal((strip.match(/中秋节/g) || []).length, 1);            // 下一个节日本身就放假：不重复列
            assert.ok(strip.includes('今年 <b>71%</b>') && strip.includes('今年第 263 天，还剩 102 天'), strip);
            assert.ok(strip.includes('data-weather-set'), strip);              // 还没选城市：给一枚「选个城市」
            assert.equal($('weatherForm').hidden, true);
            assert.equal($('weatherEdit').hidden, true);
            assert.ok(!strip.includes('today-alert'));
            // 没变就不重写：搜索框每敲一个字都会走到这里。
            $('todayStrip').innerHTML = 'UNTOUCHED'; renderHome();
            assert.equal($('todayStrip').innerHTML, 'UNTOUCHED');
        """)

    def test_festival_day_holiday_and_years_without_a_plan(self):
        self.run_js("""
            const at = (y, m, d) => { CAL.now = () => new Date(y, m - 1, d, 9); renderDeck(); return $('todayStrip').innerHTML; };
            let html = at(2026, 9, 25);
            assert.ok(html.includes('is-fest">今天 中秋节') && html.includes('中秋节假期 <b>1/3</b>') && html.includes('国庆节 <b>6</b> 天'), html);
            html = at(2026, 10, 3);
            assert.ok(html.includes('国庆节假期 <b>3/7</b>') && html.includes('重阳节 <b>15</b> 天'), html);
            assert.ok(!html.includes('元旦'));                                  // 正在放假：不再补下一个放假的
            html = at(2026, 10, 19);
            assert.ok(html.includes('圣诞节 <b>67</b> 天') && /is-off"[^>]*>元旦 <b>74<\\/b> 天/.test(html), html);   // 下一个节日不放假：补上下一个放假的
            html = at(2027, 9, 10);
            assert.ok(html.includes('今天 教师节') && /title="9月15日 周三">中秋节 <b>5<\\/b> 天/.test(html), html);   // 还没公布安排：没有放假区间
            assert.ok($('deckTabs').innerHTML.includes('9月10日'));
        """)

    WEATHER = {"ok": True, "place": {"name": "上海", "region": "上海市，中国", "lat": 31.222, "lon": 121.458}, "stale": False, "age": 180,
               "weather": {"now": {"temp": 24.7, "feels": 27.7, "humidity": 81, "wind": 10.1, "code": 3, "is_day": True, "time": ""},
                           "rain": {"pop": 86, "at": "08:00"}, "sun": {"rise": "05:45", "set": "17:43"}, "tz": "Asia/Shanghai",
                           "days": [{"date": "2026-09-2%d" % i, "code": c, "max": 28 - i, "min": 22 - i, "pop": 50} for i, c in enumerate((3, 61, 0, 95, 71))]}}

    def test_weather_chip_after_one_fetch(self):
        self.run_js("""
            await tick(); await tick();
            const strip = $('todayStrip').innerHTML;
            assert.ok(/today-chip today-wx is-alert" title="上海市，中国 · 体感 28° · 湿度 81%">/.test(strip), strip);
            assert.ok(strip.includes('<b>25°</b>阴<small>22°~28°</small>'), strip);
            assert.ok(strip.includes('today-alert') && strip.includes('08:00 前后可能下雨（86%）'), strip);
            assert.equal($('deckTodayMeta').textContent, '上海');
            assert.equal($('weatherEdit').hidden, false);                     // 没设管理密码 = 能换城市
            assert.ok($('deckTabs').innerHTML.includes('9月20日 25° 阴'));
            renderDeck(); deckTick(); await tick();
            assert.equal(__CALLS.fetches.filter(u => u.startsWith('/api/deck/weather')).length, 1);   // 还新鲜，不重复取
            WEATHER.at -= WEATHER_FRESH_MS + 1; deckTick(); await tick();
            assert.equal(__CALLS.fetches.filter(u => u.startsWith('/api/deck/weather')).length, 2);   // 放久了，下一次节拍重新取
            openWeatherForm(true);
            assert.equal($('weatherForm').hidden, false);
            openWeatherForm(false);
            assert.equal($('weatherForm').hidden, true);
        """, configs={"deck": dict(self.DECK, weather=self.WEATHER["place"])}, extra={"/api/deck/weather": self.WEATHER})

    def test_weather_alert_rules(self):
        self.run_js("""
            assert.equal(weatherAlert({ rain: { at: '15:00', pop: 60 }, days: [] }), '15:00 前后可能下雨（60%）');
            assert.equal(weatherAlert({ rain: null, days: [{ max: 20, min: 12 }, { max: 11, min: 5 }] }), '明天降温 9°（5° ~ 11°）');
            assert.equal(weatherAlert({ rain: null, days: [{ max: 20, min: 12 }, { max: 14, min: 8 }] }), '');   // 降 6°：不吵
            assert.equal(weatherAlert({ rain: null, days: [{ max: 20, min: 12 }] }), '');
        """)

    def test_without_a_city_or_when_locked_nothing_is_fetched(self):
        self.run_js("""
            await tick();
            assert.equal(__CALLS.fetches.filter(u => u.startsWith('/api/deck/weather')).length, 0);
        """)
        self.run_js("""
            await tick();
            assert.equal(__CALLS.fetches.filter(u => u.startsWith('/api/deck/weather')).length, 0);
            assert.equal($('weatherForm').hidden, true);
        """, configs={"admin_required": True, "admin_unlocked": False, "deck_locked": True,
                      "deck": dict(self.DECK, weather=self.WEATHER["place"])})

    def test_weather_error_offers_retry(self):
        self.run_js("""
            await tick(); await tick();
            const strip = $('todayStrip').innerHTML;
            assert.ok(strip.includes('data-weather-retry') && strip.includes('天气暂时取不到') && strip.includes('连不上 Open-Meteo'), strip);
            deckTick(); await tick();
            assert.equal(__CALLS.fetches.filter(u => u.startsWith('/api/deck/weather')).length, 1);   // 两分钟内不重试
        """, configs={"deck": dict(self.DECK, weather=self.WEATHER["place"])},
            extra={"/api/deck/weather": {"ok": False, "error": "连不上 Open-Meteo（URLError）"}})

    def test_midnight_rollover_follows_today(self):
        self.run_js("""
            assert.ok($('todayStrip').innerHTML.includes('9月20日'));
            CAL.now = () => new Date(2026, 8, 21, 0, 0, 30);
            tickHeroClock();
            assert.ok($('todayStrip').innerHTML.includes('<b>9月21日</b><span>周一</span>'));
            assert.ok($('todayStrip').innerHTML.includes('中秋节 <b>4</b> 天'));
        """)


class SmokeScriptTest(DeckScriptCase):
    """戒烟打卡。夹具「今天」是 2026-09-20（周日）。"""
    RECORD = ("{ const inner = globalThis.fetch; globalThis.__SENT = [];"
              "  globalThis.fetch = (url, opts) => { if (opts && opts.method === 'PUT') __SENT.push([String(url), JSON.parse(opts.body)]);"
              "    return inner(url, opts); }; }")

    def days(self, *keys):
        return {"deck": dict(self.DECK, smoke={"days": list(keys)})}

    def test_streak_best_total_and_levels(self):
        self.run_js("""
            const N = (m, d) => dayNum(2026, m, d), set = smokeDaySet(), today = todayNum();
            assert.deepEqual(smokeStats(set, today), { streak: 3, best: 10, total: 13, done: false, next: 7, last: 3 });   // 今天还没打：从昨天往回数
            set.add(today);
            assert.equal(smokeStats(set, today).streak, 4);
            set.delete(N(9, 18));
            assert.equal(smokeStats(set, today).streak, 2);                    // 断了一天：重新数
            const s2 = smokeDaySet();
            assert.deepEqual([N(8, 1), N(8, 7), N(8, 10), N(9, 17)].map(n => smokeLevel(s2, n)), [1, 2, 2, 1]);
            assert.equal(smokeLevel(s2, N(8, 11)), 0);
            const long = new Set(); for (let k = 0; k < 40; k++) long.add(today - k);
            assert.deepEqual([today - 39, today - 33, today - 26, today - 10, today].map(n => smokeLevel(long, n)), [1, 2, 3, 4, 4]);
        """, configs=self.days(*["2026-08-%02d" % d for d in range(1, 11)] + ["2026-09-17", "2026-09-18", "2026-09-19", "bad"]))

    def test_card_renders_hero_and_map_without_the_planet_script(self):
        self.run_js("""
            assert.equal($('smokeBox').hidden, false);
            assert.equal($('smokeStreak').textContent, '3');
            assert.equal($('smokeSub').textContent, '累计 3 天');
            assert.equal($('smokeSub').title, '累计 3 天 · 最长 3 天');
            assert.equal($('smokeCheckText').textContent, '今天没抽烟');
            assert.equal($('deckSmokeMeta').textContent, '今天还没打卡');
            const map = $('smokeMap').innerHTML;
            assert.equal((map.match(/data-smoke-day=/g) || []).length, 19 * 7 + 7);   // 20 周：今天是周日，这一周正好满
            assert.equal((map.match(/is-future/g) || []).length, 0);
            assert.equal((map.match(/tabindex="0"/g) || []).length, 1);          // 整张图只占一个 Tab 停靠点
            assert.ok(map.includes('aria-label="9月20日 周日（今天）：没打卡"'));
            assert.ok(map.includes('aria-label="9月19日 周六：没抽烟"'));
            assert.ok(map.indexOf('data-smoke-day="' + dayNum(2026, 9, 14) + '"') < map.indexOf('data-smoke-day="' + dayNum(2026, 9, 20) + '"'));
            assert.ok(/<span style="grid-column:\\d+">9月<\\/span>/.test(map));
        """, configs=self.days("2026-09-17", "2026-09-18", "2026-09-19"))
        self.run_js("""
            assert.equal($('smokeStreak').textContent, '0');
            assert.equal($('smokeSub').textContent, '从今天开始，点一下记一天');
            assert.equal($('deckSmokeMeta').textContent, '');
            CAL.now = () => new Date(2026, 8, 16, 9); renderDeck();            // 周三：本周后四天还没到
            assert.equal(($('smokeMap').innerHTML.match(/is-future/g) || []).length, 4);
        """)

    def test_tap_marks_today_optimistically_and_undo_reverts(self):
        reply = {"ok": True, "deck": dict(self.DECK, smoke={"days": ["2026-09-19", "2026-09-20"]})}
        self.run_js("""
            const pending = toggleSmokeDay(todayNum());
            assert.equal($('smokeStreak').textContent, '2');                   // 不等服务器：先改好
            assert.ok($('smokeMap').innerHTML.includes('is-today is-pop'));
            assert.equal(SMOKE.busy, true);
            await pending;
            assert.deepEqual(__SENT, [['/api/deck/smoke', { date: '2026-09-20', done: true }]]);
            assert.equal($('smokeCheckText').textContent, '今天已打卡');
            assert.equal($('deckSmokeMeta').textContent, '今天已打卡');
            assert.ok($('deckTabs').innerHTML.includes('>2 天<'));
            assert.equal(await setSmokeDay(todayNum() + 1, true), false);       // 未来的日子：不发请求
            assert.equal(__SENT.length, 1);
        """, configs=self.days("2026-09-19"), extra={"/api/deck/smoke": reply}, prelude=self.RECORD)

    def test_failed_write_rolls_back(self):
        self.run_js("""
            const ok = await setSmokeDay(dayNum(2026, 9, 18), true);
            assert.equal(ok, false);
            assert.deepEqual(STATE.deck.smoke.days, ['2026-09-19']);
            assert.equal($('smokeStreak').textContent, '1');
            assert.equal(SMOKE.busy, false);
        """, configs=self.days("2026-09-19"), extra={"/api/deck/smoke": {"ok": False, "error": "磁盘满了"}})

    def test_script_guards(self):
        section = deck_section(_inline_script())
        self.assertIn("deckApi('/api/deck/smoke', 'PUT', { date: dayKey(n), done })", section)
        self.assertIn("if (SMOKE.busy || n > todayNum() || deckLocked()) return false;", section)
        self.assertIn("toastUndo(`已撤回${when}的打卡`", section)


if __name__ == "__main__":
    unittest.main()
