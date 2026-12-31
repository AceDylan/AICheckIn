# -*- coding: utf-8 -*-
"""收藏库用到的几种「把一段文本读成结构」的活儿：网页正文、RSS / Atom、浏览器导出的书签文件。

只用标准库，不碰网络、不碰磁盘、不认识 Flask——抓取和存储都在 hub_library.py。
这里读的全是别人写的内容，所以有两条底线：
- 只产出纯文字和 http(s) 网址，绝不把原始 HTML 往外传（页面那边照样当文字转义）；
- 每一种都有长度 / 条数上限，畸形输入最多是读不出来，不能把进程拖死。
"""
import calendar
import datetime
import email.utils
import html as html_lib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

# ---------------------------------------------------------------------------
# 正文提取
# ---------------------------------------------------------------------------

ARTICLE_MAX_CHARS = 200000      # 一篇最多留这么多字，长文也够；再长的多半是论坛整串或日志
ARTICLE_MAX_BLOCKS = 4000
ARTICLE_MIN_WEIGHT = 110        # 少于这么多（汉字按 2 算）就当没读到正文，免得存下一句「请开启 JavaScript」
_MAX_NODES = 60000
_MAX_DEPTH = 220

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
# 里面的字从来不是正文。
_DROP = frozenset("script style noscript template svg math iframe object select option button form nav footer aside dialog canvas video audio map".split())
_BLOCK = frozenset(("address article blockquote body center dd details div dl dt fieldset figcaption figure h1 h2 h3 h4 h5 h6 header hr "
                    "html li main ol p pre section summary table tbody td tfoot th thead tr ul").split())
_HEADINGS = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h3", "h5": "h3", "h6": "h3"}
# 遇到同级的新条目时，前一个没写结束标签的要自动收掉（HTML 允许省略）。
_CLOSES = {"p": _BLOCK - {"li", "td", "th", "tr"}, "li": frozenset({"li"}), "dt": frozenset({"dt", "dd"}), "dd": frozenset({"dt", "dd"}),
           "tr": frozenset({"tr", "tbody", "tfoot"}), "td": frozenset({"td", "th", "tr"}), "th": frozenset({"td", "th", "tr"}),
           "option": frozenset({"option"})}
_JUNK_RE = re.compile(r"comment|sidebar|side-bar|footer|breadcrumb|\bnav|menu|share|social|related|recommend|advert|\bads?\b|banner|cookie|popup|modal|login|"
                      r"subscribe|newsletter|toolbar|pagination|copyright|tag-?list|author-?(?:card|box)|toc\b", re.I)
_GOOD_RE = re.compile(r"article|content|post|entry|main|body|markdown|prose|rich_media|js_content|story|text", re.I)
_CJK_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
_PUNCT_RE = re.compile(r"[，。、；：？！,.;:?!]")


class _Node(object):
    __slots__ = ("tag", "attrs", "parent", "items", "score", "weight")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent, self.items, self.score, self.weight = tag, attrs or {}, parent, [], 0.0, 0


class _TreeParser(HTMLParser):
    """够用就行的宽松解析：忽略对不上号的结束标签，限制节点数和层数。"""

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node("root")
        self.at = self.root
        self.depth = 0
        self.count = 0
        self.mute = 0          # 在 _DROP 的标签里时整段不收
        self.meta = {}
        self.title = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v or "") for k, v in attrs}
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
            if name and attrs.get("content"):
                self.meta.setdefault(name, attrs["content"])
            return
        if tag == "title" and not self.title:
            self.in_title = True
            return
        if self.mute:
            if tag in _DROP and tag not in _VOID:
                self.mute += 1
            return
        if tag in _DROP:
            self.mute = 1
            return
        if tag == "br":
            self.at.items.append("\n")
            return
        if tag in _VOID or self.count >= _MAX_NODES:
            return
        while self.at.parent is not None and self.at.tag in _CLOSES and tag in _CLOSES[self.at.tag]:
            self._up()
        if self.depth >= _MAX_DEPTH:
            return
        node = _Node(tag, {"key": " ".join((attrs.get("class", ""), attrs.get("id", ""))).strip()[:200],
                           "hidden": "hidden" in attrs or "display:none" in attrs.get("style", "").replace(" ", "").lower()}, self.at)
        self.at.items.append(node)
        self.at = node
        self.depth += 1
        self.count += 1

    def handle_startendtag(self, tag, attrs):
        # <br/>、<img/> 这类；写成 <div/> 的按 HTML 规矩仍是开始标签。
        self.handle_starttag(tag, attrs)

    def _up(self):
        self.at = self.at.parent
        self.depth -= 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
            return
        if self.mute:
            if tag in _DROP:
                self.mute -= 1
            return
        node = self.at
        for _ in range(24):                 # 只在附近找对应的开始标签，找不到就当多余的
            if node is None or node.tag == "root":
                return
            if node.tag == tag:
                while self.at is not node:
                    self._up()
                self._up()
                return
            node = node.parent

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.mute and data:
            self.at.items.append(data)


def text_weight(text):
    """一段字有多「重」：汉字按 2 算，和英文的词长大致拉平。"""
    return len(text) + len(_CJK_RE.findall(text))


def _own_text(node, limit=4000):
    """节点自己的行内文字：不含内层块级元素里的。"""
    out, size, stack = [], 0, [iter(node.items)]
    while stack and size < limit:
        for item in stack[-1]:
            if isinstance(item, str):
                out.append(item)
                size += len(item)
            elif item.tag not in _BLOCK and not item.attrs.get("hidden"):
                stack.append(iter(item.items))
                break
        else:
            stack.pop()
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed([i for i in node.items if isinstance(i, _Node)]))


def _full_text(node, only_links=False):
    out, stack = [], [(node, node.tag == "a")]
    while stack:
        cur, in_link = stack.pop()
        if isinstance(cur, str):
            if in_link or not only_links:
                out.append(cur)
            continue
        inside = in_link or cur.tag == "a"
        stack.extend((i, inside) for i in reversed(cur.items))
    return "".join(out)


def _link_density(node):
    total = len(_full_text(node).strip())
    return len(_full_text(node, only_links=True).strip()) / float(total) if total else 1.0


def _name_weight(node):
    key = node.attrs.get("key") or ""
    if not key:
        return 0
    return (25 if _GOOD_RE.search(key) else 0) - (30 if _JUNK_RE.search(key) else 0)


def _pick_article(root):
    """给每个「有一段像样文字」的块打分，分数记到它的上几层，挑分数最高的容器。"""
    scored = {}
    for node in _walk(root):
        if node.tag not in _BLOCK or node.attrs.get("hidden"):
            continue
        text = _own_text(node)
        weight = text_weight(text)
        if weight < 40 or node.tag in _HEADINGS:
            continue
        points = 1 + min(8, len(_PUNCT_RE.findall(text))) + min(4, weight // 100)
        up = node.parent
        while up is not None:                   # 每一层里一共有多少成段的字，后面判断「是不是只挑中了一小截」用
            up.weight += weight
            up = up.parent
        up, share = node.parent, 1.0
        for _ in range(4):
            if up is None:
                break
            if id(up) not in scored:
                scored[id(up)] = up
                up.score = _name_weight(up) + {"article": 25, "main": 15, "blockquote": 3, "li": -3, "ul": -5, "ol": -3, "td": 3}.get(up.tag, 0)
            up.score += points * share
            up, share = up.parent, share / 2
    best, best_score = None, 0.0
    for node in scored.values():
        final = node.score * (1 - _link_density(node))
        if final > best_score:
            best, best_score = node, final
    # 挑中的只是文章里的一个列表 / 引用，或者外面一层的成段文字还有一倍以上：往外退一层再看。
    while best is not None and best.parent is not None:
        partial = best.tag in ("ul", "ol", "li", "dl", "dd", "blockquote", "table", "tbody", "tr", "td", "p", "pre", "figure", "details")
        if not partial and (best.parent.weight < best.weight * 2 or _link_density(best.parent) > .4):
            break
        best = best.parent
    return best


def _is_junk(node, inside):
    if node.attrs.get("hidden"):
        return True
    key = node.attrs.get("key") or ""
    if not inside or not key or node.tag in ("p", "pre", "code", "h1", "h2", "h3"):
        return False
    # 正文里名字像「相关推荐 / 分享」、又大半是链接的块，才当成杂物扔掉。
    if not _JUNK_RE.search(key):
        return False
    density = _link_density(node)
    return density > .6 or (not _GOOD_RE.search(key) and (density > .4 or len(_full_text(node)) < 200))


def _flatten(root):
    """容器 → 一串 [{"t": 类型, "x": 文字}]。类型只有 p / h2 / h3 / li / quote / pre。"""
    blocks, buf = [], []
    size = [0]

    def flush(kind):
        raw = "".join(buf)
        del buf[:]
        if kind == "pre":
            text = raw.replace("\r\n", "\n").strip("\n").rstrip()
        else:
            # 两个换行当分段，单个 <br> 保留成换行，其余空白压成一个空格。
            parts = [re.sub(r"[^\S\n]+", " ", p).strip() for p in re.split(r"\n[^\S\n]*\n\s*", raw.replace("\x00", "\n"))]
            for part in parts[:-1]:
                add(kind, part)
            text = parts[-1]
        add(kind, text)

    def add(kind, text):
        text = text.strip("\u200b\ufeff\u00a0 ") if kind != "pre" else text
        if not text.strip() or len(blocks) >= ARTICLE_MAX_BLOCKS or size[0] >= ARTICLE_MAX_CHARS:
            return
        text = text[:ARTICLE_MAX_CHARS - size[0]]
        size[0] += len(text)
        blocks.append({"t": kind, "x": text})

    def visit(node, kind, depth):
        for item in node.items:
            if isinstance(item, str):
                if kind == "pre":
                    buf.append(item)
                elif item == "\n":
                    buf.append("\x00")          # <br>：和源码里排版用的换行分开
                else:
                    buf.append(re.sub(r"\s+", " ", item))
                continue
            if _is_junk(item, True) or depth > _MAX_DEPTH:
                continue
            if item.tag in _BLOCK:
                flush(kind)
                inner = _HEADINGS.get(item.tag) or {"li": "li", "blockquote": "quote", "pre": "pre", "dt": "h3"}.get(item.tag)
                if item.tag == "tr":            # 表格一行压成一段，格子之间用竖线隔开
                    cells = [re.sub(r"\s+", " ", _full_text(c)).strip() for c in item.items if isinstance(c, _Node) and c.tag in ("td", "th")]
                    if len(cells) > 1:
                        add("p", " | ".join(cells))
                        continue
                visit(item, inner or (kind if kind in ("li", "quote", "pre") else "p"), depth + 1)
                flush(inner or (kind if kind in ("li", "quote", "pre") else "p"))
            else:
                visit(item, kind, depth + 1)

    visit(root, _HEADINGS.get(root.tag) or ("pre" if root.tag == "pre" else "p"), 0)
    flush("p")
    return blocks


def _line(value, limit):
    return re.sub(r"\s+", " ", html_lib.unescape(str(value or ""))).strip()[:limit]


def reading_minutes(blocks):
    """大概几分钟读完：汉字每分钟 400，英文每分钟 230 个词。至少算 1 分钟。"""
    text = "\n".join(b["x"] for b in blocks)
    cjk = len(_CJK_RE.findall(text))
    words = len(_WORD_RE.findall(_CJK_RE.sub(" ", text)))
    return max(1, int(round(cjk / 400.0 + words / 230.0)))


def extract_article(text, url=""):
    """整页 HTML → {"title","site","byline","published","blocks","minutes"}；读不到像样的正文回 None。"""
    parser = _TreeParser()
    try:
        parser.feed(str(text or "")[:4000000])
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        # 标准库解析器碰到个别畸形声明会断言失败：用已经读到的部分接着算。
        pass
    meta = parser.meta
    title = _line(meta.get("og:title") or "".join(parser.title), 200)
    best = _pick_article(parser.root)
    blocks = _flatten(best) if best is not None else []
    if sum(text_weight(b["x"]) for b in blocks) < ARTICLE_MIN_WEIGHT:
        # 挑出来的那块太短（结构奇怪的站）：退一步用整个 <article> / <main> / <body>，还不够就算没读到。
        blocks = []
        for tag in ("article", "main", "body"):
            for node in _walk(parser.root):
                if node.tag == tag:
                    found = _flatten(node)
                    if tag != "body" and sum(text_weight(b["x"]) for b in found) >= ARTICLE_MIN_WEIGHT:
                        blocks = found
                    elif tag == "body":
                        # 整页都用时只留成段的字，菜单、页脚那种三五个字的碎块不要。
                        found = [b for b in found if text_weight(b["x"]) >= 40 or b["t"] in ("h2", "h3", "pre")]
                        if sum(text_weight(b["x"]) for b in found if b["t"] not in ("h2", "h3")) >= ARTICLE_MIN_WEIGHT * 2:
                            blocks = found
                    break
            if blocks:
                break
    if not blocks:
        return None
    # 正文第一行又是标题本身：页面上已经有大标题了，不重复。
    if blocks[0]["t"] in ("h2", "h3") and title and (blocks[0]["x"] in title or title in blocks[0]["x"]):
        blocks = blocks[1:] or blocks
    return {
        "title": title or (blocks[0]["x"][:80] if blocks else ""),
        "site": _line(meta.get("og:site_name") or (urlparse(url).hostname or ""), 60),
        "byline": _line(meta.get("author") or meta.get("article:author"), 60) if not str(meta.get("article:author") or "").startswith("http") else _line(meta.get("author"), 60),
        "published": _line(meta.get("article:published_time") or meta.get("datepublished"), 40)[:10],
        "blocks": blocks,
        "minutes": reading_minutes(blocks),
    }


# ---------------------------------------------------------------------------
# RSS / Atom
# ---------------------------------------------------------------------------

FEED_ITEM_LIMIT = 20
_FEED_LINK_RE = re.compile(r"<link\b([^>]{1,2000})>", re.I)
_ATTR_RE = re.compile(r"""([a-zA-Z][\w:.-]*)\s*=\s*("[^"]*"|'[^']*'|[^\s"'`=<>]+)""")


def _local(tag):
    return str(tag).rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _http_url(value, base=""):
    try:
        url = urljoin(base, str(value or "").strip())
        parsed = urlparse(url)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname or len(url) > 2048 or re.search(r"[\s\x00-\x1f]", url):
        return ""
    return url


def _feed_time(value):
    """RSS 的 RFC 822 时间或 Atom 的 ISO 8601 → UTC 秒；读不懂回 0。"""
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        parsed = email.utils.parsedate_tz(text)
        if parsed and parsed[0] > 1970:
            return int(calendar.timegm(parsed[:9]) - (parsed[9] or 0))
    except (TypeError, ValueError, IndexError, OverflowError):
        pass
    try:
        when = datetime.datetime.fromisoformat(re.sub(r"(\.\d{1,6})\d*", r"\1", text.replace("Z", "+00:00").replace("z", "+00:00")))
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.timezone.utc)
        return int(when.timestamp())
    except (ValueError, OverflowError):
        return 0


def _plain(value, limit):
    return _line(re.sub(r"<[^>]{0,500}>", "", html_lib.unescape(str(value or ""))), limit)


def parse_feed(data, base_url=""):
    """RSS 2.0 / RSS 1.0 / Atom → {"title","site","items":[{"title","url","at"}]}；不是订阅源回 None。"""
    raw = data if isinstance(data, bytes) else str(data or "").encode("utf-8")
    head = raw[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    # 自定义实体是「十亿笑声」那类炸弹的入口，正常的订阅源用不到：见到就不读。
    # 开头带空字节的是没写 BOM 的 UTF-16，按字节找不到里面的 <!ENTITY，一并不读。
    if not head.startswith(b"<") or b"\x00" in head or b"<!ENTITY" in raw:
        return None
    try:
        root = ET.fromstring(raw.lstrip(b" \t\r\n"))
    except (ET.ParseError, ValueError, LookupError):
        return None
    kind = _local(root.tag)
    if kind not in ("rss", "rdf", "feed"):
        return None
    channel = root if kind == "feed" else next((c for c in root if _local(c.tag) == "channel"), None)
    if channel is None:
        return None

    def child(node, *names):
        for item in node:
            if _local(item.tag) in names and (item.text or "").strip():
                return item.text
        return ""

    def link_of(node):
        found = ""
        for item in node:
            if _local(item.tag) != "link":
                continue
            href = item.get("href") or (item.text or "").strip()
            rel = (item.get("rel") or "alternate").lower()
            if href and rel == "alternate":
                return href
            if href and rel != "self":
                found = found or href
        return found

    items, seen = [], set()
    entries = [n for n in (root if kind != "rss" else channel) if _local(n.tag) in ("item", "entry")]
    for node in entries[:FEED_ITEM_LIMIT * 3]:
        url = _http_url(link_of(node), base_url)
        if not url:
            guid = child(node, "guid", "id")
            url = _http_url(guid) if str(guid).strip().lower().startswith("http") else ""
        if not url or url in seen:
            continue
        seen.add(url)
        title = _plain("".join(next((n for n in node if _local(n.tag) == "title"), ET.Element("t")).itertext()), 160)
        items.append({"title": title or (urlparse(url).hostname or url), "url": url,
                      "at": _feed_time(child(node, "pubdate", "published", "updated", "date"))})
    items.sort(key=lambda i: -i["at"])
    return {"title": _plain(child(channel, "title"), 60), "site": _http_url(link_of(channel), base_url), "items": items[:FEED_ITEM_LIMIT]}


def discover_feeds(text, base_url):
    """网页 <head> 里声明的订阅源地址，按出现顺序。"""
    found = []
    for match in _FEED_LINK_RE.finditer(str(text or "")[:600000]):
        attrs = {k.lower(): html_lib.unescape(v.strip("\"'")) for k, v in _ATTR_RE.findall(match.group(1))}
        if "alternate" in attrs.get("rel", "").lower() and re.search(r"(rss|atom)\+xml", attrs.get("type", ""), re.I):
            url = _http_url(attrs.get("href"), base_url)
            if url and url not in found:
                found.append(url)
    return found[:8]


# ---------------------------------------------------------------------------
# 浏览器书签文件（Netscape Bookmark File Format：Chrome / Edge / Firefox / Safari 导出的都是它）
# ---------------------------------------------------------------------------

BOOKMARK_FILE_LIMIT = 5000
# 浏览器自带的几个最外层文件夹不是用户起的名字：里面的内容往上提一层。
_ROOT_FOLDERS = frozenset(n.lower() for n in (
    "bookmarks", "bookmarks bar", "bookmarks toolbar", "bookmarks menu", "other bookmarks", "mobile bookmarks", "favorites", "favorites bar",
    "other favorites", "书签", "书签栏", "书签工具栏", "书签菜单", "其他书签", "移动设备书签", "收藏夹", "收藏夹栏", "其他收藏夹", "个人收藏", "移动收藏夹",
    "書籤列", "其他書籤", "行動書籤", "imported", "reading list", "阅读列表"))
LOOSE_FOLDER = "浏览器书签"


class _BookmarkParser(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.items, self.path, self.pending = [], [], None
        self.mode, self.buf, self.attrs = "", [], {}
        self.skipped = 0

    def handle_starttag(self, tag, attrs):
        self._finish()
        if tag == "h3":
            self.mode, self.buf = "h3", []
        elif tag == "a":
            self.mode, self.buf, self.attrs = "a", [], {k: (v or "") for k, v in attrs}
        elif tag == "dl":
            self.path.append(self.pending)
            self.pending = None
        elif tag == "dd":
            self.mode, self.buf = "dd", []

    def handle_endtag(self, tag):
        self._finish()
        if tag == "dl" and self.path:
            self.path.pop()

    def handle_data(self, data):
        if self.mode:
            self.buf.append(data)

    def _finish(self):
        mode, text = self.mode, _line("".join(self.buf), 400)
        self.mode, self.buf = "", []
        if mode == "h3":
            self.pending = text or "未命名"
        elif mode == "dd" and text and self.items:
            self.items[-1]["desc"] = self.items[-1]["desc"] or text[:160]
        elif mode == "a":
            url = _http_url(self.attrs.get("href"))
            if not url or len(self.items) >= BOOKMARK_FILE_LIMIT:
                self.skipped += 1       # javascript:、chrome://、place: 这些收不了
                return
            names = [n for n in self.path if n and n.strip().lower() not in _ROOT_FOLDERS]
            tags = [t.strip() for t in self.attrs.get("tags", "").split(",") if t.strip()]
            stamp = re.sub(r"\D", "", self.attrs.get("add_date", ""))[:16]
            self.items.append({"folder": (names[0] if names else LOOSE_FOLDER)[:40], "name": text[:60], "url": url, "desc": "",
                               # 只有一层分组：更深的文件夹名变成标签，不丢。
                               "tags": [n[:20] for n in (names[1:] + tags)], "added": _bookmark_seconds(stamp)})


def _bookmark_seconds(stamp):
    """ADD_DATE 是秒；个别浏览器写成毫秒或微秒。"""
    value = int(stamp) if stamp else 0
    while value > 99999999999:
        value //= 1000
    return value if value > 100000000 else 0


def parse_bookmarks_html(text):
    """返回 (书签列表, 收不了的条数)。书签：{"folder","name","url","desc","tags","added"}，按文件里的顺序。"""
    parser = _BookmarkParser()
    try:
        parser.feed(str(text or ""))
        parser.close()
        parser._finish()
    except (AssertionError, ValueError):
        pass
    return parser.items, parser.skipped


def build_bookmarks_html(groups, stamp_seconds):
    """分组 → 各家浏览器都能导入的书签文件。stamp_seconds：把 "YYYY-MM-DD HH:MM:SS" 换成秒。"""
    esc = lambda s: html_lib.escape(str(s or ""), quote=True)      # noqa: E731 - 就这一处用
    out = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
           "<TITLE>Bookmarks</TITLE>", "<H1>Bookmarks</H1>", "<DL><p>"]
    for group in groups:
        out.append("    <DT><H3>{0}</H3>".format(esc(group.get("name"))))
        out.append("    <DL><p>")
        for link in group.get("links") or []:
            added = stamp_seconds(link.get("created_at"))
            tags = ",".join(str(t).replace(",", " ") for t in link.get("tags") or [])
            out.append('        <DT><A HREF="{0}"{1}{2}>{3}</A>'.format(
                esc(link.get("url")), ' ADD_DATE="{0}"'.format(added) if added else "", ' TAGS="{0}"'.format(esc(tags)) if tags else "", esc(link.get("name"))))
            if link.get("desc"):
                out.append("        <DD>{0}".format(esc(link["desc"])))
        out.append("    </DL><p>")
    out.append("</DL><p>")
    return "\n".join(out) + "\n"
