# -*- coding: utf-8 -*-
"""收藏库扩展的真实浏览器回归：稍后看、阅读、多选、工具窗口在电脑 / 手机 / 折叠屏内屏上的版面、触控尺寸、对比度和键盘。

    python tests/browser/verify_library.py                 # 全部
    python tests/browser/verify_library.py layout picking  # 只跑点名的几段

正文、订阅要服务端去取网页：这里在本机起一个小网页服务给它取，不出这台机器。
"""
import http.server
import json
import threading

from verify import *   # noqa: F401,F403

SCREENS = (("电脑", 1440, 900, False), ("折叠屏内屏", 884, 960, True), ("手机", 390, 844, True), ("窄手机", 360, 740, True))
TEXT = "这一段是合成的正文，写得长一点，好让提取正文的程序把它当成文章。" * 4
ARTICLE = "<title>合成的长文章</title><article><h2>小标题</h2><p>%s</p><p>%s</p><ul><li>一</li><li>二</li></ul></article>" % (TEXT, TEXT)
RSS = ("<rss version='2.0'><channel><title>合成博客</title><link>/</link><item><title>第一篇更新</title><link>/article?n=1</link>"
       "<pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>")


class _Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body, kind = (RSS, "application/rss+xml") if self.path.startswith("/feed") else (ARTICLE, "text/html; charset=utf-8")
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
threading.Thread(target=_server.serve_forever, daemon=True).start()
SITE = "http://127.0.0.1:%d" % _server.server_address[1]

# 选出来的元素里：伸出屏幕的、被自己裁掉文字的、手指点不准的。
FIT = """(sel) => { const out = []; for (const el of document.querySelectorAll(sel)) { const r = el.getBoundingClientRect();
  if (!r.width || !r.height) continue;
  if (r.left < -1 || r.right > innerWidth + 1) out.push(el.id || el.className || el.tagName); } return out.slice(0, 5); }"""
SMALL = """([sel, min]) => [...document.querySelectorAll(sel)].map(el => [el.dataset.act || el.dataset.pick || el.id || el.className, el.getBoundingClientRect()])
  .filter(([, r]) => r.width && r.height && Math.min(r.width, r.height) < min - .5).map(([n, r]) => `${n} ${Math.round(r.width)}x${Math.round(r.height)}`).slice(0, 5)"""
WIDE = "() => document.documentElement.scrollWidth - innerWidth"
# 文字对它背后第一层不透明底色的对比度；背后有图或渐变的不算（壁纸场景由脚本里的遮罩保证）。
CONTRAST = """(sel) => { const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgb = (c, under) => { cx.fillStyle = under || '#000'; cx.fillRect(0, 0, 1, 1); cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); return [...cx.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const lum = (v) => { const [r, g, b] = v.map(x => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const bad = [];
  for (const el of document.querySelectorAll(sel)) {
    if (!el.getClientRects().length || !el.textContent.trim() || el.disabled) continue;
    const layers = []; for (let p = el; p; p = p.parentElement) layers.push(getComputedStyle(p).backgroundColor);
    const under = layers.reverse().reduce((acc, c) => `rgb(${rgb(c, acc).join(' ')})`, getComputedStyle(document.body).backgroundColor);
    const a = lum(rgb(getComputedStyle(el).color, under)), b = lum(rgb(under)), ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    if (ratio < 4.5) bad.push(`${el.className || el.tagName} ${ratio.toFixed(2)}`);
  } return bad.slice(0, 6); }"""


def fill(ctx, n=6):
    """稍后看放几条（第一条有正文），给一条收藏写备注，订一份合成博客。"""
    api(ctx, "POST", "/api/later", json.dumps({"url": SITE + "/article?n=0", "title": "合成的长文章，标题也写得长一些，看看两行放不放得下，会不会把右边的按钮挤出去"}))
    for i in range(1, n):
        api(ctx, "POST", "/api/later", json.dumps({"url": "%s/article?n=%d" % (SITE, 100 + i), "title": "第 %d 条" % i}))
    api(ctx, "PUT", "/api/links/l043/extra", json.dumps({"note": "账号在密码本里\n重启用 docker compose restart", "alt_url": "http://192.168.1.20:3000"}))
    api(ctx, "POST", "/api/feeds", json.dumps({"url": SITE + "/feed.xml"}))


def go(page, path):
    page.goto(BASE + path)
    page.reload()
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    page.wait_for_timeout(350)


def layout(b):
    """每种屏幕 × 深浅色：不横向滚动、按钮不出屏、小字看得清、触屏上点得准。"""
    reset()
    first = True
    for name, w, h, touch in SCREENS:
        for theme in ("light", "dark"):
            ctx, page = open_page(b, w, h, mobile=touch, cookies={"bh_theme": theme, "bh_wallpaper": "off"})
            if first:
                fill(ctx)
                page.wait_for_timeout(1500)
                first = False
            tag = "%s · %s" % (name, "浅色" if theme == "light" else "深色")
            go(page, "/#links/@later")
            check(tag + "：稍后看不横向滚动、按钮不出屏", page.evaluate(WIDE) <= 0 and not page.evaluate(FIT, "#laterPage button, #laterPage a, #laterPage input"), page.evaluate(FIT, "#laterPage *"))
            check(tag + "：稍后看小字 ≥ 4.5:1", not page.evaluate(CONTRAST, ".later-title, .later-sub, .later-desc, .later-tabs button"), page.evaluate(CONTRAST, ".later-title, .later-sub, .later-desc, .later-tabs button"))
            if touch:
                small = page.evaluate(SMALL, ["#laterPage button:not(.later-main):not([data-later-tab]), #laterPage .later-tools a", 40])
                check(tag + "：稍后看的按钮 ≥ 40px", not small, small)
            shot(page, "L-later-%d-%s" % (w, theme))
            page.locator(".later-row:last-child .later-main").click()
            page.wait_for_selector("#readerText p")
            page.wait_for_timeout(250)
            box = page.locator("#readerModal .reader").bounding_box()
            foot = page.locator("#readerFoot").bounding_box()
            check(tag + "：阅读窗口在屏幕里，底下的按钮看得见", box["x"] >= 0 and box["x"] + box["width"] <= w + 1 and foot["y"] + foot["height"] <= h + 1, (box, foot))
            line = page.evaluate("() => { const p = document.querySelector('#readerText p'); return p.getBoundingClientRect().width / parseFloat(getComputedStyle(p).fontSize); }")
            check(tag + "：一行不超过 42 个字", line <= 42, line)
            check(tag + "：正文对比度", not page.evaluate(CONTRAST, "#readerTitle, #readerMeta, #readerText p"))
            shot(page, "L-reader-%d-%s" % (w, theme))
            page.locator("#readerClose").click()
            go(page, "/#links/self-hosted")
            check(tag + "：分组页工具条不出屏", page.evaluate(WIDE) <= 0 and not page.evaluate(FIT, "#libToolbar *"), page.evaluate(FIT, "#libToolbar *"))
            check(tag + "：备注看得清", page.locator(".link-note").count() == 1 and not page.evaluate(CONTRAST, ".link-note span"))
            page.evaluate("() => HubLib.openTool()")
            for tool in ("check", "tags", "trash", "watch", "rules", "keywords", "feeds", "files"):
                page.locator('#toolBody [data-tool="%s"]' % tool).click()
                page.wait_for_timeout(300)
                box = page.locator("#toolModal .modal").bounding_box()
                close = page.locator("#toolClose").bounding_box()
                ok = box["x"] >= 0 and box["x"] + box["width"] <= w + 1 and close["y"] + close["height"] <= h + 1
                over = page.evaluate("() => { const n = document.querySelector('#toolBody'); return n.scrollWidth - n.clientWidth; }")
                check("%s：工具「%s」放得下、关闭按钮在屏幕里" % (tag, page.locator("#toolTitle").text_content()), ok and over <= 0, (box, close, over))
                shot(page, "L-tool-%s-%d-%s" % (tool, w, theme))
                page.locator("#toolBack").click()
            check(tag + "：工具卡片的说明看得清", not page.evaluate(CONTRAST, "#toolBody .tool-card b, #toolBody .tool-card small"))
            ctx.close()


def picking(b):
    """多选：范围选、移动、撤销、删除；操作条不和手机底栏叠在一起，也不挡住最后一行。"""
    for name, w, h, touch in SCREENS:
        reset()
        ctx, page = open_page(b, w, h, mobile=touch)
        go(page, "/#links/dev")
        before = group_links(ctx, "dev")
        page.evaluate("() => HubLib.startPick()")
        cards = page.locator("#linkList [data-link-id]")
        cards.nth(0).click()
        cards.nth(3).click(modifiers=[] if touch else ["Shift"])
        want = 2 if touch else 4
        check(name + "：点卡片是选中，不打开网址", page.locator("#linkList .is-picked").count() == want and len(ctx.pages) == 1, page.locator("#linkList .is-picked").count())
        page.evaluate("() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' })")
        page.wait_for_timeout(300)
        bar, last = page.locator("#pickBar").bounding_box(), cards.last.bounding_box()
        nav = page.locator(".sidebar").bounding_box()
        check(name + "：滚到底，操作条不挡最后一行", last["y"] + last["height"] <= bar["y"] + 1, (last, bar))
        check(name + "：操作条在屏幕里", bar["x"] >= 0 and bar["x"] + bar["width"] <= w + 1 and bar["y"] + bar["height"] <= h + 1, bar)
        if w <= 760:
            check(name + "：操作条浮在底栏上面", bar["y"] + bar["height"] <= nav["y"] + 1, (bar, nav))
        if touch:
            check(name + "：操作条的按钮 ≥ 40px", not page.evaluate(SMALL, ["#pickBar button, #pickBar select", 40]), page.evaluate(SMALL, ["#pickBar button, #pickBar select", 40]))
        shot(page, "P-bar-%d" % w)
        page.locator("#pickMove").select_option("read")
        page.wait_for_timeout(500)
        check(name + "：移到别的分组", len(group_links(ctx, "dev")) == len(before) - want)
        page.locator(".toast.has-action .toast-action").last.click()
        page.wait_for_timeout(700)
        check(name + "：撤销后网址和顺序都原样", group_links(ctx, "dev") == before)
        ctx.close()


def keyboard(b):
    """只用键盘：工具窗口的焦点不跑到后面、Esc 逐层退、稍后看能一条条处理下去、搜索直达一回车就走。"""
    reset()
    ctx, page = open_page(b, 1440, 900)
    fill(ctx)
    go(page, "/#links/@later")
    where = "() => { const a = document.activeElement; return [a.dataset.laterAct || '', [...document.querySelectorAll('.later-row')].indexOf(a.closest('.later-row'))]; }"
    page.locator(".later-check").nth(1).focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)
    check("标完一条，焦点停在下一条的勾上", page.evaluate(where) == ["read", 1], page.evaluate(where))
    page.locator('[data-act="tools"]').focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    for _ in range(14):
        page.keyboard.press("Tab")
    check("Tab 一圈都在工具窗口里", page.evaluate("() => document.getElementById('toolModal').contains(document.activeElement)"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    check("Esc 关上，焦点还给「工具」", page.evaluate("() => document.activeElement.dataset.act") == "tools")
    go(page, "/")
    page.keyboard.type("gh starcore")
    page.wait_for_timeout(200)
    check("首页直接打字：搜索直达排第一", "GitHub" in page.locator('#homeSearchList [data-home-row="0"]').text_content(), page.locator("#homeSearchList").text_content()[:80])
    ctx.close()


def widgets(b):
    """首页组件「稍后看」「订阅」：默认不出现，加上后内容放得下。"""
    for name, w, h, touch in SCREENS:
        reset()
        ctx, page = open_page(b, w, h, mobile=touch)
        check(name + "：没加之前首页不多出组件", not page.locator("#deckLater").is_visible() and not page.locator("#deckFeeds").is_visible())
        fill(ctx)
        go(page, "/")
        page.evaluate("() => { setDeckOn('later', true); setDeckOn('feeds', true); }")
        page.wait_for_timeout(700)
        for kind, card in (("later", "#deckLater"), ("feeds", "#deckFeeds")):
            tab = page.locator('#deckTabs [data-deck-tab="%s"]' % kind)
            if tab.is_visible() and tab.get_attribute("aria-expanded") != "true":
                tab.click()
                page.wait_for_timeout(300)
            settle(page, card, "center")
            over = page.evaluate("(s) => { const n = document.querySelector(s); return n.scrollWidth - n.clientWidth; }", card)
            check("%s：组件「%s」有内容、不溢出" % (name, kind), page.locator(card + " .read-item").count() > 0 and over <= 0, over)
            shot(page, "W-%s-%d" % (kind, w))
        ctx.close()


if __name__ == "__main__":
    main((layout, picking, keyboard, widgets))
