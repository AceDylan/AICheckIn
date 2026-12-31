# -*- coding: utf-8 -*-
"""收藏库扩展（static/library.js）：和页面、样式、Service Worker 对得上号，
以及把它和真实页面脚本一起放进 node 里跑：排序、归类规则、搜索直达、体检、阅读正文的转义、锁定时什么都不露。

页面在没有它时照常启动，由 test_script_boot 守着（那里不加载这个文件）。逐个功能的完整走查（点按钮、存数据、撤销）在 tests/browser/verify_library.py，要真实浏览器。"""
import json
import re
import subprocess
import unittest
from pathlib import Path

from tests._support import StoreIsolationMixin, app_module  # noqa: F401  须早于 app 导入
from tests.test_script_boot import NODE, RESPONSES, STUB, _inline_script

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static" / "library.js").read_text(encoding="utf-8")
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "app-v3.css").read_text(encoding="utf-8")


def library(**more):
    data = {"locked": False, "later": [], "texts": [], "extras": {}, "keywords": [], "keywords_default": True, "rules": [],
            "feeds": [], "watch": {}, "trash_count": 0, "background": True, "error": ""}
    data.update(more)
    return data


def link(lid, name, url, **more):
    return dict({"id": lid, "name": name, "url": url, "desc": "", "icon": "", "tags": [], "pinned": False}, **more)


@unittest.skipIf(NODE is None, "未安装 node")
class LibraryScriptTest(unittest.TestCase):
    """STATE 用假数据顶上；跑的是页面真正加载的那两份脚本。"""

    def run_js(self, body, groups=(), lib=None, locked=False):
        configs = json.loads(json.dumps(RESPONSES["/api/configs"]))
        configs["link_groups"] = [{"id": gid, "name": name, "icon": "code", "color": "sky", "links": links} for gid, name, links in groups]
        configs["library"] = {"locked": True} if locked else (library() if lib is None else lib)
        configs["admin_unlocked"] = not locked
        responses = dict(RESPONSES, **{"/api/configs": configs})
        code = "\n".join([
            Path(STUB).read_text(encoding="utf-8"), "globalThis.__RESPONSES = %s;" % json.dumps(responses, ensure_ascii=False),
            JS, _inline_script(),
            "setTimeout(() => { const out = (() => { %s })(); console.log('\\n@@' + JSON.stringify({ out, calls: __CALLS })); process.exit(0); }, 60);" % body])
        proc = subprocess.run([NODE], input=code, text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        got = json.loads(proc.stdout.rsplit("\n@@", 1)[1])
        self.assertEqual(got["calls"]["errors"] + got["calls"]["rejections"], [])
        return got["out"]

    def test_page_boots_with_the_library_script(self):
        self.assertTrue(self.run_js("return HubLib.ready();", [("a", "甲", [])]))

    def test_group_sort_orders(self):
        links = [link("1", "文档 10", "https://b.example/1", created_at="2026-01-01 00:00:00"), link("2", "文档 9", "https://a.example/x", created_at="2026-03-01 00:00:00"),
                 link("3", "Alpha", "https://b.example/2"), link("4", "钉住的", "https://z.example/", pinned=True)]
        out = self.run_js("const l = STATE.link_groups[0].links; return ['name', 'recent', 'site'].map(by => HubLib.sortedOrder(l, by).join(''));", [("a", "甲", links)])
        self.assertTrue(all(o.startswith("4") for o in out), out)         # 置顶的始终在最前
        self.assertLess(out[0].index("2"), out[0].index("1"))              # 数字按大小：9 在 10 前
        self.assertEqual(out[1], "4213")                                   # 新的在前，没记时间的垫底
        self.assertEqual(out[2], "4132")                                   # 同一个网站挨着，网站之间保持原来的先后

    def test_filing_rules(self):
        rules = [{"match": "github.com", "group": "a", "tags": ["代码"]}, {"match": "github.com/anthropics", "group": "b", "tags": []}, {"match": "nas.lan:5000", "group": "a", "tags": []}]
        urls = ["https://github.com/x", "https://www.github.com/", "https://gist.github.com/1", "https://github.com/anthropics", "https://github.com/anthropics/sdk",
                "https://github.com/anthropics-fake/x", "https://notgithub.com/", "https://github.com.evil.example/", "http://nas.lan:5000/a", "http://nas.lan/a", "不是网址"]
        out = self.run_js("return %s.map(u => (HubLib.matchRule(u) || {}).match || '');" % json.dumps(urls), [("a", "甲", []), ("b", "乙", [])], library(rules=rules))
        self.assertEqual(out, ["github.com", "github.com", "github.com", "github.com/anthropics", "github.com/anthropics",
                               "github.com", "", "", "nas.lan:5000", "", ""])

    def test_search_shortcuts_need_a_space_and_words(self):
        keywords = [{"key": "gh", "name": "GitHub", "url": "https://github.com/search?q=%s"}, {"key": "x", "name": "坏的", "url": "javascript:%s"}]
        out = self.run_js("return ['gh foo bar', 'GH  foo', 'gh', 'gh ', 'ghost story', 'x 1'].map(q => { const r = HubLib.keywordRow(q); return r && r.query; });", [("a", "甲", [])], library(keywords=keywords))
        self.assertEqual(out, ["foo bar", "foo", None, None, None, None])

    def test_reader_text_is_always_escaped(self):
        blocks = [{"t": "h2", "x": "<img src=x onerror=alert(1)>"}, {"t": "li", "x": "一"}, {"t": "li", "x": "二\n行"}, {"t": "p", "x": "a & b"}, {"t": "pre", "x": "x < 1\n  y"}, {"t": "script", "x": "<b>"}, {"t": "p", "x": ""}, None]
        out = self.run_js("return HubLib.blocksHtml(%s);" % json.dumps(blocks))
        self.assertEqual(out, "<h2>&lt;img src=x onerror=alert(1)&gt;</h2><ul><li>一</li><li>二<br>行</li></ul><p>a &amp; b</p><pre>x &lt; 1\n  y</pre><p>&lt;b&gt;</p>")

    def test_checkup_keeps_pages_of_a_single_page_app_apart(self):
        links = [link("a", "路由甲", "https://app.example/#/one"), link("b", "路由乙", "https://app.example/#/two"),
                 link("c", "段落", "https://doc.example/x#part-1"), link("d", "整页", "https://doc.example/x")]
        self.assertEqual(self.run_js("return HubLib.checkup().dups.map(r => r.map(x => x.l.id));", [("a", "甲", links)]), [["c", "d"]])

    def test_checkup_groups_duplicates_and_moves(self):
        links = [link("1", "a", "https://a.example/x"), link("2", "a2", "http://www.a.example/x/?utm_source=q"), link("3", "gone", "https://g.example/", check={"status": "missing"}),
                 link("4", "moved", "https://old.example/", check={"status": "ok", "to": "https://new.example/"}), link("5", "ignored", "https://i.example/", check={"status": "missing"}, skip_check=True)]
        out = self.run_js("const c = HubLib.checkup(); const ids = r => r.map(x => x.l.id); return [c.total, ids(c.dead), ids(c.moved), c.dups.map(ids)];", [("a", "甲", links)])
        self.assertEqual(out, [4, ["3"], ["4"], [["1", "2"]]])

    def test_notes_titles_and_watch_marks_are_escaped(self):
        lib = library(extras={"1": {"note": "<b>x</b>", "alt_url": "javascript:alert(1)"}}, watch={"1": {"state": "down", "code": 500, "since": "", "at": "", "ms": None}})
        note, menu, mark = self.run_js("const l = STATE.link_groups[0].links[0]; return [HubLib.cardNote(l), HubLib.linkMenu(l), HubLib.tileMark(l)];", [("a", "甲", [link("1", "x", "https://x.example/")])], lib)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", note)
        self.assertNotIn("<b>x", note)
        self.assertNotIn("打开备用地址", menu)          # 不是 http(s) 的备用地址不给按钮
        self.assertIn("停止在线监测", menu)
        self.assertIn("掉线", mark)

    def test_nothing_shows_while_locked(self):
        out = self.run_js("const l = { id: '1', url: 'https://x.example/', name: 'x' }; return [HubLib.ready(), HubLib.linkMenu(l), HubLib.cardNote(l), HubLib.noticeHtml(), HubLib.omniItems().length, HubLib.commands().length, HubLib.keywordRow('gh x'), HubLib.deckSummary('later')];", locked=True)
        self.assertEqual(out, [False, "", "", "", 0, 0, None, ""])


class LibraryWiringTest(StoreIsolationMixin, unittest.TestCase):
    def test_loaded_before_the_page_script_and_part_of_the_shell(self):
        tag = HTML.index('src="/static/library.js')
        self.assertLess(HTML.index('src="/static/halo-motion.js'), tag)
        self.assertLess(tag, HTML.rindex("<script>"))
        worker = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn("'/static/library.js'", worker)
        self.assertIn("library.js", app_module.SHELL_FILES)               # 只改这个文件，开着的页面也会发现有新版

    def test_every_node_it_reaches_for_is_in_the_page(self):
        ids = set(re.findall(r"\$\('([\w-]+)'\)", JS)) - {"pickTags", "pickMove", "bmFile"}      # 这三个是它自己画的
        self.assertGreater(len(ids), 40)
        self.assertEqual(sorted(i for i in ids if 'id="%s"' % i not in HTML), [])

    def test_inline_handlers_are_exported(self):
        exported = set(re.findall(r"\w+", JS[JS.rindex("return {"):]))
        used = set(re.findall(r'onclick="HubLib\.(\w+)', JS)) | set(re.findall(r"HubLib\??\.(\w+)", _inline_script()))
        self.assertGreater(len(used), 20)
        self.assertEqual(sorted(used - exported), [])

    def test_every_class_it_draws_has_a_style(self):
        names = set()
        for value in re.findall(r'class="([^"]*)"', JS):
            names |= set(re.findall(r"(?<![\w-])[a-z][\w-]*[a-z0-9](?![\w-])", re.sub(r"\$\{[^}]*\}", " ", value)))
        self.assertGreater(len(names), 50)
        self.assertEqual(sorted(n for n in names if "." + n not in CSS), [])

    def test_no_web_storage_and_no_third_party_requests(self):
        self.assertNotRegex(JS, r"localStorage|sessionStorage|sendBeacon|XMLHttpRequest")
        # 唯一写死的外部地址是「看网页存档」的链接，点了才在新标签页打开。
        self.assertEqual(set(re.findall(r"https?://[\w.-]+\.\w+", JS)), {"https://web.archive.org"})
        for call in re.findall(r"fetch\(\s*['\"`]([^'\"`]*)", JS):
            self.assertTrue(call.startswith("/api/"), call)

    def test_touch_and_small_screen_rules_exist(self):
        section = CSS[CSS.index("收藏库扩展（外壳 v126"):CSS.index("Starcore Light v4：逐页收口")]
        self.assertIn("@media (max-width: 760px), (pointer: coarse)", section)      # 折叠屏展开后是桌面版面，但还是手指在点
        self.assertRegex(section, r"\.pick-bar \{ bottom: calc\(86px \+ env\(safe-area-inset-bottom\)\)")   # 浮在手机底栏上面
        self.assertIn("prefers-reduced-motion", section)
        self.assertNotRegex(re.sub(r"/\*.*?\*/", "", section, flags=re.S), r"color:\s*#")    # 颜色只用令牌：深浅两套自己跟上

    def test_manifest_shortcuts(self):
        manifest = json.loads((ROOT / "static" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual({s["url"] for s in manifest["shortcuts"]}, {"/#bookmarks", "/#links/@later", "/?do=add", "/#checkin"})


if __name__ == "__main__":
    unittest.main()
