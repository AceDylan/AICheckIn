# -*- coding: utf-8 -*-
"""「改界面」的真实浏览器回归：点选元素时页面自己的按钮、链接不能被触发，选中的描述要对，需求要原样到「AI 聊天」。

    python tests/browser/verify_design.py                # 全部
    python tests/browser/verify_design.py desktop send   # 只跑点名的几段
"""
import os
import secrets
import sys

from common import *   # noqa: F401,F403
import verify_ask as ask
from verify_ask import RESULTS, check, model_in, prompt_in, ready

MODEL = "hermes-agent"


def start(page, mobile=False):
    if mobile:
        page.click("#navMore")
        page.click("#designOpenMore")
    else:
        page.click("#designOpen")
    page.wait_for_selector("#designBar:not([hidden])", timeout=8000)


def hint(page):
    return page.inner_text("#designHint")


def centre(page, selector):
    box = page.locator(selector).first.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def shot(page, name):
    page.screenshot(path=os.path.join(SHOTS, "design-%s.png" % name))


def locked(b):
    ctx = new_context(b, 1280, 900, unlocked=False)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    check("没解锁：没有「改界面」入口", page.evaluate("() => document.getElementById('designOpen').hidden && document.getElementById('designOpenMore').hidden"))
    ctx.close()


def desktop(b):
    ctx = new_context(b, 1440, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    check("解锁后侧栏底部有「改界面」", page.is_visible("#designOpen"))
    check("没用到之前不加载点选脚本", page.evaluate("() => typeof window.HubDesign") == "undefined")
    start(page)

    # 点链接 / 按钮只会选中，不会打开或触发
    before = (page.url, len(ctx.pages), page.evaluate("() => document.documentElement.getAttribute('data-theme')"))
    page.mouse.click(*centre(page, "#homeList a[href]"))
    page.wait_for_timeout(200)
    check("点收藏图标：选中了，没有打开网址", page.is_visible("#designFrame") and len(ctx.pages) == before[1] and page.url == before[0], hint(page))
    page.mouse.click(*centre(page, "#themeToggle"))
    page.wait_for_timeout(200)
    check("点主题按钮：选中了，主题没变", page.evaluate("() => document.documentElement.getAttribute('data-theme')") == before[2] and "切换主题" in hint(page), hint(page))
    frame, box = page.locator("#designFrame").bounding_box(), page.locator("#themeToggle").bounding_box()
    check("高亮框套在选中的按钮上（不是里面的图标线条）", abs(frame["x"] - box["x"]) < 1.5 and abs(frame["width"] - box["width"]) < 1.5, (frame, box))
    page.click("#designUp")
    check("「选大一层」选到外面那层", page.locator("#designFrame").bounding_box()["width"] > frame["width"] or page.locator("#designFrame").bounding_box()["height"] > frame["height"])
    page.keyboard.press("Escape")
    check("Esc 退出点选，页面恢复正常", not page.is_visible("#designBar") and not page.is_visible("#designFrame")
          and not page.evaluate("() => document.documentElement.classList.contains('design-picking')"))
    page.click("#themeToggle")
    check("退出后主题按钮照常能用", page.evaluate("() => document.documentElement.getAttribute('data-theme')") != before[2])

    # 弹窗里的东西：先操作页面，再继续选
    start(page)
    page.click("#designPause")
    page.keyboard.press("?")
    page.wait_for_selector("#keysModal.show")
    page.click("#designPause")
    page.mouse.click(*centre(page, "#keysClose"))
    page.wait_for_timeout(150)
    check("先操作页面 → 继续选：弹窗里的按钮能选中，弹窗没关", "弹窗" in hint(page) and page.is_visible("#keysModal"), hint(page))
    shot(page, "modal-1440")
    page.click("#designQuit")
    page.click("#keysClose")

    ctx.close()


def send(b, halo):
    ctx = new_context(b, 1440, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    start(page)
    page.mouse.click(*centre(page, "#deckCalendarTitle"))
    page.click("#designUp")
    page.click("#designUp")
    shot(page, "picked-1440")
    page.click("#designNext")
    page.wait_for_selector("#designModal.show")
    page.click("#designPlan")
    check("没写需求：留在弹窗里提醒", page.is_visible("#designModal") and "先写" in page.inner_text("#designNote"))
    page.fill("#designText", "很" * 400)
    check("太长：两个发送按钮都按不动，并说超了多少", page.is_disabled("#designPlan") and page.is_disabled("#designDirect") and "超出" in page.inner_text("#designCount"), page.inner_text("#designCount"))
    want = "太挤了 & 今天的日期突出 100%\n再留点白"
    page.fill("#designText", want)
    check("开始写了，提醒就收掉", page.inner_text("#designNote") == "")
    shot(page, "modal-write-1440")
    page.click("#designCancel")
    start(page)
    page.mouse.click(*centre(page, "#deckCalendarTitle"))
    page.click("#designNext")
    check("取消再来：写过的字还在", page.input_value("#designText") == want)
    page.route("**/api/chat/ticket", lambda route: route.abort())
    page.click("#designPlan")
    page.wait_for_function("() => /可以重试/.test(document.getElementById('designNote').textContent)", timeout=8000)
    check("送不出去：弹窗和文字都留着", page.is_visible("#designModal") and page.input_value("#designText") == want)
    page.unroute("**/api/chat/ticket")
    page.click("#designPlan")
    page.wait_for_function("() => { const f = document.querySelector('#chatStage iframe'); return !!(f && f.src); }", timeout=8000)
    page.wait_for_timeout(300)
    src = page.query_selector("#chatStage iframe").get_attribute("src")
    text, _, redirect = prompt_in(src)
    check("送到 AI 聊天，交给能派 runner 的模型", src.startswith(halo) and model_in(src) == MODEL, model_in(src))
    check("以 /officlaude 开头，写明先出方案图", text.startswith("/officlaude Hub 界面需求") and "3 个方案" in text, text[:80])
    check("要求原样带到，位置和元素都有", "太挤了 & 今天的日期突出 100% 再留点白" in text and "位置：收藏库" in text and "h2#deckCalendarTitle" in text and "1440×900" in text, text)
    check("地址没超过对面的上限", len(redirect) <= 2048 and not text.endswith("…"), len(redirect))
    check("切到了 AI 聊天，草稿已清空", page.evaluate("() => currentViewName()") == "chat" and page.input_value("#designText") == "")

    # 内嵌页面里选不了，要说清楚
    page.wait_for_function("() => document.getElementById('chatLoading').hidden", timeout=20000)   # 假站不会说「好了」，等兜底
    page.wait_for_timeout(1200)
    start(page)
    page.mouse.click(900, 400)
    page.wait_for_timeout(200)
    check("点在内嵌的聊天页上：说明选不了，不给「写需求」", "内嵌" in hint(page) and not page.is_visible("#designNext"), hint(page))
    ctx.close()


def limit(b):
    """按页面算的字数写满，后端也要放得下（两边的上限是各自算的）。"""
    ctx = new_context(b, 1280, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    start(page)
    page.click("#designQuit")
    info = {"where": "收藏库 › 日历 › 同步放假安排", "path": "button.deck-link.a.b < div.deck-cal-foot.a < section.deck-card.is-open < div#deckCards", "size": "300×40", "env": "1280×900 鼠标 浅色 开壁纸"}
    room = page.evaluate("(i) => HubDesign.room(i, '')", info)
    check("常见的位置下至少能写 100 个汉字", room >= 100, room)
    prompt = page.evaluate("([i, n]) => HubDesign.compose(i, '很'.repeat(n), 'plan')", [info, room])
    status, data = api(ctx, "POST", "/api/chat/ticket", json.dumps({"prompt": prompt, "design": True}))
    check("写满时后端原样收下", status == 200 and data.get("prompt") == prompt and not data.get("prompt_truncated"), (status, data.get("error")))
    ctx.close()


def touch(b, width, height, name):
    ctx = new_context(b, width, height, mobile=True)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    more = page.evaluate("() => { document.getElementById('mainTabs').classList.add('has-more'); return innerWidth <= 760; }")
    start(page, mobile=more)
    bar = page.locator("#designBar").bounding_box()
    check("%s：操作条在屏幕里" % name, bar["x"] >= 0 and bar["x"] + bar["width"] <= width + .5 and bar["y"] + bar["height"] <= height, bar)
    if more:
        tabs = page.locator(".sidebar").bounding_box()
        check("%s：操作条不压底栏" % name, bar["y"] + bar["height"] <= tabs["y"] + .5, (bar, tabs))
    page.touchscreen.tap(*centre(page, "#homeSearch"))
    page.wait_for_timeout(250)
    check("%s：点搜索框只选中，不弹键盘" % name, page.is_visible("#designFrame") and page.evaluate("() => document.activeElement.id") != "homeSearch", hint(page))
    page.touchscreen.tap(*centre(page, ".tab[data-view=\"checkin\"]" if not more else "#navMore"))
    page.wait_for_timeout(250)
    check("%s：点导航只选中，没切页也没弹菜单" % name, page.evaluate("() => currentViewName() === 'bookmarks' && document.getElementById('navMoreMenu').hidden") and "侧栏" in hint(page), hint(page))
    shot(page, "picked-%d" % width)
    small = page.evaluate("() => [...document.querySelectorAll('#designBar button')].filter(b => !b.hidden && b.getBoundingClientRect().height < 38).length")
    check("%s：操作条按钮够手指点" % name, small == 0, small)
    page.touchscreen.tap(*centre(page, "#designNext"))
    page.wait_for_selector("#designModal.show")
    page.wait_for_timeout(350)
    over = page.evaluate("() => document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('#designModal button, #designModal textarea')].some(el => { const r = el.getBoundingClientRect(); return r.width && (r.left < 0 || r.right > innerWidth + .5); })")
    check("%s：写需求的弹窗不超宽" % name, not over)
    rows = page.evaluate("() => new Set([...document.querySelectorAll('#designModal .modal-actions button')].filter(b => b.offsetParent).map(b => Math.round(b.getBoundingClientRect().top))).size")
    check("%s：弹窗按钮在一行里" % name, rows == 1, rows)
    shot(page, "modal-%d" % width)
    ctx.close()


def main():
    halo = ask._serve(ask._Halo)
    ask._Halo.hub_origin = BASE
    os.environ.update(HUB_CHAT_URL=halo, HUB_TRUSTED_EMBED_ADMIN_SECRET=secrets.token_hex(32), HUB_PUBLIC_ORIGIN=BASE, HUB_DESIGN_MODEL=MODEL)
    start_server()
    with sync_playwright() as p:
        b = launch(p)
        parts = {"locked": lambda: locked(b), "desktop": lambda: desktop(b), "send": lambda: send(b, halo), "limit": lambda: limit(b),
                 "phone": lambda: touch(b, 390, 844, "手机"), "fold": lambda: touch(b, 771, 835, "折叠屏内屏")}
        for name in sys.argv[1:] or parts:
            try:
                parts[name]()
            except Exception as exc:
                check(name + " 运行完毕", False, repr(exc))
        b.close()
    failed = [r for r in RESULTS if not r["ok"]]
    print("%d checks, %d failed" % (len(RESULTS), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
