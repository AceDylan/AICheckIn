# -*- coding: utf-8 -*-
"""给「改界面」的需求出效果图：隔离实例 + 合成数据，把每个方案的 CSS / JS 临时注入页面再截图，不改仓库、不碰线上。

    python tools/design_shots.py --select '#deckCards .deck-card' --variant A=a.css --variant B=b.css,b.js --out <目录>

产出：对比.png（原版与各方案的特写，深浅两套）；方案A.png …（该方案在各尺寸、深浅两套下的整页）。
不带 --variant 时只截仓库现在的样子（现状.png）。依赖同 tests/browser（playwright + Chromium）。用法见 docs/DESIGN_REQUEST.md。
"""
import argparse
import base64
import html
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = [("手机", 390, 844, True), ("折叠屏内屏", 771, 835, True), ("桌面", 1440, 900, False)]
THEMES = [("light", "浅色"), ("dark", "深色")]


def parse(argv=None):
    ap = argparse.ArgumentParser(description="给界面方案出效果图")
    ap.add_argument("--select", required=True, help="要改的元素（CSS 选择器，取第一个看得见的）")
    ap.add_argument("--variant", action="append", default=[], metavar="名=文件[,文件]", help="一个方案的 .css / .js，可重复")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--view", default="bookmarks", choices=("bookmarks", "checkin", "configs", "history", "settings"))
    ap.add_argument("--open", default="", help="截图前在页面里跑的一段 JS（比如打开弹窗）")
    ap.add_argument("--user", default="", metavar="宽x高", help="用户当时的窗口，不在默认三种尺寸里就多截一档")
    ap.add_argument("--wallpaper", default="starcore", help="壁纸 id，off = 不开")
    args = ap.parse_args(argv)
    variants = []
    for item in args.variant:
        name, _, files = item.partition("=")
        paths = [f for f in files.split(",") if f]
        if not re.fullmatch(r"[\w-]{1,20}", name) or not paths:
            ap.error("--variant 的写法是 名=文件[,文件]：%s" % item)
        for path in paths:
            if not path.endswith((".css", ".js")) or not os.path.isfile(path):
                ap.error("找不到 .css / .js 文件：%s" % path)
        variants.append((name, paths))
    args.variants = variants
    args.sizes = list(SIZES)
    if args.user:
        found = re.fullmatch(r"(\d{3,4})[x×](\d{3,4})", args.user)
        if not found:
            ap.error("--user 的写法是 宽x高，例如 771x835")
        w, h = int(found.group(1)), int(found.group(2))
        if all((w, h) != (s[1], s[2]) for s in SIZES):
            args.sizes.insert(0, ("你的窗口", w, h, w < 1100))
    return args


def shoot(page, args, paths):
    """返回（整页图, 特写图或 None）。页面已经打开；注入在这里做。"""
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        if path.endswith(".css"):
            page.add_style_tag(content=text)
        else:
            page.evaluate("() => {\n%s\n}" % text)
    page.wait_for_timeout(500)
    target = page.locator(args.select).locator("visible=true").first
    close = None
    if target.count():
        target.evaluate("(el) => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(200)
        box, view = target.bounding_box(), page.viewport_size
        left, top = max(0, box["x"] - 16), max(0, box["y"] - 16)
        right, bottom = min(view["width"], box["x"] + box["width"] + 16), min(view["height"], box["y"] + box["height"] + 16)
        if right - left > 8 and bottom - top > 8:
            close = page.screenshot(clip={"x": left, "y": top, "width": right - left, "height": bottom - top})
    return page.screenshot(), close


def sheet(browser, title, rows, height, path):
    """rows: [(行名, [(格名, png)])] → 拼成一张带标题的图。用浏览器拼，中文字体和排版都现成。"""
    def cell(name, png):
        body = '<img src="data:image/png;base64,%s">' % base64.b64encode(png).decode() if png else "<p>这个尺寸下看不到该元素</p>"
        return "<figure><figcaption>%s</figcaption>%s</figure>" % (html.escape(name), body)
    body = "".join("<h2>%s</h2><div>%s</div>" % (html.escape(name), "".join(cell(*c) for c in cells)) for name, cells in rows)
    page = browser.new_page(viewport={"width": 800, "height": 600})
    page.set_content("""<!doctype html><meta charset="utf-8"><style>
      body { display: inline-block; margin: 0; padding: 28px; background: #e9ecf2; color: #1b2233; font: 16px "Noto Sans CJK SC", sans-serif; }
      h1 { margin: 0 0 8px; font-size: 26px } h2 { margin: 18px 0 8px; font-size: 18px } div { display: flex; gap: 18px; align-items: flex-start }
      figure { margin: 0 } figcaption { margin-bottom: 6px; color: #55607a; font-size: 14px }
      img { display: block; max-height: %dpx; max-width: 1100px; border-radius: 8px; box-shadow: 0 2px 10px #0003 }
    </style><body><h1>%s</h1>%s""" % (height, html.escape(title), body))
    page.wait_for_function("() => [...document.images].every(i => i.complete)")
    page.locator("body").screenshot(path=path)
    page.close()


def main(argv=None):
    args = parse(argv)
    sys.path.insert(0, os.path.join(ROOT, "tests", "browser"))
    import common
    os.makedirs(args.out, exist_ok=True)
    looks = [("原版" if args.variants else "现状", [])] + args.variants
    full, close = {}, {}
    common.start_server()
    with common.sync_playwright() as p:
        browser = common.launch(p)
        for size, width, height, touch in args.sizes:
            for theme, theme_name in THEMES:
                ctx = common.new_context(browser, width, height, mobile=touch)
                ctx.add_cookies([{"name": k, "value": v, "url": common.BASE} for k, v in (("bh_theme", theme), ("bh_wallpaper", args.wallpaper))])
                for name, paths in looks:
                    page = ctx.new_page()
                    page.goto(common.BASE + "/")
                    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
                    if args.view != "bookmarks":
                        page.evaluate("(v) => switchView(v)", args.view)
                    if args.open:
                        page.evaluate(args.open)
                    else:   # 首页打开就聚焦搜索框，深色下会把其它内容压暗
                        page.evaluate("() => document.activeElement && document.activeElement.blur()")
                    page.wait_for_timeout(700)
                    full[name, size, theme], close[name, size, theme] = shoot(page, args, paths)
                    page.close()
                ctx.close()
        if not any(close.values()):
            sys.stderr.write("没有找到看得见的元素：%s（检查 --select / --view / --open）\n" % args.select)
            return 1
        written = []
        for name, _ in looks:
            path = os.path.join(args.out, ("方案%s.png" % name) if name not in ("原版", "现状") else name + ".png")
            sheet(browser, os.path.basename(path)[:-4], [(label, [(s[0], full[name, s[0], t]) for s in args.sizes]) for t, label in THEMES], 760, path)
            written.append(path)
        if args.variants:
            path = os.path.join(args.out, "对比.png")
            rows = [("%s · %s" % (s[0], label), [(n, close[n, s[0], t]) for n, _ in looks]) for s in args.sizes for t, label in THEMES
                    if any(close[n, s[0], t] for n, _ in looks)]   # 这个尺寸下元素是收起的，就不占一行
            sheet(browser, "对比", rows, 560, path)
            written.insert(0, path)
        browser.close()
    print("\n".join(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
