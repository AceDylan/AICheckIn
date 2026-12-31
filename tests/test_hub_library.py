# -*- coding: utf-8 -*-
"""收藏库扩展的接口：稍后看、正文、回收站、批量、标签、书签文件、体检、监测、订阅，以及三条底线——
没解锁什么都不给、config.json 的结构一个键都不多（能退回旧版本）、新数据读坏了不拖垮页面。"""
import copy
import datetime
import json
import unittest
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
import hub_library as lib
from app import app

PARA = "这是一段用来凑数的正文，写得稍微长一点，标点也有，这样提取器才会把它当成文章的一部分。"
ARTICLE = ("<html><head><title>一篇文章</title><meta name=description content='讲了什么'></head><body><article><p>%s独角兽</p><p>%s</p></article></body></html>" % (PARA, PARA)).encode("utf-8")
RSS = b"""<rss version="2.0"><channel><title>Blog</title><link>https://b.example/</link>
<item><title>One</title><link>https://b.example/1</link><pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
RSS2 = RSS.replace(b"</channel>", b"<item><title>Two</title><link>https://b.example/2</link><pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate></item></channel>")

GROUPS = [
    {"id": "work", "name": "工作", "icon": "code", "color": "sky", "desc": "d", "links": [
        {"id": "l1", "name": "Docs", "url": "https://docs.example/guide", "tags": ["文档", "AI"], "created_at": "2026-01-01 00:00:00"},
        {"id": "l2", "name": "Repo", "url": "https://github.com/a/b", "tags": ["ai"]},
        {"id": "l3", "name": "Third", "url": "https://third.example", "desc": "第三"},
    ]},
    {"id": "fun", "name": "娱乐", "icon": "star", "color": "rose", "links": [
        {"id": "l4", "name": "Docs again", "url": "http://www.docs.example/guide/?utm_source=x", "tags": ["重复"], "desc": "多一句", "show_on_home": True},
    ]},
]


class LibraryCase(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super(LibraryCase, self).setUp()
        self.write_config({"configs": [], "bookmarks": [], "link_groups": copy.deepcopy(GROUPS)})
        self.client = app.test_client()
        self.web, self.asked = {}, []

        def fake(url, proxy, timeout, max_bytes, truncate=False):
            self.asked.append(url)
            got = self.web.get(url)
            if got is None:
                return None, "", "", 0
            data, ctype, final, status = got if isinstance(got, tuple) else (got, "text/html", url, 200)
            return data, ctype, final or url, status
        for target, name, value in ((app_module, "_favicon_http_get", fake), (lib, "_submit", lambda job, *a: job(*a)), (lib, "WATCH_CONFIRM", 0)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        lib._check.update(running=False, total=0, done=0, stop=False, summary={})

    def call(self, method, url, body=None, status=200):
        resp = self.client.open(url, method=method, json=body)
        self.assertEqual(resp.status_code, status, resp.get_data(as_text=True)[:300])
        return resp.get_json()

    def ids(self, gid):
        return [l["id"] for g in self.read_config()["link_groups"] if g["id"] == gid for l in g["links"]]


class LaterTest(LibraryCase):
    def test_add_captures_title_and_text(self):
        self.web["https://news.example/a"] = ARTICLE
        data = self.call("POST", "/api/later", {"url": "https://news.example/a?utm_source=tg"})
        item = data["library"]["later"][0]
        self.assertEqual((item["url"], item["title"], item["has_text"], item["read_at"]), ("https://news.example/a", "一篇文章", True, ""))
        page = self.call("GET", "/api/pages/" + item["id"])["page"]
        self.assertEqual([b["x"] for b in page["blocks"]], [PARA + "独角兽", PARA])
        # 正文能搜到，几个词都要在。
        hits = self.call("GET", "/api/pages/search?q=独角兽 正文")["hits"]
        self.assertEqual([(h["id"], h["title"]) for h in hits], [(item["id"], "一篇文章")])
        self.assertIn("独角兽", hits[0]["snippet"])
        self.assertEqual(self.call("GET", "/api/pages/search?q=独角兽 没有的词")["hits"], [])
        self.assertEqual(self.call("GET", "/api/pages/search?q=a")["hits"], [])

    def test_same_page_again_moves_to_top_and_becomes_unread(self):
        first = self.call("POST", "/api/later", {"url": "https://a.example/1", "title": "甲"})["id"]
        self.call("POST", "/api/later", {"url": "https://a.example/2", "title": "乙"})
        self.call("PUT", "/api/later/" + first, {"read": True})
        data = self.call("POST", "/api/later", {"url": "http://www.a.example/1/?utm_medium=x"})
        self.assertTrue(data["again"])
        self.assertEqual([(i["title"], bool(i["read_at"])) for i in data["library"]["later"]], [("甲", False), ("乙", False)])

    def test_title_and_description_when_there_is_no_article(self):
        self.web["https://app.example/"] = b"<title>App</title><meta name=description content='A tool'>"
        item = self.call("POST", "/api/later", {"url": "https://app.example/"})["library"]["later"][0]
        self.assertEqual((item["title"], item["desc"], item["has_text"]), ("App", "A tool", False))

    def test_keep_moves_the_saved_text_and_delete_drops_it(self):
        self.web["https://news.example/a"] = ARTICLE
        iid = self.call("POST", "/api/later", {"url": "https://news.example/a"})["id"]
        data = self.call("DELETE", "/api/later/%s?kept=l3" % iid)
        self.assertEqual((data["library"]["later"], data["library"]["texts"]), ([], ["l3"]))
        self.assertEqual(self.call("GET", "/api/pages/l3")["page"]["title"], "一篇文章")
        iid = self.call("POST", "/api/later", {"url": "https://news.example/a"})["id"]
        self.call("PUT", "/api/later/" + iid, {"read": True})
        self.assertEqual(self.call("POST", "/api/later/clear")["removed"], 1)
        self.call("GET", "/api/pages/" + iid, status=404)

    def test_bad_input(self):
        self.call("POST", "/api/later", {"url": "javascript:alert(1)"}, 400)
        self.call("PUT", "/api/later/nope", {"read": True}, 404)
        self.call("DELETE", "/api/later/nope", status=404)
        self.call("GET", "/api/pages/..%2Fconfig", status=404)

    def test_capture_reasons_and_no_detour_into_the_lan(self):
        cases = {"https://docs.example/guide": ((b"%PDF", "application/pdf", "", 200), "不是网页"),
                 "https://github.com/a/b": (None, "网络不通"),
                 "https://third.example": ((ARTICLE, "text/html", "http://192.168.1.1/admin", 200), "网络不通")}
        for lid, (url, (answer, reason)) in zip(("l1", "l2", "l3"), cases.items()):
            self.web[url] = answer
            self.assertIn(reason, self.call("POST", "/api/pages/" + lid, status=400)["error"])
        self.assertEqual(self.call("GET", "/api/configs")["library"]["texts"], [])
        # 自己收藏的内网地址是自建服务，照常能读。
        config = self.read_config()
        config["link_groups"][0]["links"][2]["url"] = "http://192.168.1.1/wiki"
        self.write_config(config)
        self.web["http://192.168.1.1/wiki"] = ARTICLE
        self.assertEqual(self.call("POST", "/api/pages/l3")["page"]["title"], "一篇文章")


class TrashTest(LibraryCase):
    def test_link_comes_back_to_its_place_with_its_note(self):
        self.call("PUT", "/api/links/l2/extra", {"note": "账号在密码库", "alt_url": "http://192.168.1.2:3000"})
        data = self.call("DELETE", "/api/link_groups/work/links/l2")
        self.assertEqual((self.ids("work"), data["library"]["trash_count"], len(data["trashed"])), (["l1", "l3"], 1, 1))
        view = self.call("GET", "/api/trash")
        self.assertEqual((view["days"], view["trash"][0]["links"][0]["name"], view["trash"][0]["group"]["name"]), (30, "Repo", "工作"))
        data = self.call("POST", "/api/trash/restore", {"ids": data["trashed"]})
        self.assertEqual(self.ids("work"), ["l1", "l2", "l3"])
        self.assertEqual((data["library"]["trash_count"], data["library"]["extras"]["l2"]["note"]), (0, "账号在密码库"))

    def test_whole_group_comes_back_as_it_was(self):
        before = self.call("GET", "/api/configs")["link_groups"]
        ids = self.call("DELETE", "/api/link_groups/work")["trashed"]
        self.assertEqual([g["id"] for g in self.read_config()["link_groups"]], ["fun"])
        data = self.call("POST", "/api/trash/restore", {"ids": ids})
        self.assertEqual(data["link_groups"], before)

    def test_link_whose_group_is_gone_rebuilds_the_group(self):
        ids = self.call("DELETE", "/api/link_groups/fun/links/l4")["trashed"]
        self.call("DELETE", "/api/link_groups/fun")
        data = self.call("POST", "/api/trash/restore", {"ids": ids})
        self.assertEqual([(g["name"], len(g["links"])) for g in data["link_groups"]], [("工作", 3), ("娱乐", 1)])

    def test_expires_after_thirty_days_and_purges(self):
        self.call("PUT", "/api/links/l1/extra", {"note": "x"})
        first = self.call("DELETE", "/api/link_groups/work/links/l1")["trashed"]
        old = (datetime.datetime.now() - datetime.timedelta(days=31)).strftime("%Y-%m-%d %H:%M:%S")
        raw = json.loads((self.data_dir / "library.json").read_text(encoding="utf-8"))
        raw["trash"][0]["at"] = old
        (self.data_dir / "library.json").write_text(json.dumps(raw), encoding="utf-8")
        data = self.call("DELETE", "/api/link_groups/work/links/l2")
        self.assertEqual((data["library"]["trash_count"], data["library"]["extras"]), (1, {}))
        self.call("POST", "/api/trash/restore", {"ids": first}, 404)
        self.call("POST", "/api/trash/purge", {}, 400)
        self.assertEqual(self.call("POST", "/api/trash/purge", {"all": True})["library"]["trash_count"], 0)

    def test_emptying_the_trash_spares_a_link_that_is_back_in_use(self):
        """删掉之后又从「配置恢复」整份找回来：回收站里还躺着同一个 id，清空时不能带走正在用的备注、正文和监测。"""
        self.web["https://docs.example/guide"] = ARTICLE
        self.call("PUT", "/api/links/l1/extra", {"note": "还在用"})
        self.call("POST", "/api/pages/l1")
        self.call("PUT", "/api/links/l1/watch", {"on": True})
        self.call("DELETE", "/api/link_groups/work/links/l1")
        self.write_config({"configs": [], "bookmarks": [], "link_groups": copy.deepcopy(GROUPS)})
        state = self.call("POST", "/api/trash/purge", {"all": True})["library"]
        self.assertEqual((state["trash_count"], state["extras"]["l1"]["note"], list(state["watch"])), (0, "还在用", ["l1"]))
        self.call("GET", "/api/pages/l1")

    def test_nothing_is_deleted_when_the_trash_cannot_be_written(self):
        (self.data_dir / "library.json").write_text("{broken", encoding="utf-8")
        for url in ("/api/link_groups/work/links/l1", "/api/link_groups/work"):
            self.assertIn("没有删除", self.call("DELETE", url, status=500)["error"])
        self.call("POST", "/api/links/batch", {"op": "delete", "items": [{"group": "work", "id": "l1"}]}, 500)
        self.assertEqual(self.ids("work"), ["l1", "l2", "l3"])

    def test_trash_is_taken_back_when_the_store_cannot_be_written(self):
        with patch.object(app_module, "write_store", side_effect=RuntimeError("磁盘满了")):
            self.call("DELETE", "/api/link_groups/work/links/l1", status=500)
            self.call("POST", "/api/links/batch", {"op": "delete", "items": [{"group": "work", "id": "l1"}]}, 500)
        self.assertEqual(self.call("GET", "/api/trash")["trash"], [])


class BatchTest(LibraryCase):
    def pick(self, *ids):
        where = {l["id"]: g["id"] for g in self.read_config()["link_groups"] for l in g["links"]}
        return [{"group": where[i], "id": i} for i in ids]

    def link(self, lid):
        return next(l for g in self.read_config()["link_groups"] for l in g["links"] if l["id"] == lid)

    def test_move_tag_home(self):
        data = self.call("POST", "/api/links/batch", {"op": "move", "to": "fun", "items": self.pick("l1", "l3", "l4")})
        self.assertEqual((self.ids("work"), self.ids("fun"), data["moved"]), (["l2"], ["l4", "l1", "l3"], 2))
        self.call("POST", "/api/links/batch", {"op": "tag", "add": ["常看", "ai"], "remove": ["文档"], "items": self.pick("l1", "l2")})
        self.assertEqual((self.link("l1")["tags"], self.link("l2")["tags"]), (["AI", "常看"], ["ai", "常看"]))
        self.call("POST", "/api/links/batch", {"op": "home", "on": True, "items": self.pick("l1")})
        self.assertTrue(self.link("l1")["show_on_home"])

    def test_delete_then_restore_keeps_the_order(self):
        ids = self.call("POST", "/api/links/batch", {"op": "delete", "items": self.pick("l3", "l1", "l4")})["trashed"]
        self.assertEqual((self.ids("work"), self.ids("fun"), len(ids)), (["l2"], [], 3))
        self.call("POST", "/api/trash/restore", {"ids": ids})
        self.assertEqual((self.ids("work"), self.ids("fun")), (["l1", "l2", "l3"], ["l4"]))

    def test_merge_keeps_everything_worth_keeping(self):
        self.call("PUT", "/api/links/l4/extra", {"note": "旧备注"})
        data = self.call("POST", "/api/links/batch", {"op": "merge", "keep": self.pick("l1")[0], "items": self.pick("l4", "l1")})
        kept = self.link("l1")
        self.assertEqual((kept["tags"], kept["desc"], kept["show_on_home"], self.ids("fun")), (["文档", "AI", "重复"], "多一句", True, []))
        self.assertEqual((data["library"]["extras"]["l1"]["note"], data["library"]["trash_count"]), ("旧备注", 1))

    def test_all_or_nothing(self):
        before = self.read_config()
        for body, status in (({"op": "delete", "items": self.pick("l1") + [{"group": "work", "id": "gone"}]}, 404), ({"op": "move", "to": "gone", "items": self.pick("l1")}, 404),
                             ({"op": "tag", "items": self.pick("l1")}, 400), ({"op": "??", "items": self.pick("l1")}, 400), ({"op": "delete", "items": []}, 400),
                             ({"op": "tag", "add": ["字" * 21], "items": self.pick("l1")}, 400), ({"op": "merge", "keep": self.pick("l1")[0], "items": self.pick("l1")}, 400)):
            self.call("POST", "/api/links/batch", body, status)
        self.assertEqual(self.read_config(), before)

    def test_tags_rename_merge_delete(self):
        self.assertEqual(self.call("POST", "/api/tags/rename", {"from": "ai", "to": "大模型"})["count"], 2)
        self.assertEqual((self.link("l1")["tags"], self.link("l2")["tags"]), (["文档", "大模型"], ["大模型"]))
        self.call("POST", "/api/tags/rename", {"from": "文档", "to": "大模型"})
        self.assertEqual(self.link("l1")["tags"], ["大模型"])
        self.call("POST", "/api/tags/rename", {"from": "大模型", "to": ""})
        self.assertEqual(self.link("l2")["tags"], [])
        self.call("POST", "/api/tags/rename", {"from": "大模型", "to": "x"}, 404)


class SettingsListsTest(LibraryCase):
    def test_keywords(self):
        data = self.call("GET", "/api/configs")["library"]
        self.assertTrue(data["keywords_default"] and any(k["key"] == "gh" for k in data["keywords"]))
        data = self.call("PUT", "/api/library/keywords", {"items": [{"key": "WS", "name": "", "url": "https://wiki.example/?q=%s"}]})["library"]
        self.assertEqual((data["keywords"], data["keywords_default"]), ([{"key": "ws", "name": "ws", "url": "https://wiki.example/?q=%s"}], False))
        for bad in ({"key": "a b", "url": "https://x/%s"}, {"key": "#a", "url": "https://x/%s"}, {"key": "a", "url": "https://x/"}, {"key": "a", "url": "javascript:%s"}, {"key": "待办", "url": "https://x/%s"}):
            self.call("PUT", "/api/library/keywords", {"items": [bad]}, 400)
        self.call("PUT", "/api/library/keywords", {"items": [{"key": "a", "url": "https://x/%s"}, {"key": "A", "url": "https://y/%s"}]}, 400)
        self.assertEqual(self.call("PUT", "/api/library/keywords", {"items": []})["library"]["keywords"], [])
        self.assertTrue(self.call("PUT", "/api/library/keywords", {"reset": True})["library"]["keywords_default"])

    def test_rules(self):
        rule = self.call("PUT", "/api/library/rules", {"items": [{"match": "https://www.GitHub.com/anthropics/", "group": "work", "tags": ["代码"]}]})["library"]["rules"][0]
        self.assertEqual((rule["match"], rule["group"], rule["tags"]), ("github.com/anthropics", "work", ["代码"]))
        for bad in ({"match": "a.com"}, {"match": "a b", "tags": ["x"]}, {"match": "a.com", "group": "gone"}):
            self.call("PUT", "/api/library/rules", {"items": [bad]}, 400)

    def test_extra(self):
        data = self.call("PUT", "/api/links/l1/extra", {"note": " 第一行\r\n第二行\x00 ", "alt_url": ""})
        self.assertEqual(data["library"]["extras"], {"l1": {"note": "第一行\n第二行"}})
        self.call("PUT", "/api/links/l1/extra", {"note": "x" * 2001}, 400)
        self.call("PUT", "/api/links/l1/extra", {"alt_url": "ftp://x"}, 400)
        self.call("PUT", "/api/links/nope/extra", {"note": "x"}, 404)
        self.assertEqual(self.call("PUT", "/api/links/l1/extra", {"note": ""})["library"]["extras"], {})


class BookmarkFileTest(LibraryCase):
    HTML = """<DL><p><DT><H3>工作</H3><DL><p><DT><A HREF="https://docs.example/guide/">dup</A><DT><A HREF="https://new.example/?utm_source=x" TAGS="t">New</A></DL><p>
              <DT><H3>阅读</H3><DL><p><DT><A HREF="https://read.example/" ADD_DATE="1700000000">Read</A><DT><A HREF="https://read.example">Read twice</A></DL><p></DL>"""

    def test_preview_then_import(self):
        before = self.read_config()
        seen = self.call("POST", "/api/library/bookmarks", {"html": self.HTML})
        self.assertEqual([(f["name"], f["new"], f["dup"], f["to"]) for f in seen["folders"]], [("工作", 1, 1, "work"), ("阅读", 1, 1, "new")])
        self.assertEqual(self.read_config(), before)
        data = self.call("POST", "/api/library/bookmarks", {"html": self.HTML, "picks": [{"folder": "工作", "to": "work"}, {"folder": "阅读", "to": "new"}]})
        self.assertEqual(data["added"], 2)
        groups = {g["name"]: g["links"] for g in self.read_config()["link_groups"]}
        self.assertEqual((groups["工作"][-1]["url"], groups["工作"][-1]["tags"]), ("https://new.example/", ["t"]))
        self.assertEqual((groups["阅读"][0]["name"], groups["阅读"][0]["created_at"][:4]), ("Read", "2023"))

    def test_big_folder_is_split_and_full_group_says_what_was_left(self):
        html = "<DL><DT><H3>大</H3><DL>" + "".join('<DT><A HREF="https://x.example/%d">n</A>' % i for i in range(700)) + "</DL></DL>"
        data = self.call("POST", "/api/library/bookmarks", {"html": html, "picks": [{"folder": "大", "to": "new"}]})
        self.assertEqual((data["added"], [(g["name"], len(g["links"])) for g in data["link_groups"][2:]]), (700, [("大", 300), ("大 2", 300), ("大 3", 100)]))
        html = html.replace("x.example", "y.example")
        data = self.call("POST", "/api/library/bookmarks", {"html": html, "picks": [{"folder": "大", "to": "work"}]})
        self.assertEqual((data["added"], data["left_out"]), (297, 403))

    def test_export_reads_back(self):
        resp = self.client.get("/api/library/bookmarks.html")
        self.assertIn("attachment", resp.headers["Content-Disposition"])
        seen = self.call("POST", "/api/library/bookmarks", {"html": resp.get_data(as_text=True)})
        self.assertEqual([(f["name"], f["new"], f["dup"]) for f in seen["folders"]], [("工作", 0, 3), ("娱乐", 0, 1)])
        self.call("POST", "/api/library/bookmarks", {"html": "<p>x</p>"}, 400)


class CheckupTest(LibraryCase):
    def run_check(self, answers):
        def probe(url, proxy="", timeout=8, hops=None):
            status, code, jumps = answers.get(url, ("ok", 200, []))
            if hops is not None:
                hops[:] = jumps
            return status, code
        with patch.object(app_module, "probe_link", probe):
            self.call("POST", "/api/library/check")
            for thread in __import__("threading").enumerate():
                if thread.name == "hub-check":
                    thread.join(10)
        return self.call("GET", "/api/library/check?groups=1")

    def test_checks_every_group_and_finds_moved_ones(self):
        data = self.run_check({"https://github.com/a/b": ("missing", 404, []),
                               "https://third.example": ("ok", 200, [(301, "https://third-new.example/?utm_source=x")]),
                               "https://docs.example/guide": ("ok", 200, [(302, "https://docs.example/login")])})
        self.assertEqual((data["job"]["running"], data["job"]["done"], data["job"]["total"], data["job"]["summary"]), (False, 4, 4, {"ok": 3, "missing": 1, "moved": 1}))
        checks = {l["id"]: l["check"] for g in data["link_groups"] for l in g["links"]}
        self.assertEqual((checks["l2"]["status"], checks["l3"]["to"], checks["l1"].get("to")), ("missing", "https://third-new.example/", None))
        # 旧版本照样读得懂：check 是整块原样带着的。
        self.assertEqual(self.read_config()["link_groups"][0]["links"][2]["check"]["to"], "https://third-new.example/")

    def test_moved_to(self):
        move = lambda url, *hops: lib.moved_to(url, list(hops))      # noqa: E731
        self.assertEqual(move("http://a.example/x", (301, "https://a.example/x"), (308, "https://b.example/x")), "https://b.example/x")
        for url, hops in (("http://a.example/x", [(301, "https://www.a.example/x/")]), ("https://a.example/x", [(301, "https://b.example/x"), (302, "https://b.example/y")]),
                          ("https://a.example/x", [(301, "https://a.example/")]), ("https://a.example/", [(301, "https://a.example/zh/")]),
                          ("https://a.example/x", [(301, "https://a.example/login?next=x")]), ("https://a.example/x", [(301, "http://10.0.0.1/x")]), ("https://a.example/x", [])):
            self.assertEqual(move(url, *hops), "", (url, hops))

    def test_skipped_links_are_not_asked(self):
        for lid in ("l1", "l2", "l3"):
            self.call("PUT", "/api/link_groups/work/links/" + lid, {"skip_check": True})
        self.call("PUT", "/api/link_groups/fun/links/l4", {"skip_check": True})
        self.call("POST", "/api/library/check", status=400)


class WatchTest(LibraryCase):
    def answers(self, *codes):
        seq = list(codes)

        def probe(url, proxy="", timeout=8, hops=None):
            code = seq.pop(0) if len(seq) > 1 else seq[0]
            return app_module.classify_link_code(code), code
        return patch.object(app_module, "probe_link", probe)

    def test_up_down_and_back(self):
        with self.answers(200):
            data = self.call("PUT", "/api/links/l1/watch", {"on": True})
        self.assertEqual(data["library"]["watch"]["l1"]["state"], "up")
        with self.answers(0, 200):                       # 一次没答上来、再问又好了：不算掉线
            self.call("POST", "/api/watch")
        with self.answers(502):
            data = self.call("POST", "/api/watch")
        row = data["rows"][0]
        self.assertEqual((row["name"], row["state"], row["code"], row["up7"], [e["state"] for e in row["events"]]), ("Docs", "down", 502, 66.7, ["down", "up"]))
        self.assertEqual((len(row["days"]), row["days"][-1][1]), (30, 66.7))
        self.assertEqual(data["library"]["watch"]["l1"]["state"], "down")
        self.assertEqual(self.call("PUT", "/api/links/l1/watch", {"on": False})["library"]["watch"], {})

    def test_changed_address_starts_over_and_tick_only_runs_when_asked(self):
        with self.answers(500):
            self.call("PUT", "/api/links/l1/watch", {"on": True})
        self.call("PUT", "/api/link_groups/work/links/l1", {"url": "https://docs2.example"})
        with self.answers(200):
            self.assertEqual(self.call("POST", "/api/watch")["rows"][0]["events"], [{"at": self.call("GET", "/api/watch")["rows"][0]["at"], "state": "up"}])
        ran = []
        with patch.object(lib, "_background", lambda job: ran.append(job.__name__)), patch.dict(lib._due, watch=0.0, feeds=0.0):
            lib.tick(1000000.0)
            lib.tick(1000100.0)
            lib.tick(1000301.0)
        self.assertEqual(ran, ["watch_round", "watch_round"])       # 没有订阅，就不去取


class FeedTest(LibraryCase):
    def test_subscribe_by_site_address_then_new_items_show(self):
        self.web["https://b.example/blog"] = b'<link rel="alternate" type="application/rss+xml" href="/rss.xml">'
        self.web["https://b.example/rss.xml"] = (RSS, "application/rss+xml", "", 200)
        data = self.call("POST", "/api/feeds", {"url": "https://b.example/blog"})
        self.assertEqual((data["feeds"][0]["title"], data["feeds"][0]["url"], [(i["title"], i["new"]) for i in data["items"]]), ("Blog", "https://b.example/rss.xml", [("One", False)]))
        self.call("POST", "/api/feeds", {"url": "https://b.example/rss.xml"}, 400)
        self.web["https://b.example/rss.xml"] = (RSS2, "application/rss+xml", "", 200)
        with patch.object(app_module, "_now_str", return_value="2099-01-01 00:00:00"):
            data = self.call("PUT", "/api/feeds", {"refresh": True})
            self.assertEqual([(i["title"], i["new"]) for i in data["items"]], [("Two", True), ("One", False)])
            data = self.call("PUT", "/api/feeds", {"seen": True})
            self.assertFalse(any(i["new"] for i in data["items"]))
        # 取不到时留着上次的内容，把原因说出来。
        self.web["https://b.example/rss.xml"] = (None, "", "", 500)
        data = self.call("PUT", "/api/feeds", {"refresh": True})
        self.assertEqual((len(data["items"]), data["feeds"][0]["error"]), (2, "打不开（HTTP 500）"))
        self.assertEqual(self.call("DELETE", "/api/feeds/" + data["feeds"][0]["id"])["items"], [])

    def test_no_feed_found(self):
        self.web["https://plain.example/"] = b"<title>x</title>"
        self.assertIn("没有找到", self.call("POST", "/api/feeds", {"url": "https://plain.example/"}, 400)["error"])
        self.assertIn("网络不通", self.call("POST", "/api/feeds", {"url": "https://down.example/"}, 400)["error"])

    def test_public_page_cannot_point_us_at_the_lan(self):
        inside = "http://192.168.1.1/feed.xml"
        self.web["https://evil.example/"] = ('<link rel="alternate" type="application/rss+xml" href="%s">' % inside).encode()
        self.web[inside] = (RSS, "application/rss+xml", "", 200)
        self.call("POST", "/api/feeds", {"url": "https://evil.example/"}, 400)
        self.assertNotIn(inside, self.asked)
        # 订阅里自报的网站地址指进内网的也不要（图标会按它去取）；自己填的内网订阅照常。
        self.web["https://evil.example/rss"] = (RSS.replace(b"https://b.example", b"http://10.0.0.1"), "application/rss+xml", "", 200)
        self.assertEqual(self.call("POST", "/api/feeds", {"url": "https://evil.example/rss"})["feeds"][0]["site"], "")
        self.assertEqual(self.call("POST", "/api/feeds", {"url": inside})["feeds"][1]["url"], inside)


class BottomLinesTest(LibraryCase):
    def fill(self):
        self.web["https://news.example/secret"] = ARTICLE
        self.call("POST", "/api/later", {"url": "https://news.example/secret"})
        self.call("PUT", "/api/links/l1/extra", {"note": "机密备注"})
        self.call("DELETE", "/api/link_groups/fun/links/l4")

    def test_nothing_leaks_without_the_password(self):
        self.fill()
        with patch.object(app_module, "ADMIN_PASSWORD", "test-only-password"):
            for private in (True, False):                # 私密模式，和「收藏库公开给人看」的模式
                with patch.object(app_module, "PRIVATE_MODE", private):
                    data = self.client.get("/api/configs").get_json()
                    self.assertEqual(data["library"], {"locked": True})
                    self.assertNotIn("机密备注", json.dumps(data, ensure_ascii=False))
                    for rule in app.url_map.iter_rules():
                        if app.view_functions[rule.endpoint].__module__ != "hub_library":
                            continue
                        url = rule.rule.replace("<lid>", "l1").replace("<iid>", "x").replace("<pid>", "x").replace("<fid>", "x")
                        for method in rule.methods - {"HEAD", "OPTIONS"}:
                            self.assertEqual(self.client.open(url, method=method, json={}).status_code, 403, (method, url))
                    app_module._login_fails.clear()
        self.assertEqual(self.asked, ["https://news.example/secret"])

    def test_config_json_gains_no_new_keys(self):
        before = self.call("GET", "/api/configs/export")
        self.fill()
        self.call("POST", "/api/links/batch", {"op": "home", "on": True, "items": [{"group": "work", "id": "l1"}]})
        stored = self.read_config()
        self.assertEqual(set(stored), set(before) - {"todos", "deck", "library"})
        self.assertEqual({k for g in stored["link_groups"] for l in g["links"] for k in l},
                         {"id", "name", "url", "desc", "icon", "tags", "pinned", "show_on_home", "custom_icon", "skip_check", "created_at", "updated_at"})

    def test_broken_file_only_affects_these_features(self):
        (self.data_dir / "library.json").write_text("{broken", encoding="utf-8")
        data = self.call("GET", "/api/configs")
        self.assertIn("失败", data["library"]["error"])
        self.assertEqual(len(data["link_groups"]), 2)
        self.call("POST", "/api/later", {"url": "https://x.example"}, 500)

    def test_export_import_and_backup(self):
        self.fill()
        exported = self.call("GET", "/api/configs/export")
        self.assertEqual((len(exported["library"]["later"]), exported["library"]["extras"]["l1"]["note"], "trash" in exported["library"]), (1, "机密备注", False))
        self.call("PUT", "/api/links/l1/extra", {"note": "改掉了"})
        self.call("POST", "/api/configs/import", exported)
        state = self.call("GET", "/api/configs")["library"]
        self.assertEqual((state["extras"]["l1"]["note"], state["trash_count"]), ("机密备注", 1))
        self.call("POST", "/api/configs/import", {k: v for k, v in exported.items() if k != "library"})      # 旧版导出的文件没有这一项：不动
        self.assertEqual(self.call("GET", "/api/configs")["library"]["extras"]["l1"]["note"], "机密备注")
        self.call("PUT", "/api/links/l1/extra", {"note": "又改了"})
        snap = next(b for b in self.call("GET", "/api/backups")["backups"] if b.get("kind") == "library" and b["id"] == "bak")
        self.assertIn("稍后看 1 条", snap["summary"])
        self.call("POST", "/api/configs/restore", {"kind": "library", "source": "bak"})
        self.assertEqual(self.call("GET", "/api/configs")["library"]["extras"]["l1"]["note"], "机密备注")

    def test_icon_of_a_read_later_site_is_for_the_owner_only(self):
        self.fill()
        with patch.object(app_module, "_favicon_fetch", return_value=(b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")):
            self.assertEqual(self.client.get("/api/favicon?u=https://news.example").status_code, 200)
            with patch.object(app_module, "ADMIN_PASSWORD", "test-only-password"), patch.object(app_module, "PRIVATE_MODE", False):
                self.assertNotEqual(self.client.get("/api/favicon?u=https://news.example").status_code, 200)


if __name__ == "__main__":
    unittest.main()
