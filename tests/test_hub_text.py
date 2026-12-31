# -*- coding: utf-8 -*-
"""hub_text：网页正文、订阅源、浏览器书签文件的解析。输入都是别人写的内容，重点测畸形和恶意的。"""
import time
import unittest

from hub_text import (build_bookmarks_html, discover_feeds, extract_article, parse_bookmarks_html, parse_feed, reading_minutes)

PARA = "这是一段用来凑数的正文，写得稍微长一点，标点也有，这样提取器才会把它当成文章的一部分。"

PAGE = """<!doctype html><html><head><title>怎么读网页 - 某站</title><meta property="og:site_name" content="某站">
<meta name="author" content="小明"><meta property="article:published_time" content="2026-12-01T08:00:00+08:00"></head><body>
<nav><a href="/">首页</a><a href="/about">关于我们</a></nav>
<div class="wrap"><h1>怎么读网页</h1><div class="post-content"><p>{p}</p><p>第二段<br>换行后继续，<a href="x">这里有链接</a>，{p}</p>
<h2>小标题</h2><ul><li>第一点要注意<li>第二点也要注意</ul><pre>line 1
  line 2</pre><blockquote>引用的话也要留下来。</blockquote>
<table><tr><th>名<th>值</tr><tr><td>a<td>1</tr></table>
<div class="related-posts"><a href="1">相关推荐一</a><a href="2">相关推荐二</a></div>
<script>document.write("<p>脚本里的字不能算正文，不管它写得有多长，都不能出现在结果里面。</p>")</script></div></div>
<div class="comments"><p>路人甲：{p}</p></div><footer>版权所有</footer></body></html>""".replace("{p}", PARA)


class ArticleTest(unittest.TestCase):
    def setUp(self):
        self.article = extract_article(PAGE, "https://site.example/a")
        self.text = "\n".join(b["x"] for b in self.article["blocks"])

    def test_reads_the_body_and_its_structure(self):
        self.assertEqual(self.article["title"], "怎么读网页 - 某站")
        self.assertEqual((self.article["site"], self.article["byline"], self.article["published"]), ("某站", "小明", "2026-12-01"))
        kinds = [(b["t"], b["x"]) for b in self.article["blocks"]]
        self.assertEqual(kinds[0], ("p", PARA))
        self.assertTrue(kinds[1][1].startswith("第二段\n换行后继续，这里有链接，"))
        self.assertIn(("h2", "小标题"), kinds)
        self.assertIn(("li", "第一点要注意"), kinds)
        self.assertIn(("li", "第二点也要注意"), kinds)
        self.assertIn(("pre", "line 1\n  line 2"), kinds)
        self.assertIn(("quote", "引用的话也要留下来。"), kinds)
        self.assertIn(("p", "a | 1"), kinds)

    def test_leaves_out_menus_scripts_comments_and_related_links(self):
        for junk in ("关于我们", "脚本里的字", "相关推荐", "路人甲", "版权所有"):
            self.assertNotIn(junk, self.text)

    def test_nested_sections_without_paragraph_tags(self):
        # 公众号文章整篇都是 section 套 span，没有一个 <p>。
        doc = '<div id="js_content" style="visibility: hidden"><section><section><span>%s</span></section></section><section><span>%s</span></section></div>' % (PARA, PARA[::-1])
        self.assertEqual([b["x"] for b in extract_article(doc)["blocks"]], [PARA, PARA[::-1]])

    def test_pages_without_a_body_give_nothing(self):
        for doc in ("", None, "<html><body>请开启 JavaScript 后继续访问</body></html>", "<script>1</script>", "<a href=1>" * 50):
            self.assertIsNone(extract_article(doc))

    def test_only_plain_text_comes_out(self):
        doc = "<article><p>%s &lt;img src=x onerror=alert(1)&gt;</p><p onclick=alert(1)>%s</p></article>" % (PARA, PARA)
        blocks = extract_article(doc)["blocks"]
        self.assertTrue(blocks[0]["x"].endswith("<img src=x onerror=alert(1)>"))      # 原样文字，页面按文本显示
        self.assertEqual(set(b["t"] for b in blocks), {"p"})
        self.assertNotIn("onclick", str(blocks))

    def test_hostile_input_finishes_quickly(self):
        began = time.time()
        for doc in ("<div>" * 60000 + PARA, "<p>" * 80000, "<" * 300000, "<div class='" + "a" * 500000, "<li><ul>" * 20000 + PARA * 3,
                    "<![if x]><!DOCTYPE [<!ENTITY a 'b'>]>" + "<p>%s</p>" % PARA * 3000):
            extract_article(doc)
        self.assertLess(time.time() - began, 20)

    def test_reading_minutes(self):
        self.assertEqual(reading_minutes([{"x": "字" * 1200}]), 3)
        self.assertEqual(reading_minutes([{"x": "word " * 460}]), 2)
        self.assertEqual(reading_minutes([{"x": "短"}]), 1)


class FeedTest(unittest.TestCase):
    def test_rss(self):
        feed = parse_feed(b"""\xef\xbb\xbf<?xml version="1.0"?><rss version="2.0"><channel><title>Blog &amp; co</title><link>https://b.example/</link>
            <item><title>old</title><link>/2</link><pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate></item>
            <item><title><![CDATA[Hi <b>there</b>]]></title><link>https://b.example/1</link><pubDate>Tue, 29 Dec 2026 10:00:00 +0800</pubDate></item>
            <item><title>bad</title><link>javascript:alert(1)</link></item></channel></rss>""", "https://b.example/feed")
        self.assertEqual((feed["title"], feed["site"]), ("Blog & co", "https://b.example/"))
        self.assertEqual([(i["title"], i["url"]) for i in feed["items"]], [("Hi there", "https://b.example/1"), ("old", "https://b.example/2")])
        self.assertEqual(feed["items"][0]["at"], 1798509600)

    def test_atom_and_rdf(self):
        atom = parse_feed(b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>A</title><link rel="self" href="/feed"/><link href="/"/>
            <entry><title type="html">&lt;i&gt;T&lt;/i&gt;</title><link rel="edit" href="/edit"/><link href="/p/1"/><updated>2026-12-29T01:02:03.1234567Z</updated></entry></feed>""", "https://a.example/feed")
        self.assertEqual(atom, {"title": "A", "site": "https://a.example/", "items": [{"title": "T", "url": "https://a.example/p/1", "at": 1798506123}]})
        rdf = parse_feed(b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"><channel><title>R</title></channel>
            <item><title>one</title><link>https://r.example/1</link></item></rdf:RDF>""")
        self.assertEqual([i["url"] for i in rdf["items"]], ["https://r.example/1"])

    def test_not_a_feed(self):
        for data in (b"", b"nope", b"<html></html>", b"<rss></rss>", b"<rss><channel>",
                     b'<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><channel><title>&b;</title></channel></rss>',
                     '<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><title>&a;</title></channel></rss>'.encode("utf-16-le")):
            self.assertIsNone(parse_feed(data))

    def test_discover(self):
        page = '<link rel="stylesheet" href="a.css"><link rel="alternate" type="application/rss+xml" href="/rss.xml?a=1&amp;b=2"><LINK REL=alternate TYPE="application/atom+xml" HREF=atom.xml>'
        self.assertEqual(discover_feeds(page, "https://a.example/x/y"), ["https://a.example/rss.xml?a=1&b=2", "https://a.example/x/atom.xml"])


class BookmarkFileTest(unittest.TestCase):
    CHROME = """<!DOCTYPE NETSCAPE-Bookmark-file-1><TITLE>Bookmarks</TITLE><H1>Bookmarks</H1>
<DL><p>
    <DT><H3 ADD_DATE="1" PERSONAL_TOOLBAR_FOLDER="true">书签栏</H3>
    <DL><p>
        <DT><A HREF="https://a.example/" ADD_DATE="1700000000" ICON="data:image/png;base64,xx">A &amp; B</A>
        <DD>一句描述
        <DT><H3>开发</H3>
        <DL><p>
            <DT><A HREF="https://dev.example/">Dev</A>
            <DT><H3>前端</H3>
            <DL><p>
                <DT><A HREF="https://fe.example/" TAGS="x,y">FE</A>
            </DL><p>
        </DL><p>
        <DT><A HREF="javascript:void(0)">小工具</A>
    </DL><p>
    <DT><H3>其他书签</H3>
    <DL><p><DT><A HREF="https://other.example/">Other</A></DL><p>
</DL>"""

    def test_reads_folders_tags_and_dates(self):
        items, skipped = parse_bookmarks_html(self.CHROME)
        self.assertEqual(skipped, 1)
        self.assertEqual([(i["folder"], i["name"], i["tags"]) for i in items], [
            ("浏览器书签", "A & B", []), ("开发", "Dev", []), ("开发", "FE", ["前端", "x", "y"]), ("浏览器书签", "Other", [])])
        self.assertEqual((items[0]["desc"], items[0]["added"]), ("一句描述", 1700000000))

    def test_our_own_export_reads_back(self):
        groups = [{"name": "工作 <1>", "links": [{"name": 'A "q"', "url": "https://a.example/?a=1&b=2", "tags": ["甲", "乙"], "desc": "说明", "created_at": "x"}]},
                  {"name": "空", "links": []}]
        items, skipped = parse_bookmarks_html(build_bookmarks_html(groups, lambda s: 1700000001))
        self.assertEqual(skipped, 0)
        self.assertEqual(items, [{"folder": "工作 <1>", "name": 'A "q"', "url": "https://a.example/?a=1&b=2", "desc": "说明", "tags": ["甲", "乙"], "added": 1700000001}])

    def test_garbage(self):
        self.assertEqual(parse_bookmarks_html(None), ([], 0))
        self.assertEqual(parse_bookmarks_html("<p>hello</p>"), ([], 0))


if __name__ == "__main__":
    unittest.main()
