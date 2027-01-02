"""Starcore Light v2 的设计令牌、脚本行为和 Flask 兼容性快照。"""
import hashlib
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tests.test_script_boot import NODE
from tests.test_ui_polish import contrast
from tests.test_ux_0926 import run_page

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static/app-v3.css").read_text(encoding="utf-8")
MOTION = (ROOT / "static/halo-motion.js").read_text(encoding="utf-8")


def strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def selector_list(group):
    # :is(...) 等函数里的逗号不分隔顶层选择器。
    start = depth = 0
    for i, char in enumerate(group):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and not depth:
            yield group[start:i].strip()
            start = i + 1
    yield group[start:].strip()


class StarcoreStyleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        block = re.search(r'html\[data-theme="light"\]\s*\{([^}]*)\}', strip_comments(CSS))[1]
        cls.tokens = {k: v.strip().lower() for k, v in re.findall(r"--([\w-]+)\s*:\s*([^;]+)", block)}

    def test_s1_light_tokens(self):
        expected = {
            "bg": "#f5f6f9", "surface": "#ffffff", "text": "#131d33", "muted": "#525e76",
            "border": "#dfe4ed", "accent": "#1f3f8f", "focus": "#1f3f8f", "gold": "#b8924f",
            "radius-card": "16px", "radius-control": "10px",
        }
        expected.update({f"space-{n}": f"{4*n}px" for n in (1, 2, 3, 4, 6, 8)})
        self.assertEqual({k: self.tokens.get("sc-" + k) for k in expected}, expected)

    def test_s2_legacy_tokens(self):
        mapping = {"bg": "bg", "surface": "surface", "text": "text", "text-3": "muted",
                   "border": "border", "primary": "accent", "accent": "accent"}
        legacy = {name: self.tokens.get(name, "") for name in mapping}
        for name, value in legacy.items():
            self.assertRegex(value, r"^#[a-f0-9]{6}$", name)
        self.assertEqual(legacy, {k: self.tokens.get("sc-" + v) for k, v in mapping.items()})
        self.assertEqual(self.tokens.get("primary-ink"), "#ffffff")

    def test_s3_contrast(self):
        for name in ("sc-text", "sc-muted", "sc-bg", "sc-surface", "sc-accent", "sc-focus"):
            self.assertRegex(self.tokens.get(name, ""), r"^#[a-f0-9]{6}$", name)
        for fg in ("sc-text", "sc-muted"):
            for bg in ("sc-bg", "sc-surface"):
                self.assertGreaterEqual(contrast(self.tokens[fg], self.tokens[bg]), 4.5, (fg, bg))
        self.assertGreaterEqual(contrast("#ffffff", self.tokens["sc-accent"]), 4.5)
        self.assertGreaterEqual(contrast(self.tokens["sc-focus"], self.tokens["sc-surface"]), 3)

    def test_s4_retire_old_blue_and_arcs(self):
        # 退役的离子蓝，和 v1 的靛紫色阶（4338ca / 6366f1 / 818cf8 / a5b4fc）。
        old = (r"#(?:2f5be0|305ae1|4338ca|3730a3|6366f1|818cf8|a5b4fc)\b|\b47\s+91\s+224\b|\b53\s*,\s*96\s*,\s*231\b"
               r"|\b67[\s,]+56[\s,]+202\b|\b99[\s,]+102[\s,]+241\b|\b129[\s,]+140[\s,]+248\b")
        for source in (CSS, MOTION):
            self.assertEqual(re.findall(old, strip_comments(source), re.I), [])
        # 浅色画表盘（drawDial）：不放电弧、不撒随机粒子。
        self.assertIn("if (light) drawDial(now, energy, CORE_DAY); else drawReactor(now, energy, CORE_NIGHT);", MOTION)
        dial = MOTION[MOTION.index("const drawDial"):MOTION.index("const drawStars")]
        self.assertNotIn("Math.random", dial)

    def test_s4_dial_geometry_matches_css(self):
        # 刻度环（r 172–187 / 200）要落在画布画的表座里：盘面 1 倍、表座 1.24 倍盘半径。
        dial = float(re.search(r"const DIAL_R = ([\d.]+);", MOTION)[1])
        width = float(re.search(r"\.hub-reactor \{ width: calc\(var\(--clock-size\) \* ([\d.]+)\); \}", CSS)[1])
        inner, outer = (width / 400 * r / dial for r in (172, 187))
        self.assertGreater(inner, 1.05)
        self.assertLess(outer, 1.24)

    def test_s4_dial_base_scrolls_with_the_clock(self):
        # 底座画在首页里自己的画布上，不画在固定的星场画布上：固定画布靠脚本追滚动，底座会和盘面错开。
        core = MOTION[MOTION.index("const drawReactor"):MOTION.index("const drawStars")]
        self.assertIn("cctx.", core)
        self.assertNotRegex(core, r"\bsctx\b")
        # 和时钟同一条起始线、同一套推镜和搜索镜头，少一样就会错位。
        self.assertRegex(CSS, r"\.hub-core \{\s*display: block; position: absolute; [^}]*margin-top: var\(--home-drop, 0px\)")
        self.assertRegex(CSS, r":is\(\.home-hero, \.hub-core\) \{\s*animation: sf-dolly")
        self.assertIn(".home-body, .home-hero, .hub-core { transition: transform", CSS)
        self.assertIn(".cine-search .home-hero { transform: scale(.98); opacity: .7; }\n.cine-search .hub-core { transform: scale(.98); }", CSS)
        # 盘面由 CSS 画，底座的门槛要和它一致，否则矮窗口里只剩半个白圆。
        gate = re.search(r"const dialRoom = window\.matchMedia\('([^']+)'\)", MOTION)[1]
        self.assertIn("@media " + gate + " {\n  html.hub-scifi.wall-day", CSS)

    def test_s4_dial_face_carries_the_white_text(self):
        # 白字只在盘面真的画出来时才用：两者在同一个媒体条件里，且盘面不盖住画布画的秒针轨（盘半径 1.035 倍）。
        marker = CSS.index("Starcore Light v3：蓝宝石表盘")
        start = CSS.index("@media", marker)
        block = CSS[start:CSS.index("\n}\n", start)]
        self.assertIn("(prefers-contrast: no-preference)", block)
        self.assertIn(".hub-reactor::before", block)
        self.assertIn(".hero-clock { background-image: linear-gradient(180deg, #FFFFFF", block)
        face = float(re.search(r"width: calc\(var\(--clock-size\) \* ([\d.]+)\)", block)[1])
        self.assertLessEqual(face, 2 * float(re.search(r"const DIAL_R = ([\d.]+);", MOTION)[1]))
        for ink in ("#D5DFF3", "#C3D0EA", "#F3E3C3"):
            self.assertIn(ink, block)
            self.assertGreaterEqual(contrast(ink, "#2B51A6"), 4.5, ink)   # 盘面最亮处

    def test_s4_sapphire_page_header(self):
        # 二级页的蓝宝石页头只属于白昼壁纸；白字落在渐变加高光后的最亮处仍要看得清。
        start = CSS.index("Starcore Light v4：逐页收口")
        block = strip_comments("/*" + CSS[start:CSS.index("数字城市：首页卡片", start)])
        for selector in re.findall(r"[^{}]*\.view-header[^{}]*(?=\{)", block):
            for part in selector_list(selector.split("@media (max-width: 1100px)")[-1].strip()):
                self.assertTrue(part.startswith('html.hub-scifi.wall-day[data-theme="light"]:not(.wall-on) '), part)
        self.assertNotIn("animation", block)
        self.assertNotIn("backdrop-filter", block)
        for ink in ("#FFFFFF", "#D5DFF3", "#F3E3C3"):
            # 左端起点 #24489F（高光够不到）；高光中心在 88%，按比那里更浅的 #1F3F8F 叠 .3 的 #7F9CD8 算。
            for face in ("#24489F", "#3C5BA5"):
                self.assertGreaterEqual(contrast(ink, face), 4.5, (ink, face))

    def test_s5_dark_palettes_unchanged(self):
        # a63f951 的三个完整块，摘要同时守住未列出的声明。
        for source, start, declarations, digest in (
            (CSS, ":root, html.wall-on .modal-mask", ("--surface: #15171d", "--accent: #7da6ff"),
             "2119472a306639682ba38360a59ed9ace1b1905b50c304b54ffffb3d4562251c"),
            (CSS, "html.wall-on .app-shell {", ("--surface: rgba(13, 15, 20, .62)", "--accent: #a2c2ff"),
             "ff105a55e4fb1c3e5a9821c99b216ade1bd5657a5b97d50a27204593669a1c1b"),
            (MOTION, "const CORE_NIGHT = {", ("blend: 'lighter'", "arc: '#e6f9ff'"),
             "2c842c416820dcb9af537f5a6604f7587e8f65dd7c7257fbed55a706b0256ff4"),
        ):
            with self.subTest(start=start):
                pos = source.index(start)
                block = source[pos:source.index("}", pos) + 1]
                for decl in declarations:
                    self.assertIn(decl, block)
                self.assertEqual(hashlib.sha256(block.encode()).hexdigest(), digest)

    def starcore_section(self):
        marker = re.search(r"/\*[^*]*Starcore Light v1（[^*]*\*/", CSS)
        self.assertIsNotNone(marker, "缺少 Starcore Light v1（外壳 v108）段")
        return strip_comments(CSS[marker.end():])

    def test_s6_every_selector_using_tokens_excludes_dark_wallpaper(self):
        consumers = []
        for group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", self.starcore_section()):
            if re.search(r"var\(\s*--sc-", body):
                consumers.extend(selector_list(group))
        self.assertTrue(consumers, "新段没有使用 Starcore 令牌")
        self.assertEqual([s for s in consumers if ":not(.wall-on)" not in s and "html.wall-day" not in s], [])

    def test_s7_stop_reactor_on_touch_small_or_reduced_motion(self):
        css = re.sub(r"\s+", "", self.starcore_section())
        media = "@media(prefers-reduced-motion:reduce),(max-width:767px),(hover:none)and(pointer:coarse)"
        block = re.search(re.escape(media) + r"\{((?:[^{}]|\{[^{}]*\})*)\}", css)
        self.assertIsNotNone(block, "缺少触屏、小屏与减少动态效果的媒体规则")
        stopped = ",".join(group for group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", block[1])
                           if re.search(r"animation(?:-name)?:none\b", body))
        if ".hub-reactor*" not in stopped:
            for layer in ("ticks", "dash", "arcs", "orbit", "sweep", "hud"):
                self.assertIn(".hub-reactor__" + layer, stopped)

    def test_s11_browser_chrome_and_shell(self):
        meta = re.search(r'<meta name="theme-color"[^>]*prefers-color-scheme:\s*light[^>]*>', HTML)[0]
        self.assertIn('content="#f5f6f9"', meta.lower())
        theme = re.search(r"const THEME_BG\s*=\s*\{([^}]*)\}", HTML)[1]
        self.assertRegex(theme.lower(), r"light:\s*['\"]#f5f6f9['\"]")
        sw = (ROOT / "static/sw.js").read_text(encoding="utf-8")
        self.assertGreaterEqual(int(re.search(r"""CACHE_VERSION\s*=\s*['"]bh-shell-v(\d+)""", sw)[1]), 108)


@unittest.skipIf(NODE is None, "未安装 node")
class StarcoreScriptTest(unittest.TestCase):
    def check_page(self, assertions):
        proc = run_page(assertions)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ok", proc.stdout)

    def test_s8_status_icons_and_escaped_labels(self):
        self.check_page(r"""
            const hiddenSvg = /<svg\b[^>]*aria-hidden="true"/;
            for (const color of ['green', 'cyan', 'red', 'gray', 'unknown'])
                assert.match(statusIcon(color), hiddenSvg, color);
            const account = STATE.configs[0];
            const labels = (html, expected) => {
                const tags = [...html.matchAll(/<span class="(?:badge|pill)\b[^"]*">([\s\S]*?)<\/span>/g)];
                assert.equal(tags.length, expected.length);
                for (const [, body] of tags) assert.match(body, hiddenSvg);
                assert.deepEqual(tags.map(m => m[1].replace(/<[^>]*>/g, '').trim()), expected);
            };
            for (const [text, escaped] of [['成功', '成功'], ['<b>伪造</b>', '&lt;b&gt;伪造&lt;/b&gt;']]) {
                const result = {status_label: text, color: 'green', name: account.name};
                RESULTS[0] = result;
                labels(enabledCardHtml(account, 0), [escaped]);
                labels(enabledRowHtml(account, 0), [escaped]);
                labels(histResultHtml(result), [escaped]);
                labels(histItemHtml({time:'12:00', summary:{signed:1, skipped:2, failed:3}, results:[result]}),
                       ['成功 1', '跳过 2', '失败 3', escaped]);
            }
            labels(histItemHtml({time:'12:00', error:'异常'}), ['错误']);
        """)

    def test_s9_history_first_load_empty_and_locked(self):
        tag = re.search(r'<div [^>]*id="histEmpty"[^>]*>', HTML)[0]
        self.assertIn('class="empty-state"', tag)
        self.assertRegex(tag, r"display:\s*none")
        self.check_page("""
            const empty = $('histEmpty'), list = $('histList');
            let respond, requests = 0;
            globalThis.fetch = url => {
                requests++;
                assert.equal(url, '/api/history');
                if (requests > 1) throw new Error('未解锁不应取数');
                return new Promise(resolve => { respond = resolve; });
            };
            const pending = loadHistory();
            assert.ok(empty.style.display === 'none' || !empty.innerHTML.includes('还没有运行记录'));
            respond({ok:true, json:async () => ({ok:true, history:[]})});
            await pending;
            assert.equal(list.innerHTML, '');
            assert.notEqual(empty.style.display, 'none');
            assert.match(empty.innerHTML, /<h3>还没有运行记录<\\/h3>/);
            assert.ok(empty.innerHTML.includes(HIST_EMPTY_TEXT));
            assert.match(empty.innerHTML, /运行全部签到/);
            assert.match(empty.innerHTML, /前往签到概览/);
            assert.match(empty.innerHTML, /checkin\\/overview/);
            STATE.admin_required = true;
            STATE.admin_unlocked = false;
            list.innerHTML = '旧的管理数据';
            await loadHistory();
            assert.equal(requests, 1);
            assert.equal(list.innerHTML, '');
            assert.notEqual(empty.style.display, 'none');
            assert.match(empty.innerHTML, /<h3>[^<]+<\\/h3>/);
            assert.match(empty.innerHTML, /<p>[^<]+<\\/p>/);
            assert.match(empty.innerHTML, /去解锁/);
            assert.match(empty.innerHTML, /settings/);
        """)

    def test_s9_history_errors_retry_and_keep_previous_results(self):
        self.check_page("""
            const empty = $('histEmpty'), list = $('histList');
            const error = async status => {
                if (!status) throw new Error('网络已断开');
                return {ok:false, status, json:async () => ({ok:false, error:'<b>稍后重试</b>'})};
            };
            for (const status of [403, 429, 0]) {
                empty.innerHTML = '';
                empty.style.display = 'none';
                globalThis.fetch = () => error(status);
                await loadHistory();
                assert.notEqual(empty.style.display, 'none');
                assert.match(empty.innerHTML, /<h3>运行记录加载失败<\\/h3>/);
                assert.doesNotMatch(empty.innerHTML, /还没有运行记录/);
                assert.match(empty.innerHTML, /loadHistory\\(\\)/);
                assert.match(empty.innerHTML, />重试<\\/button>/);
                if (status) assert.match(empty.innerHTML, /&lt;b&gt;稍后重试&lt;\\/b&gt;/);
            }
            globalThis.fetch = async () => ({ok:true, json:async () => ({ok:true, history:[{time:'12:34'}]})});
            await loadHistory();
            assert.equal(empty.style.display, 'none');
            assert.match(list.innerHTML, /12:34/);
            globalThis.fetch = () => error(429);
            await loadHistory();
            assert.equal(empty.style.display, 'none');
            assert.match(list.innerHTML, /12:34/);
        """)

    def test_s10_first_use(self):
        self.check_page("""
            Object.assign(STATE, {bookmarks:[], link_groups:[], admin_required:true, admin_unlocked:true});
            const actions = () => homeEmptyOpts(0).actions.map(a => a.label);
            assert.deepEqual(actions(), ['＋ 新建第一个分组', '导入 JSON / 备份']);
            STATE.link_groups = [{id:'first', name:'常用', links:[]}];
            assert.deepEqual(actions(), ['＋ 添加第一个网址', '导入 JSON / 备份']);
            STATE.admin_unlocked = false;
            assert.deepEqual(actions(), ['去解锁']);
        """)


class FlaskContractTest(StoreIsolationMixin, unittest.TestCase):
    def test_s12_routes(self):
        # a63f951 公开的方法和路径。Flask 自动提供 OPTIONS，GET 同时支持 HEAD。
        routes = {
            "GET": """
                /
                /api/backups
                /api/bookmarks/<int:idx>/secret
                /api/checkin/jobs
                /api/checkin/single/<job_id>
                /api/configs
                /api/configs/<int:idx>/secret
                /api/configs/export
                /api/deck
                /api/deck/quotas
                /api/deck/weather
                /api/deck/weather/places
                /api/diagnostics
                /api/favicon
                /api/health
                /api/history
                /api/link_icon/<gid>/<lid>
                /api/link_title
                /api/route-status
                /api/smoke/status
                /api/todos
                /api/vault/search
                /api/wallpaper
                /gateway/open
                /monitor/open
                /static/<path:filename>
                /sw.js
                /vault/open
            """,
            "POST": """
                /api/auth
                /api/bookmarks
                /api/bookmarks/<int:idx>/fields/<field_id>/refresh
                /api/bookmarks/<int:idx>/fields/<field_id>/snooze
                /api/bookmarks/<int:idx>/refresh_balance
                /api/bookmarks/field_preview
                /api/bookmarks/from_config/<int:idx>
                /api/bookmarks/reorder
                /api/chat/ticket
                /api/checkin
                /api/checkin/<int:idx>
                /api/checkin/jobs
                /api/city/collect
                /api/city/refresh
                /api/configs
                /api/configs/import
                /api/configs/restore
                /api/deck/days
                /api/holidays/apply
                /api/holidays/check
                /api/link_groups
                /api/link_groups/<gid>/check
                /api/link_groups/<gid>/links
                /api/link_groups/<gid>/links/reorder
                /api/link_groups/reorder
                /api/logout
                /api/route-status
                /api/test
                /api/test/<int:idx>
                /api/todos
                /api/todos/<tid>/move
                /api/todos/clear_done
                /api/todos/reorder
                /api/vault/capture
            """,
            "PUT": """
                /api/bookmarks/<int:idx>
                /api/bookmarks/<int:idx>/home
                /api/configs/<int:idx>
                /api/configs/<int:idx>/manual-done
                /api/deck/clocks
                /api/deck/days/<did>
                /api/deck/memo
                /api/deck/prefs
                /api/deck/smoke
                /api/deck/smoke/config
                /api/deck/weather
                /api/library/home
                /api/link_groups/<gid>
                /api/link_groups/<gid>/links/<lid>
                /api/settings
                /api/smoke/checkin
                /api/todos/<tid>
                /api/wallpaper
            """,
            "DELETE": """
                /api/bookmarks/<int:idx>
                /api/configs/<int:idx>
                /api/deck/days/<did>
                /api/deck/weather
                /api/link_groups/<gid>
                /api/link_groups/<gid>/links/<lid>
                /api/todos/<tid>
                /api/wallpaper
            """,
        }
        # 收藏库扩展（hub_library.py）加的。
        for method, paths in {
            "GET": """/api/pages/search /api/pages/<pid> /api/trash /api/library/bookmarks.html /api/library/check /api/watch /api/feeds""",
            "POST": """/api/later /api/later/clear /api/pages/<pid> /api/trash/restore /api/trash/purge /api/links/batch /api/tags/rename
                       /api/library/bookmarks /api/library/check /api/watch /api/feeds""",
            "PUT": """/api/later/<iid> /api/links/<lid>/extra /api/links/<lid>/watch /api/library/keywords /api/library/rules /api/feeds""",
            "DELETE": """/api/later/<iid> /api/pages/<pid> /api/library/check /api/feeds/<fid>""",
        }.items():
            routes[method] += "\n" + paths
        routes["PUT"] += "\n/api/deck/smoke/craving /api/deck/smoke/claim"      # 戒烟星球（外壳 v127）
        routes["PUT"] += "\n/api/deck/smoke/last /api/deck/smoke/task /api/deck/smoke/open /api/deck/smoke/wear"      # 计时、小事、盒子、装扮（外壳 v128）
        expected = {(method, path) for method, paths in routes.items() for path in paths.split()}
        expected.update(("HEAD", path) for path in routes["GET"].split())
        expected.update(("OPTIONS", path) for paths in routes.values() for path in paths.split())
        actual = {(method, rule.rule) for rule in app_module.app.url_map.iter_rules() for method in rule.methods}
        self.assertEqual(actual, expected)

    def test_s12_configs_and_preferences(self):
        self.write_config({"configs": []})
        response = app_module.app.test_client().get("/api/configs")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.get_json()), set("""
            admin_required admin_unlocked bookmarks chat city city_yard configs configs_hidden deck deck_error deck_locked
            gateway_embed holidays library link_groups locked monitor_embed ok private proxy_configured proxy_url
            quotas_ready quotas_reason refresh route_card schedule scheduler_running todos todos_error todos_locked vault vault_embed wallpaper
        """.split()))
        self.assertCountEqual(app_module.SYNC_PREF_NAMES, """
            bh_theme bh_open bh_engine bh_wallpaper bh_wp_dim bh_home_nav bh_home_view bh_scifi bh_home_freq
            bh_home_fold bh_home_deck bh_home_deck_fold bh_ck_view bh_link_view bh_bm_view
        """.split())

    def test_s12_locked_history(self):
        with patch.object(app_module, "ADMIN_PASSWORD", "test-only"):
            response = app_module.app.test_client().get("/api/history")
        self.assertEqual(response.status_code, 403)
        data = response.get_json()
        self.assertEqual(set(data), {"ok", "error"})
        self.assertIs(data["ok"], False)
        self.assertIsInstance(data["error"], str)
        self.assertTrue(data["error"])
